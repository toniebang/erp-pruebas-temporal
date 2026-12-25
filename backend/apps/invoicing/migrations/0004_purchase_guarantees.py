"""Garantías en la base de las facturas de compra (función 6b), análogas a las de la
facturación de venta (invoicing 0002).

1. RLS forzada por empresa en las cuatro tablas y claves foráneas compuestas
   (company_id, x) -> (company_id, id) hacia diarios, cuentas, terceros, ejercicios,
   asientos y facturas de compra.
2. Permisos del rol de la aplicación:
   - configuración de compras: sin DELETE ni TRUNCATE; UPDATE solo de los campos
     editables;
   - facturas de compra: sin TRUNCATE; UPDATE de todo salvo id, empresa y creación;
     DELETE solo de borradores (trigger);
   - líneas: sin UPDATE ni TRUNCATE (un borrador sustituye sus líneas: DELETE + INSERT);
   - serie: sin DELETE ni TRUNCATE; UPDATE solo de ``last_value``.
3. Triggers (SQLSTATE 23514 salvo "no existe": 23503):
   - ``invoicing_purchasing_settings_guard`` (función ``invoicing_config_guard`` de la
     0002): la configuración no se borra; id y empresa no cambian.
   - ``invoicing_purchasing_settings_rules``: cuenta de proveedores de la 40; cuenta de
     gasto por defecto admitida; prefijos adicionales de la clase 6, de 2 a 10 cifras,
     sin empezar por 603, 609, 68 ni 69, sin repetir y como mucho 20.
   - ``invoicing_expense_code_allowed(code, prefixes)``: regla de gastos (60, 61, 62, 63
     o un prefijo adicional; NUNCA 603, 609, 68 ni 69).
   - ``invoicing_purchase_invoice_guard``: nace en borrador con la moneda base de la
     empresa (empresa FOR SHARE); fecha de la factura del proveedor no futura; número
     normalizado coherente con el número del proveedor (exacto si es ASCII); una
     registrada no se modifica ni se borra; el registro exige todas las reglas de
     ``apps.invoicing.purchase_models`` (número de la serie, fechas, líneas y total,
     proveedor activo y marcado como proveedor, copia fija igual a la ficha, diario y
     cuenta de proveedores configurados, cuentas de gasto admitidas, quien registra es
     administrador o contador, asiento de la factura).
   - ``invoicing_purchase_line_guard``: las líneas solo cambian en borrador; cuenta de
     gasto admitida, activa, que admite movimientos, sin subcuentas y sin tercero;
     importe = cantidad × precio × (1 − descuento/100) redondeado.
   - ``invoicing_purchase_sequence_guard`` y ``invoicing_purchase_sequence_used``
     (diferido): numeración sin huecos.
   - ``invoicing_purchase_company_currency_guard`` (core_company): la moneda base no
     cambia si la empresa tiene facturas de compra (también borradores). Completa el
     guard de la 6a (pendiente en ARCHITECTURE.md).
   - ``invoicing_purchase_entry_reversal_guard`` (asientos): el asiento de una factura de
     compra no se revierte (se corregirá con la 6c, como D-082).
   Todas con ``search_path`` fijo; las que leen otras tablas con RLS durante la
   confirmación fijan ``app.company_id`` y lo restauran.

Reversible solo sin pérdida de datos: al revertir, la primera operación bloquea las
tablas y se niega si alguna empresa tiene facturas de compra, series o configuración de
compras.
"""

from django.conf import settings
from django.db import migrations

from apps.core.rls import (
    FUNCTION_SEARCH_PATH,
    enable_company_rls,
    restrict_app_update_to_columns,
    revoke_from_app_role,
    same_company_fk,
)

COMPANY = "core_company"
SETTINGS = "invoicing_purchasingsettings"
INVOICE = "invoicing_purchaseinvoice"
LINE = "invoicing_purchaseinvoiceline"
SEQUENCE = "invoicing_purchaseinvoicesequence"
ACCOUNT = "accounting_account"
JOURNAL = "accounting_journal"
FISCAL_YEAR = "accounting_fiscalyear"
ENTRY = "accounting_journalentry"
ENTRY_LINE = "accounting_journalentryline"
PARTY = "parties_party"
TIME_ZONE = settings.TIME_ZONE

SETTINGS_COLUMNS = (
    "purchase_journal_id",
    "payable_account_id",
    "default_expense_account_id",
    "extra_expense_prefixes",
    "updated_at",
    "updated_by_id",
)
INVOICE_COLUMNS = (
    "status",
    "supplier_id",
    "currency",
    "supplier_invoice_number",
    "supplier_invoice_number_normalized",
    "supplier_invoice_date",
    "registration_date",
    "due_date",
    "notes",
    "total",
    "fiscal_year_id",
    "sequence_number",
    "number",
    "journal_entry_id",
    "supplier_name",
    "supplier_tax_id",
    "supplier_address",
    "supplier_city",
    "supplier_country",
    "supplier_kind",
    "updated_at",
    "registered_at",
    "registered_by_id",
)

# ------------------------------------------------------------------ configuración

SETTINGS_GUARD = f"""
CREATE TRIGGER invoicing_purchasing_settings_guard BEFORE UPDATE OR DELETE ON {SETTINGS}
    FOR EACH ROW EXECUTE FUNCTION invoicing_config_guard();
CREATE TRIGGER invoicing_purchasing_settings_no_truncate BEFORE TRUNCATE ON {SETTINGS}
    FOR EACH STATEMENT EXECUTE FUNCTION invoicing_config_guard();
"""

SETTINGS_GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS invoicing_purchasing_settings_no_truncate ON {SETTINGS};
DROP TRIGGER IF EXISTS invoicing_purchasing_settings_guard ON {SETTINGS};
"""

# Regla de gastos (apps.invoicing.purchase_models.expense_account_allowed).
EXPENSE_RULE = f"""
CREATE FUNCTION invoicing_expense_code_allowed(p_code text, p_prefixes text[])
RETURNS boolean LANGUAGE sql IMMUTABLE
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
    SELECT p_code IS NOT NULL AND p_code !~ '^(603|609|68|69)' AND (
        p_code ~ '^(60|61|62|63)'
        OR EXISTS (SELECT 1 FROM unnest(coalesce(p_prefixes, '{{}}'::text[])) AS x(prefix)
                    WHERE x.prefix IS NOT NULL AND starts_with(p_code, x.prefix))
    );
$$;

CREATE FUNCTION invoicing_purchasing_settings_rules() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_code text;
BEGIN
    IF NEW.extra_expense_prefixes IS NULL
       OR coalesce(array_ndims(NEW.extra_expense_prefixes), 1) <> 1
       OR cardinality(NEW.extra_expense_prefixes) > 20
       OR EXISTS (SELECT 1 FROM unnest(NEW.extra_expense_prefixes) AS x(prefix)
                   WHERE x.prefix IS NULL OR x.prefix !~ '^6[0-9]{{1,9}}$'
                      OR x.prefix ~ '^(603|609|68|69)')
       OR (SELECT count(DISTINCT x.prefix) FROM unnest(NEW.extra_expense_prefixes) AS x(prefix))
          <> cardinality(NEW.extra_expense_prefixes) THEN
        RAISE EXCEPTION 'Los prefijos de gasto adicionales deben ser de la clase 6, de 2 a 10 cifras, sin empezar por 603, 609, 68 ni 69, sin repetir y como mucho 20'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.payable_account_id IS NOT NULL THEN
        SELECT code INTO v_code FROM {ACCOUNT}
         WHERE id = NEW.payable_account_id AND company_id = NEW.company_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'La cuenta % no existe en esta empresa', NEW.payable_account_id
                USING ERRCODE = '23503';
        END IF;
        IF NOT starts_with(v_code, '40') THEN
            RAISE EXCEPTION 'La cuenta de proveedores % debe empezar por 40', v_code
                USING ERRCODE = '23514';
        END IF;
    END IF;
    IF NEW.default_expense_account_id IS NOT NULL THEN
        SELECT code INTO v_code FROM {ACCOUNT}
         WHERE id = NEW.default_expense_account_id AND company_id = NEW.company_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'La cuenta % no existe en esta empresa', NEW.default_expense_account_id
                USING ERRCODE = '23503';
        END IF;
        IF NOT invoicing_expense_code_allowed(v_code, NEW.extra_expense_prefixes) THEN
            RAISE EXCEPTION 'La cuenta de gasto por defecto % no está admitida (60-63 salvo 603/609, u otros prefijos configurados; nunca 68 ni 69)',
                v_code USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invoicing_purchasing_settings_rules BEFORE INSERT OR UPDATE ON {SETTINGS}
    FOR EACH ROW EXECUTE FUNCTION invoicing_purchasing_settings_rules();
"""

EXPENSE_RULE_REVERSE = f"""
DROP TRIGGER IF EXISTS invoicing_purchasing_settings_rules ON {SETTINGS};
DROP FUNCTION IF EXISTS invoicing_purchasing_settings_rules();
DROP FUNCTION IF EXISTS invoicing_expense_code_allowed(text, text[]);
"""

# ------------------------------------------------------------------------ facturas

INVOICE_GUARD = f"""
CREATE FUNCTION invoicing_purchase_invoice_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_today date := (now() AT TIME ZONE '{TIME_ZONE}')::date;
    v_base text;
    v_fy_start date;
    v_fy_end date;
    v_last bigint;
    v_prev_date date;
    v_count bigint;
    v_sum numeric;
    v_entry_date date;
    v_entry_document_date date;
    v_entry_reference text;
    v_entry_reversal bigint;
    v_entry_journal bigint;
    v_seq_text text;
    v_journal bigint;
    v_payable bigint;
    v_prefixes text[];
    v_party record;
BEGIN
    IF TG_OP = 'TRUNCATE' THEN
        RAISE EXCEPTION 'Las facturas de compra no se vacían' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF OLD.status IS DISTINCT FROM 'draft' THEN
            RAISE EXCEPTION 'La factura de compra % está registrada: no se borra', OLD.number
                USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF OLD.status IS DISTINCT FROM 'draft' THEN
            RAISE EXCEPTION 'La factura de compra % está registrada: no se modifica', OLD.number
                USING ERRCODE = '23514';
        END IF;
        IF NEW.id IS DISTINCT FROM OLD.id
           OR NEW.company_id IS DISTINCT FROM OLD.company_id
           OR NEW.created_at IS DISTINCT FROM OLD.created_at
           OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id THEN
            RAISE EXCEPTION 'El id, la empresa y la creación de una factura de compra no cambian'
                USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.status IS DISTINCT FROM 'draft' THEN
        RAISE EXCEPTION 'Una factura de compra se crea en borrador' USING ERRCODE = '23514';
    END IF;

    -- Moneda base leída con la empresa FOR SHARE (espera a un cambio en curso).
    SELECT base_currency INTO v_base FROM {COMPANY} WHERE id = NEW.company_id FOR SHARE;
    IF v_base IS NULL OR NEW.currency IS DISTINCT FROM v_base THEN
        RAISE EXCEPTION 'La moneda de la factura de compra (%) debe ser la moneda base de la empresa (%)',
            NEW.currency, v_base USING ERRCODE = '23514';
    END IF;
    IF NEW.supplier_invoice_date IS NULL OR NEW.supplier_invoice_date > v_today THEN
        RAISE EXCEPTION 'La fecha de la factura del proveedor (%) es posterior a hoy (%)',
            NEW.supplier_invoice_date, v_today USING ERRCODE = '23514';
    END IF;
    -- Número normalizado: exacto si el número del proveedor es ASCII (NFKC no cambia el
    -- ASCII: mayúsculas y solo letras y cifras); si no, la forma la exige un CHECK.
    IF NEW.supplier_invoice_number ~ '^[\\x01-\\x7F]*$'
       AND NEW.supplier_invoice_number_normalized IS DISTINCT FROM
           upper(regexp_replace(NEW.supplier_invoice_number, '[^A-Za-z0-9]', '', 'g')) THEN
        RAISE EXCEPTION 'El número normalizado de la factura del proveedor no corresponde a su número'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.status = 'draft' THEN
        RETURN NEW;
    END IF;

    -- Registro: borrador -> registrada. La base fija la fecha y hora del registro.
    NEW.registered_at := now();
    IF NEW.registration_date IS NULL OR NEW.registration_date > v_today THEN
        RAISE EXCEPTION 'La fecha de registro (%) es posterior a hoy (%)', NEW.registration_date,
            v_today USING ERRCODE = '23514';
    END IF;

    SELECT start_date, end_date INTO v_fy_start, v_fy_end FROM {FISCAL_YEAR}
     WHERE id = NEW.fiscal_year_id AND company_id = NEW.company_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El ejercicio % no existe en esta empresa', NEW.fiscal_year_id
            USING ERRCODE = '23503';
    END IF;
    IF NEW.registration_date < v_fy_start OR NEW.registration_date > v_fy_end THEN
        RAISE EXCEPTION 'La fecha de registro % no está en el ejercicio de la serie',
            NEW.registration_date USING ERRCODE = '23514';
    END IF;

    -- Número: el que acaba de dar la serie del ejercicio, FC-AAAA-NNNNNN.
    SELECT last_value INTO v_last FROM {SEQUENCE}
     WHERE company_id = NEW.company_id AND fiscal_year_id = NEW.fiscal_year_id;
    IF v_last IS NULL OR NEW.sequence_number IS DISTINCT FROM v_last THEN
        RAISE EXCEPTION 'El número % no es el que acaba de asignar la serie', NEW.sequence_number
            USING ERRCODE = '23514';
    END IF;
    v_seq_text := NEW.sequence_number::text;
    IF NEW.number IS DISTINCT FROM
       'FC-' || lpad(extract(year FROM v_fy_start)::int::text, 4, '0') || '-'
       || lpad(v_seq_text, greatest(6, length(v_seq_text)), '0') THEN
        RAISE EXCEPTION 'El número de registro % no corresponde a la serie', NEW.number
            USING ERRCODE = '23514';
    END IF;

    -- Número y fecha de registro en el mismo orden (bajo el bloqueo de la serie).
    SELECT max(registration_date) INTO v_prev_date FROM {INVOICE}
     WHERE company_id = NEW.company_id AND fiscal_year_id = NEW.fiscal_year_id
       AND status = 'registered' AND id <> NEW.id;
    IF v_prev_date > NEW.registration_date THEN
        RAISE EXCEPTION 'La fecha de registro % es anterior a la de la última factura registrada de la serie (%)',
            NEW.registration_date, v_prev_date USING ERRCODE = '23514';
    END IF;

    SELECT count(*), coalesce(sum(amount), 0) INTO v_count, v_sum FROM {LINE}
     WHERE company_id = NEW.company_id AND invoice_id = NEW.id;
    IF v_count = 0 OR NEW.total IS DISTINCT FROM v_sum OR NEW.total <= 0 THEN
        RAISE EXCEPTION 'La factura de compra necesita líneas y un total positivo igual a su suma'
            USING ERRCODE = '23514';
    END IF;

    SELECT is_active, is_supplier, name, tax_id, address, city, country, kind INTO v_party
      FROM {PARTY} WHERE id = NEW.supplier_id AND company_id = NEW.company_id FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El proveedor % no existe en esta empresa', NEW.supplier_id
            USING ERRCODE = '23503';
    END IF;
    IF NOT v_party.is_active OR NOT v_party.is_supplier THEN
        RAISE EXCEPTION 'El proveedor % debe estar activo y marcado como proveedor', NEW.supplier_id
            USING ERRCODE = '23514';
    END IF;
    IF NEW.supplier_name IS DISTINCT FROM v_party.name
       OR NEW.supplier_tax_id IS DISTINCT FROM v_party.tax_id
       OR NEW.supplier_address IS DISTINCT FROM v_party.address
       OR NEW.supplier_city IS DISTINCT FROM v_party.city
       OR NEW.supplier_country IS DISTINCT FROM v_party.country
       OR NEW.supplier_kind IS DISTINCT FROM v_party.kind THEN
        RAISE EXCEPTION 'La copia fija del proveedor de la factura % no coincide con su ficha', NEW.number
            USING ERRCODE = '23514';
    END IF;

    SELECT purchase_journal_id, payable_account_id, extra_expense_prefixes
      INTO v_journal, v_payable, v_prefixes
      FROM {SETTINGS} WHERE company_id = NEW.company_id FOR SHARE;
    IF v_journal IS NULL OR v_payable IS NULL THEN
        RAISE EXCEPTION 'Falta configurar el diario de compras o la cuenta de proveedores'
            USING ERRCODE = '23514';
    END IF;
    IF EXISTS (
        SELECT 1 FROM {LINE} l JOIN {ACCOUNT} a ON a.id = l.account_id AND a.company_id = l.company_id
         WHERE l.company_id = NEW.company_id AND l.invoice_id = NEW.id
           AND NOT invoicing_expense_code_allowed(a.code, v_prefixes)
    ) THEN
        RAISE EXCEPTION 'La factura de compra % tiene líneas con cuentas de gasto no admitidas', NEW.number
            USING ERRCODE = '23514';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM core_membership m
          JOIN core_user u ON u.id = m.user_id
          JOIN {COMPANY} c ON c.id = m.company_id
         WHERE m.user_id = NEW.registered_by_id AND m.company_id = NEW.company_id
           AND m.is_active AND u.is_active AND c.is_active
           AND m.role IN ('admin', 'accountant')
    ) THEN
        RAISE EXCEPTION 'Quien registra debe ser administrador o contador activo de la empresa'
            USING ERRCODE = '23514';
    END IF;

    -- Asiento: de la empresa, en el diario de compras configurado, no es una reversión,
    -- con fecha = fecha de registro, justificante = número del proveedor y fecha del
    -- justificante = fecha de la factura del proveedor; abono a la cuenta de proveedores
    -- configurada con el proveedor por el total y cargo por cuenta de gasto igual a la
    -- suma de las líneas de esa cuenta.
    SELECT date, document_date, document_reference, reversal_of_id, journal_id
      INTO v_entry_date, v_entry_document_date, v_entry_reference, v_entry_reversal,
           v_entry_journal
      FROM {ENTRY} WHERE id = NEW.journal_entry_id AND company_id = NEW.company_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El asiento % no existe en esta empresa', NEW.journal_entry_id
            USING ERRCODE = '23503';
    END IF;
    IF v_entry_reversal IS NOT NULL OR v_entry_date IS DISTINCT FROM NEW.registration_date
       OR v_entry_document_date IS DISTINCT FROM NEW.supplier_invoice_date
       OR v_entry_reference IS DISTINCT FROM NEW.supplier_invoice_number
       OR v_entry_journal IS DISTINCT FROM v_journal THEN
        RAISE EXCEPTION 'El asiento % no corresponde a la factura de compra %', NEW.journal_entry_id,
            NEW.number USING ERRCODE = '23514';
    END IF;
    IF EXISTS (
        SELECT 1 FROM {ENTRY_LINE}
         WHERE company_id = NEW.company_id AND entry_id = NEW.journal_entry_id AND credit > 0
           AND (party_id IS DISTINCT FROM NEW.supplier_id
                OR account_id IS DISTINCT FROM v_payable)
    ) OR (
        SELECT coalesce(sum(credit), 0) FROM {ENTRY_LINE}
         WHERE company_id = NEW.company_id AND entry_id = NEW.journal_entry_id
    ) IS DISTINCT FROM NEW.total THEN
        RAISE EXCEPTION 'El abono del asiento % no es el total de la factura al proveedor en la cuenta de proveedores configurada',
            NEW.journal_entry_id USING ERRCODE = '23514';
    END IF;
    IF EXISTS (
        (SELECT account_id, sum(amount) FROM {LINE}
          WHERE company_id = NEW.company_id AND invoice_id = NEW.id
          GROUP BY account_id HAVING sum(amount) > 0
         EXCEPT
         SELECT account_id, sum(debit) FROM {ENTRY_LINE}
          WHERE company_id = NEW.company_id AND entry_id = NEW.journal_entry_id AND debit > 0
          GROUP BY account_id)
        UNION ALL
        (SELECT account_id, sum(debit) FROM {ENTRY_LINE}
          WHERE company_id = NEW.company_id AND entry_id = NEW.journal_entry_id AND debit > 0
          GROUP BY account_id
         EXCEPT
         SELECT account_id, sum(amount) FROM {LINE}
          WHERE company_id = NEW.company_id AND invoice_id = NEW.id
          GROUP BY account_id HAVING sum(amount) > 0)
    ) THEN
        RAISE EXCEPTION 'Los cargos del asiento % no coinciden con las líneas de la factura de compra',
            NEW.journal_entry_id USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invoicing_purchase_invoice_guard BEFORE INSERT OR UPDATE OR DELETE ON {INVOICE}
    FOR EACH ROW EXECUTE FUNCTION invoicing_purchase_invoice_guard();
CREATE TRIGGER invoicing_purchase_invoice_no_truncate BEFORE TRUNCATE ON {INVOICE}
    FOR EACH STATEMENT EXECUTE FUNCTION invoicing_purchase_invoice_guard();
"""

INVOICE_GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS invoicing_purchase_invoice_no_truncate ON {INVOICE};
DROP TRIGGER IF EXISTS invoicing_purchase_invoice_guard ON {INVOICE};
DROP FUNCTION IF EXISTS invoicing_purchase_invoice_guard();
"""

# ------------------------------------------------------------------------- líneas

LINE_GUARD = f"""
CREATE FUNCTION invoicing_purchase_line_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_invoice bigint;
    v_company bigint;
    v_status text;
    v_currency text;
    v_decimals int;
    v_code text;
    v_active boolean;
    v_allows boolean;
    v_requires_party boolean;
    v_prefixes text[];
BEGIN
    IF TG_OP = 'TRUNCATE' THEN
        RAISE EXCEPTION 'Las líneas de factura de compra no se vacían' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'DELETE' THEN
        v_invoice := OLD.invoice_id;
        v_company := OLD.company_id;
    ELSE
        v_invoice := NEW.invoice_id;
        v_company := NEW.company_id;
    END IF;
    IF TG_OP = 'UPDATE' AND (NEW.id IS DISTINCT FROM OLD.id
                             OR NEW.company_id IS DISTINCT FROM OLD.company_id
                             OR NEW.invoice_id IS DISTINCT FROM OLD.invoice_id) THEN
        RAISE EXCEPTION 'Una línea no cambia de factura ni de empresa' USING ERRCODE = '23514';
    END IF;
    SELECT status, currency INTO v_status, v_currency FROM {INVOICE}
     WHERE id = v_invoice AND company_id = v_company FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'La factura de compra % no existe en esta empresa', v_invoice
            USING ERRCODE = '23503';
    END IF;
    IF v_status IS DISTINCT FROM 'draft' THEN
        RAISE EXCEPTION 'Las líneas de una factura de compra registrada no cambian'
            USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;

    SELECT code, is_active, allows_posting, requires_party
      INTO v_code, v_active, v_allows, v_requires_party
      FROM {ACCOUNT} WHERE id = NEW.account_id AND company_id = NEW.company_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'La cuenta % no existe en esta empresa', NEW.account_id
            USING ERRCODE = '23503';
    END IF;
    IF left(v_code, 1) IS DISTINCT FROM '6' THEN
        RAISE EXCEPTION 'La cuenta % no es de gastos (clase 6)', v_code USING ERRCODE = '23514';
    END IF;
    SELECT extra_expense_prefixes INTO v_prefixes FROM {SETTINGS}
     WHERE company_id = NEW.company_id;
    IF NOT invoicing_expense_code_allowed(v_code, v_prefixes) THEN
        RAISE EXCEPTION 'La cuenta % no está admitida en las facturas de compra', v_code
            USING ERRCODE = '23514';
    END IF;
    IF NOT v_active OR NOT v_allows OR v_requires_party
       OR EXISTS (SELECT 1 FROM {ACCOUNT} WHERE parent_id = NEW.account_id
                     AND company_id = NEW.company_id) THEN
        RAISE EXCEPTION 'La cuenta % debe estar activa, admitir movimientos, no tener subcuentas y no exigir tercero',
            v_code USING ERRCODE = '23514';
    END IF;

    v_decimals := CASE v_currency WHEN 'XAF' THEN 0 ELSE 2 END;
    IF NEW.amount IS DISTINCT FROM
       round(NEW.quantity * NEW.unit_price * (100 - NEW.discount_percent) * 0.01, v_decimals) THEN
        RAISE EXCEPTION 'El importe de la línea % no es cantidad × precio − descuento, redondeado',
            NEW.line_no USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invoicing_purchase_line_guard BEFORE INSERT OR UPDATE OR DELETE ON {LINE}
    FOR EACH ROW EXECUTE FUNCTION invoicing_purchase_line_guard();
CREATE TRIGGER invoicing_purchase_line_no_truncate BEFORE TRUNCATE ON {LINE}
    FOR EACH STATEMENT EXECUTE FUNCTION invoicing_purchase_line_guard();
"""

LINE_GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS invoicing_purchase_line_no_truncate ON {LINE};
DROP TRIGGER IF EXISTS invoicing_purchase_line_guard ON {LINE};
DROP FUNCTION IF EXISTS invoicing_purchase_line_guard();
"""

# ------------------------------------------------------------------- numeración

SEQUENCE_GUARDS = f"""
CREATE FUNCTION invoicing_purchase_sequence_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    IF TG_OP IN ('DELETE', 'TRUNCATE') THEN
        RAISE EXCEPTION 'Las series de facturas recibidas no se borran' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'INSERT' AND NEW.last_value IS DISTINCT FROM 1 THEN
        RAISE EXCEPTION 'Una serie de facturas recibidas nueva empieza en 1' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' AND (NEW.id IS DISTINCT FROM OLD.id
                             OR NEW.company_id IS DISTINCT FROM OLD.company_id
                             OR NEW.fiscal_year_id IS DISTINCT FROM OLD.fiscal_year_id
                             OR NEW.last_value IS DISTINCT FROM OLD.last_value + 1) THEN
        RAISE EXCEPTION 'Una serie de facturas recibidas solo puede avanzar de uno en uno'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invoicing_purchase_sequence_guard BEFORE INSERT OR UPDATE OR DELETE ON {SEQUENCE}
    FOR EACH ROW EXECUTE FUNCTION invoicing_purchase_sequence_guard();
CREATE TRIGGER invoicing_purchase_sequence_no_truncate BEFORE TRUNCATE ON {SEQUENCE}
    FOR EACH STATEMENT EXECUTE FUNCTION invoicing_purchase_sequence_guard();

CREATE FUNCTION invoicing_purchase_sequence_used() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_exists boolean;
BEGIN
    PERFORM set_config('app.company_id', NEW.company_id::text, true);
    SELECT EXISTS (
        SELECT 1 FROM {INVOICE}
         WHERE company_id = NEW.company_id AND fiscal_year_id = NEW.fiscal_year_id
           AND sequence_number = NEW.last_value AND status = 'registered'
    ) INTO v_exists;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF NOT v_exists THEN
        RAISE EXCEPTION 'Serie de facturas recibidas del ejercicio %: el número % se asignó sin factura (hueco)',
            NEW.fiscal_year_id, NEW.last_value USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
CREATE CONSTRAINT TRIGGER invoicing_purchase_sequence_used AFTER INSERT OR UPDATE ON {SEQUENCE}
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION invoicing_purchase_sequence_used();
"""

SEQUENCE_GUARDS_REVERSE = f"""
DROP TRIGGER IF EXISTS invoicing_purchase_sequence_used ON {SEQUENCE};
DROP FUNCTION IF EXISTS invoicing_purchase_sequence_used();
DROP TRIGGER IF EXISTS invoicing_purchase_sequence_no_truncate ON {SEQUENCE};
DROP TRIGGER IF EXISTS invoicing_purchase_sequence_guard ON {SEQUENCE};
DROP FUNCTION IF EXISTS invoicing_purchase_sequence_guard();
"""

# ------------------------------------------------ moneda base y reversión de asientos

COMPANY_GUARDS = f"""
CREATE FUNCTION invoicing_purchase_company_currency_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_prev text;
    v_has_invoices boolean;
BEGIN
    IF NEW.base_currency IS NOT DISTINCT FROM OLD.base_currency THEN
        RETURN NEW;
    END IF;
    v_prev := current_setting('app.company_id', true);
    PERFORM set_config('app.company_id', OLD.id::text, true);
    SELECT EXISTS (SELECT 1 FROM {INVOICE} WHERE company_id = OLD.id) INTO v_has_invoices;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_has_invoices THEN
        RAISE EXCEPTION 'La empresa % ya tiene facturas de compra: no se puede cambiar su moneda base',
            OLD.id USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invoicing_purchase_company_currency_guard BEFORE UPDATE ON {COMPANY}
    FOR EACH ROW EXECUTE FUNCTION invoicing_purchase_company_currency_guard();

CREATE FUNCTION invoicing_purchase_entry_reversal_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    IF NEW.reversal_of_id IS NOT NULL AND EXISTS (
        SELECT 1 FROM {INVOICE}
         WHERE company_id = NEW.company_id AND journal_entry_id = NEW.reversal_of_id
    ) THEN
        RAISE EXCEPTION 'El asiento % es de una factura de compra: no se revierte',
            NEW.reversal_of_id USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invoicing_purchase_entry_reversal_guard BEFORE INSERT ON {ENTRY}
    FOR EACH ROW EXECUTE FUNCTION invoicing_purchase_entry_reversal_guard();
"""

COMPANY_GUARDS_REVERSE = f"""
DROP TRIGGER IF EXISTS invoicing_purchase_entry_reversal_guard ON {ENTRY};
DROP FUNCTION IF EXISTS invoicing_purchase_entry_reversal_guard();
DROP TRIGGER IF EXISTS invoicing_purchase_company_currency_guard ON {COMPANY};
DROP FUNCTION IF EXISTS invoicing_purchase_company_currency_guard();
"""

REVERT_GUARD = f"""
LOCK TABLE {INVOICE}, {LINE}, {SEQUENCE}, {SETTINGS} IN SHARE ROW EXCLUSIVE MODE;
DO $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_company record;
    v_found boolean := false;
BEGIN
    FOR v_company IN SELECT id FROM {COMPANY} ORDER BY id LOOP
        PERFORM set_config('app.company_id', v_company.id::text, true);
        IF EXISTS (SELECT 1 FROM {INVOICE} WHERE company_id = v_company.id)
           OR EXISTS (SELECT 1 FROM {SEQUENCE} WHERE company_id = v_company.id)
           OR EXISTS (SELECT 1 FROM {SETTINGS} WHERE company_id = v_company.id) THEN
            v_found := true;
        END IF;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_found THEN
        RAISE EXCEPTION 'No se pueden revertir las facturas de compra sin perder información: hay empresas con datos de compras';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [("invoicing", "0003_purchase_invoices")]

    operations = [
        *(enable_company_rls(t) for t in (SETTINGS, INVOICE, LINE, SEQUENCE)),
        same_company_fk(SETTINGS, "purchase_journal_id", JOURNAL),
        same_company_fk(SETTINGS, "payable_account_id", ACCOUNT),
        same_company_fk(SETTINGS, "default_expense_account_id", ACCOUNT),
        same_company_fk(INVOICE, "supplier_id", PARTY),
        same_company_fk(INVOICE, "fiscal_year_id", FISCAL_YEAR),
        same_company_fk(INVOICE, "journal_entry_id", ENTRY),
        same_company_fk(LINE, "invoice_id", INVOICE),
        same_company_fk(LINE, "account_id", ACCOUNT),
        same_company_fk(SEQUENCE, "fiscal_year_id", FISCAL_YEAR),
        revoke_from_app_role(SETTINGS, "DELETE, TRUNCATE"),
        restrict_app_update_to_columns(SETTINGS, SETTINGS_COLUMNS),
        revoke_from_app_role(INVOICE, "TRUNCATE"),
        restrict_app_update_to_columns(INVOICE, INVOICE_COLUMNS),
        revoke_from_app_role(LINE, "UPDATE, TRUNCATE"),
        revoke_from_app_role(SEQUENCE, "DELETE, TRUNCATE"),
        restrict_app_update_to_columns(SEQUENCE, ("last_value",)),
        migrations.RunSQL(SETTINGS_GUARD, reverse_sql=SETTINGS_GUARD_REVERSE),
        migrations.RunSQL(EXPENSE_RULE, reverse_sql=EXPENSE_RULE_REVERSE),
        migrations.RunSQL(INVOICE_GUARD, reverse_sql=INVOICE_GUARD_REVERSE),
        migrations.RunSQL(LINE_GUARD, reverse_sql=LINE_GUARD_REVERSE),
        migrations.RunSQL(SEQUENCE_GUARDS, reverse_sql=SEQUENCE_GUARDS_REVERSE),
        migrations.RunSQL(COMPANY_GUARDS, reverse_sql=COMPANY_GUARDS_REVERSE),
        migrations.RunSQL(migrations.RunSQL.noop, reverse_sql=REVERT_GUARD),
    ]
