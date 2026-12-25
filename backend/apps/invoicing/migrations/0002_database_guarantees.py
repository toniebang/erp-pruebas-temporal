"""Garantías en la base de la facturación (función 6a).

1. RLS forzada por empresa en las cinco tablas y claves foráneas compuestas
   (company_id, x) -> (company_id, id) hacia diarios, cuentas, terceros, ejercicios,
   asientos y facturas.
2. Permisos del rol de la aplicación:
   - datos fiscales y configuración: sin DELETE ni TRUNCATE; UPDATE solo de los campos
     editables;
   - facturas: sin TRUNCATE; UPDATE de todo salvo id, empresa y creación; DELETE solo
     de borradores (trigger);
   - líneas: sin UPDATE ni TRUNCATE (un borrador sustituye sus líneas: DELETE + INSERT);
   - serie: sin DELETE ni TRUNCATE; UPDATE solo de ``last_value``.
3. Triggers (SQLSTATE 23514 salvo "no existe": 23503):
   - ``invoicing_config_guard``: datos fiscales y configuración no se borran; id y empresa
     no cambian.
   - ``invoicing_settings_rules``: la cuenta de clientes empieza por 41; la de ingresos
     por defecto cumple la regla de ingresos; los prefijos adicionales son de la clase 7,
     de 2 a 10 cifras, sin empezar por 72, 73, 78, 79 ni 709, sin repetir y como mucho 20.
   - ``invoicing_revenue_code_allowed(code, prefixes)``: regla de ingresos (prefijo 70 o
     uno de los prefijos adicionales de la configuración, y NUNCA 709).
   - ``invoicing_invoice_guard``: una factura nace en borrador con la moneda base de la
     empresa (leída con la empresa bloqueada FOR SHARE: espera a un cambio de moneda en
     curso); una emitida no se modifica ni se borra; la emisión (borrador -> emitida)
     exige todas las reglas de la cabecera de ``apps.invoicing.models``, también que el
     diario y la cuenta de clientes del asiento sean los configurados y que la copia fija
     sea igual al perfil fiscal, al NIF de la empresa y a la ficha del cliente.
   - ``invoicing_line_guard``: las líneas solo cambian en borrador (bloquea la factura
     FOR SHARE); cuenta admitida por la regla de ingresos, que admite movimientos,
     activa, sin subcuentas y sin tercero; importe = cantidad × precio × (1 −
     descuento/100) redondeado a los decimales de la moneda (mitad hacia arriba).
   - ``invoicing_sequence_guard``: la serie empieza en 1, avanza de uno en uno, no
     cambia de ejercicio ni se borra.
   - ``invoicing_sequence_used`` (constraint trigger diferido): al confirmar, el último
     número dado por cada serie tiene su factura emitida (sin huecos).
   - ``invoicing_company_currency_guard`` (core_company): la moneda base no cambia si la
     empresa tiene facturas (también borradores) ni si el capital social del perfil
     fiscal tiene más decimales de los que admite la nueva moneda.
   - ``invoicing_entry_reversal_guard`` (asientos): el asiento de una factura no se
     revierte con una reversión contable; la factura se corregirá con un abono (función
     6c). POR VERIFICAR que la rectificación deba ser siempre un documento (FA15).
   Todas con ``search_path`` fijo. Las que consultan otras tablas con RLS durante la
   confirmación fijan ``app.company_id`` a la empresa de la fila y lo restauran.

Reversible solo sin pérdida de datos: al revertir, la primera operación bloquea las
tablas y se niega si alguna empresa tiene facturas, series, datos fiscales o
configuración de facturación.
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
PROFILE = "invoicing_companyfiscalprofile"
SETTINGS = "invoicing_invoicingsettings"
INVOICE = "invoicing_invoice"
LINE = "invoicing_invoiceline"
SEQUENCE = "invoicing_invoicesequence"
ACCOUNT = "accounting_account"
JOURNAL = "accounting_journal"
FISCAL_YEAR = "accounting_fiscalyear"
ENTRY = "accounting_journalentry"
ENTRY_LINE = "accounting_journalentryline"
PARTY = "parties_party"
TIME_ZONE = settings.TIME_ZONE

PROFILE_COLUMNS = (
    "legal_name",
    "street_address",
    "city",
    "region",
    "country",
    "legal_form",
    "share_capital",
    "trade_register_number",
    "trade_register_place",
    "updated_at",
    "updated_by_id",
)
SETTINGS_COLUMNS = (
    "sales_journal_id",
    "receivable_account_id",
    "default_revenue_account_id",
    "extra_revenue_prefixes",
    "updated_at",
    "updated_by_id",
)
INVOICE_COLUMNS = (
    "status",
    "customer_id",
    "currency",
    "issue_date",
    "due_date",
    "notes",
    "total",
    "fiscal_year_id",
    "sequence_number",
    "number",
    "journal_entry_id",
    "issuer_legal_name",
    "issuer_tax_id",
    "issuer_street_address",
    "issuer_city",
    "issuer_region",
    "issuer_country",
    "issuer_legal_form",
    "issuer_share_capital",
    "issuer_trade_register_number",
    "issuer_trade_register_place",
    "customer_name",
    "customer_tax_id",
    "customer_address",
    "customer_city",
    "customer_country",
    "customer_kind",
    "updated_at",
    "issued_at",
    "issued_by_id",
)

# ------------------------------------------------------------------ configuración

CONFIG_GUARD = f"""
CREATE FUNCTION invoicing_config_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    IF TG_OP IN ('DELETE', 'TRUNCATE') THEN
        RAISE EXCEPTION 'La tabla % no admite borrados', TG_TABLE_NAME USING ERRCODE = '23514';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.company_id IS DISTINCT FROM OLD.company_id THEN
        RAISE EXCEPTION 'El id y la empresa no cambian (%)', TG_TABLE_NAME
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invoicing_profile_guard BEFORE UPDATE OR DELETE ON {PROFILE}
    FOR EACH ROW EXECUTE FUNCTION invoicing_config_guard();
CREATE TRIGGER invoicing_profile_no_truncate BEFORE TRUNCATE ON {PROFILE}
    FOR EACH STATEMENT EXECUTE FUNCTION invoicing_config_guard();
CREATE TRIGGER invoicing_settings_guard BEFORE UPDATE OR DELETE ON {SETTINGS}
    FOR EACH ROW EXECUTE FUNCTION invoicing_config_guard();
CREATE TRIGGER invoicing_settings_no_truncate BEFORE TRUNCATE ON {SETTINGS}
    FOR EACH STATEMENT EXECUTE FUNCTION invoicing_config_guard();
"""

# Regla de ingresos (apps.invoicing.models.revenue_account_allowed). Inmutable: los
# prefijos los pasa quien llama (de la fila NEW de la configuración o de la tabla).
REVENUE_RULE = f"""
CREATE FUNCTION invoicing_revenue_code_allowed(p_code text, p_prefixes text[])
RETURNS boolean LANGUAGE sql IMMUTABLE
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
    SELECT p_code IS NOT NULL AND NOT starts_with(p_code, '709') AND (
        starts_with(p_code, '70')
        OR EXISTS (SELECT 1 FROM unnest(coalesce(p_prefixes, '{{}}'::text[])) AS x(prefix)
                    WHERE x.prefix IS NOT NULL AND starts_with(p_code, x.prefix))
    );
$$;

CREATE FUNCTION invoicing_settings_rules() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_code text;
BEGIN
    IF NEW.extra_revenue_prefixes IS NULL
       OR coalesce(array_ndims(NEW.extra_revenue_prefixes), 1) <> 1
       OR cardinality(NEW.extra_revenue_prefixes) > 20
       OR EXISTS (SELECT 1 FROM unnest(NEW.extra_revenue_prefixes) AS x(prefix)
                   WHERE x.prefix IS NULL OR x.prefix !~ '^7[0-9]{{1,9}}$'
                      OR x.prefix ~ '^(72|73|78|79|709)')
       OR (SELECT count(DISTINCT x.prefix) FROM unnest(NEW.extra_revenue_prefixes) AS x(prefix))
          <> cardinality(NEW.extra_revenue_prefixes) THEN
        RAISE EXCEPTION 'Los prefijos de ingresos adicionales deben ser de la clase 7, de 2 a 10 cifras, sin empezar por 72, 73, 78, 79 ni 709, sin repetir y como mucho 20'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.receivable_account_id IS NOT NULL THEN
        SELECT code INTO v_code FROM {ACCOUNT}
         WHERE id = NEW.receivable_account_id AND company_id = NEW.company_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'La cuenta % no existe en esta empresa', NEW.receivable_account_id
                USING ERRCODE = '23503';
        END IF;
        IF NOT starts_with(v_code, '41') THEN
            RAISE EXCEPTION 'La cuenta de clientes % debe empezar por 41', v_code
                USING ERRCODE = '23514';
        END IF;
    END IF;
    IF NEW.default_revenue_account_id IS NOT NULL THEN
        SELECT code INTO v_code FROM {ACCOUNT}
         WHERE id = NEW.default_revenue_account_id AND company_id = NEW.company_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'La cuenta % no existe en esta empresa', NEW.default_revenue_account_id
                USING ERRCODE = '23503';
        END IF;
        IF NOT invoicing_revenue_code_allowed(v_code, NEW.extra_revenue_prefixes) THEN
            RAISE EXCEPTION 'La cuenta de ingresos por defecto % no está admitida (70 salvo 709 u otros prefijos configurados)',
                v_code USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invoicing_settings_rules BEFORE INSERT OR UPDATE ON {SETTINGS}
    FOR EACH ROW EXECUTE FUNCTION invoicing_settings_rules();
"""

REVENUE_RULE_REVERSE = f"""
DROP TRIGGER IF EXISTS invoicing_settings_rules ON {SETTINGS};
DROP FUNCTION IF EXISTS invoicing_settings_rules();
DROP FUNCTION IF EXISTS invoicing_revenue_code_allowed(text, text[]);
"""

CONFIG_GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS invoicing_settings_no_truncate ON {SETTINGS};
DROP TRIGGER IF EXISTS invoicing_settings_guard ON {SETTINGS};
DROP TRIGGER IF EXISTS invoicing_profile_no_truncate ON {PROFILE};
DROP TRIGGER IF EXISTS invoicing_profile_guard ON {PROFILE};
DROP FUNCTION IF EXISTS invoicing_config_guard();
"""

# ------------------------------------------------------------------------ facturas

INVOICE_GUARD = f"""
CREATE FUNCTION invoicing_invoice_guard() RETURNS trigger LANGUAGE plpgsql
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
    v_active boolean;
    v_is_customer boolean;
    v_entry_date date;
    v_entry_reference text;
    v_entry_reversal bigint;
    v_entry_journal bigint;
    v_seq_text text;
    v_company_tax_id text;
    v_sales_journal bigint;
    v_receivable bigint;
    v_prefixes text[];
    v_profile record;
    v_party record;
BEGIN
    IF TG_OP = 'TRUNCATE' THEN
        RAISE EXCEPTION 'Las facturas no se vacían' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF OLD.status IS DISTINCT FROM 'draft' THEN
            RAISE EXCEPTION 'La factura % está emitida: no se borra (se corrige con un abono)',
                OLD.number USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF OLD.status IS DISTINCT FROM 'draft' THEN
            RAISE EXCEPTION 'La factura % está emitida: no se modifica', OLD.number
                USING ERRCODE = '23514';
        END IF;
        IF NEW.id IS DISTINCT FROM OLD.id
           OR NEW.company_id IS DISTINCT FROM OLD.company_id
           OR NEW.created_at IS DISTINCT FROM OLD.created_at
           OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id THEN
            RAISE EXCEPTION 'El id, la empresa y la creación de una factura no cambian'
                USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.status IS DISTINCT FROM 'draft' THEN
        RAISE EXCEPTION 'Una factura se crea en borrador' USING ERRCODE = '23514';
    END IF;

    -- FOR SHARE (no KEY SHARE): espera a un cambio de la empresa en curso (moneda base,
    -- NIF) y después lee el valor confirmado. La comprobación de la clave foránea solo
    -- toma FOR KEY SHARE, que no espera a un UPDATE que no toca la clave.
    SELECT base_currency, tax_id INTO v_base, v_company_tax_id FROM {COMPANY}
     WHERE id = NEW.company_id FOR SHARE;
    IF v_base IS NULL OR NEW.currency IS DISTINCT FROM v_base THEN
        RAISE EXCEPTION 'La moneda de la factura (%) debe ser la moneda base de la empresa (%)',
            NEW.currency, v_base USING ERRCODE = '23514';
    END IF;
    IF NEW.status = 'draft' THEN
        RETURN NEW;
    END IF;

    -- Emisión: borrador -> emitida. La base fija la fecha y hora de emisión.
    NEW.issued_at := now();
    IF NEW.issue_date IS NULL OR NEW.issue_date > v_today THEN
        RAISE EXCEPTION 'La fecha de emisión (%) es posterior a hoy (%)', NEW.issue_date, v_today
            USING ERRCODE = '23514';
    END IF;

    SELECT start_date, end_date INTO v_fy_start, v_fy_end FROM {FISCAL_YEAR}
     WHERE id = NEW.fiscal_year_id AND company_id = NEW.company_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El ejercicio % no existe en esta empresa', NEW.fiscal_year_id
            USING ERRCODE = '23503';
    END IF;
    IF NEW.issue_date < v_fy_start OR NEW.issue_date > v_fy_end THEN
        RAISE EXCEPTION 'La fecha de emisión % no está en el ejercicio de la serie',
            NEW.issue_date USING ERRCODE = '23514';
    END IF;

    -- Número: el que acaba de dar la serie del ejercicio, con el formato FV-AAAA-NNNNNN
    -- (año del inicio del ejercicio).
    SELECT last_value INTO v_last FROM {SEQUENCE}
     WHERE company_id = NEW.company_id AND fiscal_year_id = NEW.fiscal_year_id;
    IF v_last IS NULL OR NEW.sequence_number IS DISTINCT FROM v_last THEN
        RAISE EXCEPTION 'El número % no es el que acaba de asignar la serie', NEW.sequence_number
            USING ERRCODE = '23514';
    END IF;
    v_seq_text := NEW.sequence_number::text;
    IF NEW.number IS DISTINCT FROM
       'FV-' || lpad(extract(year FROM v_fy_start)::int::text, 4, '0') || '-'
       || lpad(v_seq_text, greatest(6, length(v_seq_text)), '0') THEN
        RAISE EXCEPTION 'El número visible % no corresponde a la serie', NEW.number
            USING ERRCODE = '23514';
    END IF;

    -- Número y fecha en el mismo orden: bajo el bloqueo de la serie (la fila de la
    -- secuencia, que esta transacción acaba de actualizar).
    SELECT max(issue_date) INTO v_prev_date FROM {INVOICE}
     WHERE company_id = NEW.company_id AND fiscal_year_id = NEW.fiscal_year_id
       AND status = 'issued' AND id <> NEW.id;
    IF v_prev_date > NEW.issue_date THEN
        RAISE EXCEPTION 'La fecha de emisión % es anterior a la de la última factura de la serie (%)',
            NEW.issue_date, v_prev_date USING ERRCODE = '23514';
    END IF;

    SELECT count(*), coalesce(sum(amount), 0) INTO v_count, v_sum FROM {LINE}
     WHERE company_id = NEW.company_id AND invoice_id = NEW.id;
    IF v_count = 0 OR NEW.total IS DISTINCT FROM v_sum OR NEW.total <= 0 THEN
        RAISE EXCEPTION 'La factura necesita líneas y un total positivo igual a su suma'
            USING ERRCODE = '23514';
    END IF;

    SELECT is_active, is_customer, name, tax_id, address, city, country, kind INTO v_party
      FROM {PARTY} WHERE id = NEW.customer_id AND company_id = NEW.company_id FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El cliente % no existe en esta empresa', NEW.customer_id
            USING ERRCODE = '23503';
    END IF;
    IF NOT v_party.is_active OR NOT v_party.is_customer THEN
        RAISE EXCEPTION 'El cliente % debe estar activo y marcado como cliente', NEW.customer_id
            USING ERRCODE = '23514';
    END IF;

    -- Copia fija: igual a los datos actuales (empresa y cliente bloqueados FOR SHARE; el
    -- perfil se edita con la empresa bloqueada en exclusiva).
    IF NEW.customer_name IS DISTINCT FROM v_party.name
       OR NEW.customer_tax_id IS DISTINCT FROM v_party.tax_id
       OR NEW.customer_address IS DISTINCT FROM v_party.address
       OR NEW.customer_city IS DISTINCT FROM v_party.city
       OR NEW.customer_country IS DISTINCT FROM v_party.country
       OR NEW.customer_kind IS DISTINCT FROM v_party.kind THEN
        RAISE EXCEPTION 'La copia fija del cliente de la factura % no coincide con su ficha', NEW.number
            USING ERRCODE = '23514';
    END IF;
    SELECT legal_name, street_address, city, region, country, legal_form, share_capital,
           trade_register_number, trade_register_place INTO v_profile
      FROM {PROFILE} WHERE company_id = NEW.company_id FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'La empresa no tiene datos fiscales: no puede emitir facturas'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.issuer_tax_id IS DISTINCT FROM v_company_tax_id
       OR NEW.issuer_legal_name IS DISTINCT FROM v_profile.legal_name
       OR NEW.issuer_street_address IS DISTINCT FROM v_profile.street_address
       OR NEW.issuer_city IS DISTINCT FROM v_profile.city
       OR NEW.issuer_region IS DISTINCT FROM v_profile.region
       OR NEW.issuer_country IS DISTINCT FROM v_profile.country
       OR NEW.issuer_legal_form IS DISTINCT FROM v_profile.legal_form
       OR NEW.issuer_share_capital IS DISTINCT FROM v_profile.share_capital
       OR NEW.issuer_trade_register_number IS DISTINCT FROM v_profile.trade_register_number
       OR NEW.issuer_trade_register_place IS DISTINCT FROM v_profile.trade_register_place THEN
        RAISE EXCEPTION 'La copia fija del emisor de la factura % no coincide con los datos fiscales de la empresa',
            NEW.number USING ERRCODE = '23514';
    END IF;

    -- Configuración: diario de ventas, cuenta de clientes y cuentas de ingresos admitidas.
    SELECT sales_journal_id, receivable_account_id, extra_revenue_prefixes
      INTO v_sales_journal, v_receivable, v_prefixes
      FROM {SETTINGS} WHERE company_id = NEW.company_id FOR SHARE;
    IF v_sales_journal IS NULL OR v_receivable IS NULL THEN
        RAISE EXCEPTION 'Falta configurar el diario de ventas o la cuenta de clientes'
            USING ERRCODE = '23514';
    END IF;
    IF EXISTS (
        SELECT 1 FROM {LINE} l JOIN {ACCOUNT} a ON a.id = l.account_id AND a.company_id = l.company_id
         WHERE l.company_id = NEW.company_id AND l.invoice_id = NEW.id
           AND NOT invoicing_revenue_code_allowed(a.code, v_prefixes)
    ) THEN
        RAISE EXCEPTION 'La factura % tiene líneas con cuentas de ingresos no admitidas', NEW.number
            USING ERRCODE = '23514';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM core_membership m
          JOIN core_user u ON u.id = m.user_id
          JOIN {COMPANY} c ON c.id = m.company_id
         WHERE m.user_id = NEW.issued_by_id AND m.company_id = NEW.company_id
           AND m.is_active AND u.is_active AND c.is_active
           AND m.role IN ('admin', 'accountant')
    ) THEN
        RAISE EXCEPTION 'Quien emite debe ser administrador o contador activo de la empresa'
            USING ERRCODE = '23514';
    END IF;

    -- Asiento de la factura: de la empresa, en el diario de ventas configurado, no es una
    -- reversión, misma fecha, el número como justificante, cargo al cliente en la cuenta
    -- de clientes configurada por el total y abono por cuenta igual a la suma de las
    -- líneas de esa cuenta.
    SELECT date, document_reference, reversal_of_id, journal_id
      INTO v_entry_date, v_entry_reference, v_entry_reversal, v_entry_journal
      FROM {ENTRY} WHERE id = NEW.journal_entry_id AND company_id = NEW.company_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El asiento % no existe en esta empresa', NEW.journal_entry_id
            USING ERRCODE = '23503';
    END IF;
    IF v_entry_reversal IS NOT NULL OR v_entry_date IS DISTINCT FROM NEW.issue_date
       OR v_entry_reference IS DISTINCT FROM NEW.number
       OR v_entry_journal IS DISTINCT FROM v_sales_journal THEN
        RAISE EXCEPTION 'El asiento % no corresponde a la factura %', NEW.journal_entry_id,
            NEW.number USING ERRCODE = '23514';
    END IF;
    IF EXISTS (
        SELECT 1 FROM {ENTRY_LINE}
         WHERE company_id = NEW.company_id AND entry_id = NEW.journal_entry_id AND debit > 0
           AND (party_id IS DISTINCT FROM NEW.customer_id
                OR account_id IS DISTINCT FROM v_receivable)
    ) OR (
        SELECT coalesce(sum(debit), 0) FROM {ENTRY_LINE}
         WHERE company_id = NEW.company_id AND entry_id = NEW.journal_entry_id
    ) IS DISTINCT FROM NEW.total THEN
        RAISE EXCEPTION 'El cargo del asiento % no es el total de la factura al cliente en la cuenta de clientes configurada',
            NEW.journal_entry_id USING ERRCODE = '23514';
    END IF;
    IF EXISTS (
        (SELECT account_id, sum(amount) FROM {LINE}
          WHERE company_id = NEW.company_id AND invoice_id = NEW.id
          GROUP BY account_id HAVING sum(amount) > 0
         EXCEPT
         SELECT account_id, sum(credit) FROM {ENTRY_LINE}
          WHERE company_id = NEW.company_id AND entry_id = NEW.journal_entry_id AND credit > 0
          GROUP BY account_id)
        UNION ALL
        (SELECT account_id, sum(credit) FROM {ENTRY_LINE}
          WHERE company_id = NEW.company_id AND entry_id = NEW.journal_entry_id AND credit > 0
          GROUP BY account_id
         EXCEPT
         SELECT account_id, sum(amount) FROM {LINE}
          WHERE company_id = NEW.company_id AND invoice_id = NEW.id
          GROUP BY account_id HAVING sum(amount) > 0)
    ) THEN
        RAISE EXCEPTION 'Los abonos del asiento % no coinciden con las líneas de la factura',
            NEW.journal_entry_id USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invoicing_invoice_guard BEFORE INSERT OR UPDATE OR DELETE ON {INVOICE}
    FOR EACH ROW EXECUTE FUNCTION invoicing_invoice_guard();
CREATE TRIGGER invoicing_invoice_no_truncate BEFORE TRUNCATE ON {INVOICE}
    FOR EACH STATEMENT EXECUTE FUNCTION invoicing_invoice_guard();
"""

INVOICE_GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS invoicing_invoice_no_truncate ON {INVOICE};
DROP TRIGGER IF EXISTS invoicing_invoice_guard ON {INVOICE};
DROP FUNCTION IF EXISTS invoicing_invoice_guard();
"""

# ------------------------------------------------------------------------- líneas

LINE_GUARD = f"""
CREATE FUNCTION invoicing_line_guard() RETURNS trigger LANGUAGE plpgsql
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
        RAISE EXCEPTION 'Las líneas de factura no se vacían' USING ERRCODE = '23514';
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
    -- FOR SHARE: la emisión (UPDATE de la factura) espera a los cambios de líneas en curso
    -- y estos, a la emisión; después se ve el estado confirmado.
    SELECT status, currency INTO v_status, v_currency FROM {INVOICE}
     WHERE id = v_invoice AND company_id = v_company FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'La factura % no existe en esta empresa', v_invoice
            USING ERRCODE = '23503';
    END IF;
    IF v_status IS DISTINCT FROM 'draft' THEN
        RAISE EXCEPTION 'Las líneas de una factura emitida no cambian' USING ERRCODE = '23514';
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
    IF left(v_code, 1) IS DISTINCT FROM '7' THEN
        RAISE EXCEPTION 'La cuenta % no es de ingresos (clase 7)', v_code USING ERRCODE = '23514';
    END IF;
    SELECT extra_revenue_prefixes INTO v_prefixes FROM {SETTINGS}
     WHERE company_id = NEW.company_id;
    IF NOT invoicing_revenue_code_allowed(v_code, v_prefixes) THEN
        RAISE EXCEPTION 'La cuenta % no está admitida en las facturas (70 salvo 709 u otros prefijos configurados)',
            v_code USING ERRCODE = '23514';
    END IF;
    IF NOT v_active OR NOT v_allows OR v_requires_party
       OR EXISTS (SELECT 1 FROM {ACCOUNT} WHERE parent_id = NEW.account_id
                     AND company_id = NEW.company_id) THEN
        RAISE EXCEPTION 'La cuenta % debe estar activa, admitir movimientos, no tener subcuentas y no exigir tercero',
            v_code USING ERRCODE = '23514';
    END IF;

    -- Decimales ISO 4217 de la moneda de la factura. Multiplicar por 0.01 (exacto en
    -- NUMERIC) en vez de dividir por 100: la división podría redondear antes de tiempo.
    v_decimals := CASE v_currency WHEN 'XAF' THEN 0 ELSE 2 END;
    IF NEW.amount IS DISTINCT FROM
       round(NEW.quantity * NEW.unit_price * (100 - NEW.discount_percent) * 0.01, v_decimals) THEN
        RAISE EXCEPTION 'El importe de la línea % no es cantidad × precio − descuento, redondeado',
            NEW.line_no USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invoicing_line_guard BEFORE INSERT OR UPDATE OR DELETE ON {LINE}
    FOR EACH ROW EXECUTE FUNCTION invoicing_line_guard();
CREATE TRIGGER invoicing_line_no_truncate BEFORE TRUNCATE ON {LINE}
    FOR EACH STATEMENT EXECUTE FUNCTION invoicing_line_guard();
"""

LINE_GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS invoicing_line_no_truncate ON {LINE};
DROP TRIGGER IF EXISTS invoicing_line_guard ON {LINE};
DROP FUNCTION IF EXISTS invoicing_line_guard();
"""

# ------------------------------------------------------------------- numeración

SEQUENCE_GUARDS = f"""
CREATE FUNCTION invoicing_sequence_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    IF TG_OP IN ('DELETE', 'TRUNCATE') THEN
        RAISE EXCEPTION 'Las series de facturas no se borran' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'INSERT' AND NEW.last_value IS DISTINCT FROM 1 THEN
        RAISE EXCEPTION 'Una serie de facturas nueva empieza en 1' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' AND (NEW.id IS DISTINCT FROM OLD.id
                             OR NEW.company_id IS DISTINCT FROM OLD.company_id
                             OR NEW.fiscal_year_id IS DISTINCT FROM OLD.fiscal_year_id
                             OR NEW.last_value IS DISTINCT FROM OLD.last_value + 1) THEN
        RAISE EXCEPTION 'Una serie de facturas solo puede avanzar de uno en uno'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invoicing_sequence_guard BEFORE INSERT OR UPDATE OR DELETE ON {SEQUENCE}
    FOR EACH ROW EXECUTE FUNCTION invoicing_sequence_guard();
CREATE TRIGGER invoicing_sequence_no_truncate BEFORE TRUNCATE ON {SEQUENCE}
    FOR EACH STATEMENT EXECUTE FUNCTION invoicing_sequence_guard();

-- Al confirmar: el último número dado por la serie tiene su factura emitida.
CREATE FUNCTION invoicing_sequence_used() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_exists boolean;
BEGIN
    PERFORM set_config('app.company_id', NEW.company_id::text, true);
    SELECT EXISTS (
        SELECT 1 FROM {INVOICE}
         WHERE company_id = NEW.company_id AND fiscal_year_id = NEW.fiscal_year_id
           AND sequence_number = NEW.last_value AND status = 'issued'
    ) INTO v_exists;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF NOT v_exists THEN
        RAISE EXCEPTION 'Serie de facturas del ejercicio %: el número % se asignó sin factura (hueco)',
            NEW.fiscal_year_id, NEW.last_value USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
CREATE CONSTRAINT TRIGGER invoicing_sequence_used AFTER INSERT OR UPDATE ON {SEQUENCE}
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION invoicing_sequence_used();
"""

SEQUENCE_GUARDS_REVERSE = f"""
DROP TRIGGER IF EXISTS invoicing_sequence_used ON {SEQUENCE};
DROP FUNCTION IF EXISTS invoicing_sequence_used();
DROP TRIGGER IF EXISTS invoicing_sequence_no_truncate ON {SEQUENCE};
DROP TRIGGER IF EXISTS invoicing_sequence_guard ON {SEQUENCE};
DROP FUNCTION IF EXISTS invoicing_sequence_guard();
"""

# ------------------------------------------------ moneda base y reversión de asientos

# Como accounting_company_currency_guard: sin SECURITY DEFINER (la RLS forzada también
# se aplica al dueño); fija app.company_id a la empresa modificada y lo restaura.
COMPANY_CURRENCY_GUARD = f"""
CREATE FUNCTION invoicing_company_currency_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_prev text;
    v_has_invoices boolean;
    v_bad_capital boolean;
BEGIN
    IF NEW.base_currency IS NOT DISTINCT FROM OLD.base_currency THEN
        RETURN NEW;
    END IF;
    v_prev := current_setting('app.company_id', true);
    PERFORM set_config('app.company_id', OLD.id::text, true);
    SELECT EXISTS (SELECT 1 FROM {INVOICE} WHERE company_id = OLD.id) INTO v_has_invoices;
    -- Decimales ISO 4217 (XAF 0; EUR y USD 2), como CURRENCY_DECIMALS.
    SELECT EXISTS (
        SELECT 1 FROM {PROFILE} WHERE company_id = OLD.id AND share_capital IS NOT NULL
           AND share_capital <> round(share_capital,
                                      CASE NEW.base_currency WHEN 'XAF' THEN 0 ELSE 2 END)
    ) INTO v_bad_capital;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_has_invoices THEN
        RAISE EXCEPTION 'La empresa % ya tiene facturas: no se puede cambiar su moneda base',
            OLD.id USING ERRCODE = '23514';
    END IF;
    IF v_bad_capital THEN
        RAISE EXCEPTION 'El capital social de la empresa % tiene decimales que la moneda % no admite',
            OLD.id, NEW.base_currency USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invoicing_company_currency_guard BEFORE UPDATE ON {COMPANY}
    FOR EACH ROW EXECUTE FUNCTION invoicing_company_currency_guard();

CREATE FUNCTION invoicing_entry_reversal_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    IF NEW.reversal_of_id IS NOT NULL AND EXISTS (
        SELECT 1 FROM {INVOICE}
         WHERE company_id = NEW.company_id AND journal_entry_id = NEW.reversal_of_id
    ) THEN
        RAISE EXCEPTION 'El asiento % es de una factura: no se revierte (se corrige con un abono)',
            NEW.reversal_of_id USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invoicing_entry_reversal_guard BEFORE INSERT ON {ENTRY}
    FOR EACH ROW EXECUTE FUNCTION invoicing_entry_reversal_guard();
"""

COMPANY_CURRENCY_GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS invoicing_entry_reversal_guard ON {ENTRY};
DROP FUNCTION IF EXISTS invoicing_entry_reversal_guard();
DROP TRIGGER IF EXISTS invoicing_company_currency_guard ON {COMPANY};
DROP FUNCTION IF EXISTS invoicing_company_currency_guard();
"""

# Al revertir (antes que todo lo demás): solo si ninguna empresa tiene datos de facturación.
REVERT_GUARD = f"""
LOCK TABLE {INVOICE}, {LINE}, {SEQUENCE}, {PROFILE}, {SETTINGS} IN SHARE ROW EXCLUSIVE MODE;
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
           OR EXISTS (SELECT 1 FROM {PROFILE} WHERE company_id = v_company.id)
           OR EXISTS (SELECT 1 FROM {SETTINGS} WHERE company_id = v_company.id) THEN
            v_found := true;
        END IF;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_found THEN
        RAISE EXCEPTION 'No se puede revertir la facturación sin perder información: hay empresas con datos de facturación';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [("invoicing", "0001_initial")]

    operations = [
        *(enable_company_rls(t) for t in (PROFILE, SETTINGS, INVOICE, LINE, SEQUENCE)),
        same_company_fk(SETTINGS, "sales_journal_id", JOURNAL),
        same_company_fk(SETTINGS, "receivable_account_id", ACCOUNT),
        same_company_fk(SETTINGS, "default_revenue_account_id", ACCOUNT),
        same_company_fk(INVOICE, "customer_id", PARTY),
        same_company_fk(INVOICE, "fiscal_year_id", FISCAL_YEAR),
        same_company_fk(INVOICE, "journal_entry_id", ENTRY),
        same_company_fk(LINE, "invoice_id", INVOICE),
        same_company_fk(LINE, "account_id", ACCOUNT),
        same_company_fk(SEQUENCE, "fiscal_year_id", FISCAL_YEAR),
        revoke_from_app_role(PROFILE, "DELETE, TRUNCATE"),
        restrict_app_update_to_columns(PROFILE, PROFILE_COLUMNS),
        revoke_from_app_role(SETTINGS, "DELETE, TRUNCATE"),
        restrict_app_update_to_columns(SETTINGS, SETTINGS_COLUMNS),
        revoke_from_app_role(INVOICE, "TRUNCATE"),
        restrict_app_update_to_columns(INVOICE, INVOICE_COLUMNS),
        revoke_from_app_role(LINE, "UPDATE, TRUNCATE"),
        revoke_from_app_role(SEQUENCE, "DELETE, TRUNCATE"),
        restrict_app_update_to_columns(SEQUENCE, ("last_value",)),
        migrations.RunSQL(CONFIG_GUARD, reverse_sql=CONFIG_GUARD_REVERSE),
        migrations.RunSQL(REVENUE_RULE, reverse_sql=REVENUE_RULE_REVERSE),
        migrations.RunSQL(INVOICE_GUARD, reverse_sql=INVOICE_GUARD_REVERSE),
        migrations.RunSQL(LINE_GUARD, reverse_sql=LINE_GUARD_REVERSE),
        migrations.RunSQL(SEQUENCE_GUARDS, reverse_sql=SEQUENCE_GUARDS_REVERSE),
        migrations.RunSQL(COMPANY_CURRENCY_GUARD, reverse_sql=COMPANY_CURRENCY_GUARD_REVERSE),
        migrations.RunSQL(migrations.RunSQL.noop, reverse_sql=REVERT_GUARD),
    ]
