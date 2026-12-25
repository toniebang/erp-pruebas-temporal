"""Correcciones de la 6b tras las revisiones (decisiones del usuario y revisión de
seguridad y del probador), en la base:

1. ``supplier_total``: base sin IVA de la factura del proveedor hasta la función 7 (en la
   función 7 pasará a ser el total con IVA; se mantiene el nombre de la columna;
   obligatoria). CHECK
   ``>= 0`` y, en una registrada, igual al total (``purchase_invoice_supplier_total_matches``;
   el trigger lo comprueba antes con un mensaje claro). Las facturas que ya existan lo
   reciben igual a su total (no cambia nada en ellas).
2. ``invoicing_supplier_number_key(text)``: la normalización del número del proveedor
   calculada por la base (NFKC, minúsculas y mayúsculas con ICU ``und-x-icu``, otra vez
   NFKC, cifras decimales de cualquier escritura a ASCII y solo letras y cifras), la
   misma que ``apps.invoicing.purchase_models.normalize_supplier_invoice_number``. El
   trigger exige que el normalizado guardado sea EXACTAMENTE su resultado, también si el
   número no es ASCII (antes solo se comprobaba la forma): por SQL directo ya no se puede
   guardar un normalizado falso que esquive el índice único de duplicados. Los
   normalizados existentes se recalculan con ella (es un dato derivado). Necesita
   Postgres con ICU (la colación ``und-x-icu``; las imágenes oficiales y el instalador de
   Windows la traen).
   AVISO: aunque se declara IMMUTABLE (lo exige su uso en el trigger y en CHECK futuros),
   su resultado depende de la versión de ICU (mayúsculas y minúsculas) y de Unicode
   (NFKC). PROHIBIDO crear índices de expresión, columnas generadas o CHECK sobre ella:
   tras actualizar Postgres o ICU quedarían corruptos en silencio. El normalizado se
   guarda como columna normal y, tras una actualización de ICU, se recalcula (ver
   ``backend/README.md``, «Actualización de PostgreSQL o ICU»).
3. Regla de gastos: además de 603, 609, 68 y 69, se excluyen SIEMPRE las cuentas 60x9
   (rebajas obtenidas por cuenta de compras: 6019, 6029... y sus subcuentas), también
   como prefijo adicional (POR VERIFICAR con el plan SYSCOHADA).
4. Cuenta de proveedores: de la 40 salvo 402, 408 y 409 y sus subcuentas
   (``invoicing_payable_code_allowed``), activa, que admite movimientos, sin subcuentas y
   que exige tercero; diario de compras activo. Se comprueba al guardar la configuración
   cuando cambia la cuenta o el diario (como el servicio) y, al registrar cada factura,
   el trigger vuelve a comprobar la regla del código y que exija tercero.
5. ``invoicing_purchase_invoice_guard``: quien crea una factura de compra (INSERT) es
   administrador o contador activo de la empresa; se quita la regla de que la fecha de
   registro no sea anterior a la de la última registrada de la serie (decisión del
   usuario: cualquier periodo abierto; el número FC sigue el orden de registro).

Reversible sin pérdida de datos: al revertir se restauran las funciones de la 0004 y se
borra ``supplier_total``; la reversión se niega si algún borrador tiene una base según el
proveedor distinta de su total (se perdería). Los normalizados recalculados se quedan
como están (para números ASCII son los mismos).
"""

import importlib
import unicodedata

from django.conf import settings
from django.db import migrations, models

from apps.core.rls import FUNCTION_SEARCH_PATH, _app_role

PREVIOUS = importlib.import_module("apps.invoicing.migrations.0004_purchase_guarantees")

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

# Cifras decimales no ASCII (categoría Nd de Unicode 14, la de Python 3.11): el cero de
# cada bloque; las diez cifras de un bloque son consecutivas. Lista FIJA (una migración
# no depende de la versión de Python que la ejecute).
NON_ASCII_DIGIT_ZEROS = (
    0x0660, 0x06F0, 0x07C0, 0x0966, 0x09E6, 0x0A66, 0x0AE6, 0x0B66, 0x0BE6, 0x0C66,
    0x0CE6, 0x0D66, 0x0DE6, 0x0E50, 0x0ED0, 0x0F20, 0x1040, 0x1090, 0x17E0, 0x1810,
    0x1946, 0x19D0, 0x1A80, 0x1A90, 0x1B50, 0x1BB0, 0x1C40, 0x1C50, 0xA620, 0xA8D0,
    0xA900, 0xA9D0, 0xA9F0, 0xAA50, 0xABF0, 0xFF10, 0x104A0, 0x10D30, 0x11066, 0x110F0,
    0x11136, 0x111D0, 0x112F0, 0x11450, 0x114D0, 0x11650, 0x116C0, 0x11730, 0x118E0,
    0x11950, 0x11C50, 0x11D50, 0x11DA0, 0x16A60, 0x16AC0, 0x16B50, 0x1D7CE, 0x1D7D8,
    0x1D7E2, 0x1D7EC, 0x1D7F6, 0x1E140, 0x1E2F0, 0x1E950, 0x1FBF0,
)  # fmt: skip


def _escaped(cp: int) -> str:
    return f"\\u{cp:04X}" if cp <= 0xFFFF else f"\\U{cp:08X}"


DIGITS_FROM = "".join(_escaped(zero + i) for zero in NON_ASCII_DIGIT_ZEROS for i in range(10))
DIGITS_TO = "0123456789" * len(NON_ASCII_DIGIT_ZEROS)
assert all(
    unicodedata.decimal(chr(zero + i), None) == i
    for zero in NON_ASCII_DIGIT_ZEROS
    for i in range(10)
)

# ------------------------------------------------------- número del proveedor normalizado

# NO crear índices de expresión, columnas generadas ni CHECK sobre esta función: depende
# de la versión de ICU y de Unicode aunque se declare IMMUTABLE (ver la cabecera).
KEY_FUNCTION = f"""
CREATE FUNCTION invoicing_supplier_number_key(p_number text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
    SELECT regexp_replace(
        translate(
            normalize(
                upper(lower(normalize(p_number, NFKC) COLLATE "und-x-icu") COLLATE "und-x-icu"),
                NFKC
            ),
            E'{DIGITS_FROM}',
            '{DIGITS_TO}'
        ) COLLATE "und-x-icu",
        '[^[:alnum:]]', '', 'g'
    );
$$;
"""

KEY_FUNCTION_REVERSE = "DROP FUNCTION IF EXISTS invoicing_supplier_number_key(text);"

# Datos existentes: base según el proveedor = total; normalizado recalculado. El guard
# se desactiva solo durante esta actualización (las registradas no admiten UPDATE).
BACKFILL = f"""
ALTER TABLE {INVOICE} DISABLE TRIGGER invoicing_purchase_invoice_guard;
DO $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_company record;
BEGIN
    FOR v_company IN SELECT id FROM {COMPANY} ORDER BY id LOOP
        PERFORM set_config('app.company_id', v_company.id::text, true);
        UPDATE {INVOICE}
           SET supplier_total = total,
               supplier_invoice_number_normalized =
                   invoicing_supplier_number_key(supplier_invoice_number)
         WHERE company_id = v_company.id;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
END;
$$;
ALTER TABLE {INVOICE} ENABLE TRIGGER invoicing_purchase_invoice_guard;
"""

# ------------------------------------------------------------------------ cuentas

RULES = f"""
CREATE OR REPLACE FUNCTION invoicing_expense_code_allowed(p_code text, p_prefixes text[])
RETURNS boolean LANGUAGE sql IMMUTABLE
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
    SELECT p_code IS NOT NULL AND p_code !~ '^(603|609|68|69|60[0-9]9)' AND (
        p_code ~ '^(60|61|62|63)'
        OR EXISTS (SELECT 1 FROM unnest(coalesce(p_prefixes, '{{}}'::text[])) AS x(prefix)
                    WHERE x.prefix IS NOT NULL AND starts_with(p_code, x.prefix))
    );
$$;

CREATE FUNCTION invoicing_payable_code_allowed(p_code text)
RETURNS boolean LANGUAGE sql IMMUTABLE
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
    SELECT p_code IS NOT NULL AND starts_with(p_code, '40') AND p_code !~ '^(402|408|409)';
$$;

CREATE OR REPLACE FUNCTION invoicing_purchasing_settings_rules() RETURNS trigger
LANGUAGE plpgsql SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_code text;
    v_active boolean;
    v_allows boolean;
    v_requires_party boolean;
    v_changed boolean;
BEGIN
    IF NEW.extra_expense_prefixes IS NULL
       OR coalesce(array_ndims(NEW.extra_expense_prefixes), 1) <> 1
       OR cardinality(NEW.extra_expense_prefixes) > 20
       OR EXISTS (SELECT 1 FROM unnest(NEW.extra_expense_prefixes) AS x(prefix)
                   WHERE x.prefix IS NULL OR x.prefix !~ '^6[0-9]{{1,9}}$'
                      OR x.prefix ~ '^(603|609|68|69|60[0-9]9)')
       OR (SELECT count(DISTINCT x.prefix) FROM unnest(NEW.extra_expense_prefixes) AS x(prefix))
          <> cardinality(NEW.extra_expense_prefixes) THEN
        RAISE EXCEPTION 'Los prefijos de gasto adicionales deben ser de la clase 6, de 2 a 10 cifras, sin empezar por 603, 609, 60x9, 68 ni 69, sin repetir y como mucho 20'
            USING ERRCODE = '23514';
    END IF;

    -- Cuenta de proveedores: se comprueba al darla de alta o cambiarla (como el servicio).
    v_changed := TG_OP = 'INSERT';
    IF NOT v_changed THEN
        v_changed := NEW.payable_account_id IS DISTINCT FROM OLD.payable_account_id;
    END IF;
    IF v_changed AND NEW.payable_account_id IS NOT NULL THEN
        SELECT code, is_active, allows_posting, requires_party
          INTO v_code, v_active, v_allows, v_requires_party
          FROM {ACCOUNT} WHERE id = NEW.payable_account_id AND company_id = NEW.company_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'La cuenta % no existe en esta empresa', NEW.payable_account_id
                USING ERRCODE = '23503';
        END IF;
        IF NOT invoicing_payable_code_allowed(v_code) THEN
            RAISE EXCEPTION 'La cuenta de proveedores % debe empezar por 40 (salvo 402, 408 y 409)', v_code
                USING ERRCODE = '23514';
        END IF;
        IF NOT v_active OR NOT v_allows OR NOT v_requires_party
           OR EXISTS (SELECT 1 FROM {ACCOUNT} WHERE parent_id = NEW.payable_account_id
                         AND company_id = NEW.company_id) THEN
            RAISE EXCEPTION 'La cuenta de proveedores % debe estar activa, admitir movimientos, no tener subcuentas y exigir tercero',
                v_code USING ERRCODE = '23514';
        END IF;
    END IF;

    -- Diario de compras: activo al darlo de alta o cambiarlo.
    v_changed := TG_OP = 'INSERT';
    IF NOT v_changed THEN
        v_changed := NEW.purchase_journal_id IS DISTINCT FROM OLD.purchase_journal_id;
    END IF;
    IF v_changed AND NEW.purchase_journal_id IS NOT NULL THEN
        SELECT is_active INTO v_active FROM {JOURNAL}
         WHERE id = NEW.purchase_journal_id AND company_id = NEW.company_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'El diario % no existe en esta empresa', NEW.purchase_journal_id
                USING ERRCODE = '23503';
        END IF;
        IF NOT v_active THEN
            RAISE EXCEPTION 'El diario de compras % está desactivado', NEW.purchase_journal_id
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
            RAISE EXCEPTION 'La cuenta de gasto por defecto % no está admitida (60-63 salvo 603/609/60x9, u otros prefijos configurados; nunca 68 ni 69)',
                v_code USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION invoicing_purchase_invoice_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_today date := (now() AT TIME ZONE '{TIME_ZONE}')::date;
    v_base text;
    v_fy_start date;
    v_fy_end date;
    v_last bigint;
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
    v_payable_code text;
    v_payable_requires_party boolean;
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
    ELSE
        IF NEW.status IS DISTINCT FROM 'draft' THEN
            RAISE EXCEPTION 'Una factura de compra se crea en borrador' USING ERRCODE = '23514';
        END IF;
        -- Quien crea el borrador es administrador o contador activo de la empresa.
        IF NOT EXISTS (
            SELECT 1 FROM core_membership m
              JOIN core_user u ON u.id = m.user_id
              JOIN {COMPANY} c ON c.id = m.company_id
             WHERE m.user_id = NEW.created_by_id AND m.company_id = NEW.company_id
               AND m.is_active AND u.is_active AND c.is_active
               AND m.role IN ('admin', 'accountant')
        ) THEN
            RAISE EXCEPTION 'Quien crea una factura de compra debe ser administrador o contador activo de la empresa'
                USING ERRCODE = '23514';
        END IF;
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
    -- Número normalizado: exactamente el que calcula la base (también si no es ASCII).
    IF NEW.supplier_invoice_number_normalized IS DISTINCT FROM
       invoicing_supplier_number_key(NEW.supplier_invoice_number) THEN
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

    -- El número sigue el orden de registro, no el de las fechas (decisión del usuario):
    -- la fecha de registro puede ser anterior a la de otras ya registradas.

    SELECT count(*), coalesce(sum(amount), 0) INTO v_count, v_sum FROM {LINE}
     WHERE company_id = NEW.company_id AND invoice_id = NEW.id;
    IF v_count = 0 OR NEW.total IS DISTINCT FROM v_sum OR NEW.total <= 0 THEN
        RAISE EXCEPTION 'La factura de compra necesita líneas y un total positivo igual a su suma'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.supplier_total IS DISTINCT FROM NEW.total THEN
        RAISE EXCEPTION 'La base sin IVA de la factura del proveedor (%) no coincide con la suma de las líneas (%)',
            NEW.supplier_total, NEW.total USING ERRCODE = '23514';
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
    -- La cuenta de proveedores se revalida al registrar (pudo cambiar desde que se
    -- configuró): regla del código (40 salvo 402/408/409) y que exija tercero.
    SELECT code, requires_party INTO v_payable_code, v_payable_requires_party
      FROM {ACCOUNT} WHERE id = v_payable AND company_id = NEW.company_id;
    IF NOT FOUND OR NOT invoicing_payable_code_allowed(v_payable_code)
       OR NOT v_payable_requires_party THEN
        RAISE EXCEPTION 'La cuenta de proveedores % debe empezar por 40 (salvo 402, 408 y 409) y exigir tercero',
            v_payable_code USING ERRCODE = '23514';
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
"""


def _function_only(sql: str) -> str:
    """De un bloque de la 0004, solo la definición de la función (sin los CREATE
    TRIGGER), como CREATE OR REPLACE."""
    body = sql.split("\nCREATE TRIGGER", 1)[0]
    return body.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION")


RULES_REVERSE = "\n".join(
    [
        _function_only(PREVIOUS.INVOICE_GUARD),
        _function_only(PREVIOUS.EXPENSE_RULE),
        "DROP FUNCTION IF EXISTS invoicing_payable_code_allowed(text);",
    ]
)


def grant_column(apps, schema_editor):
    role = _app_role(schema_editor)
    schema_editor.execute(f'GRANT UPDATE ("supplier_total") ON "{INVOICE}" TO {role}')


def revoke_column(apps, schema_editor):
    role = _app_role(schema_editor)
    schema_editor.execute(f'REVOKE UPDATE ("supplier_total") ON "{INVOICE}" FROM {role}')


REVERT_GUARD = f"""
LOCK TABLE {INVOICE} IN SHARE ROW EXCLUSIVE MODE;
DO $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_company record;
    v_found boolean := false;
BEGIN
    FOR v_company IN SELECT id FROM {COMPANY} ORDER BY id LOOP
        PERFORM set_config('app.company_id', v_company.id::text, true);
        IF EXISTS (SELECT 1 FROM {INVOICE}
                    WHERE company_id = v_company.id AND supplier_total <> total) THEN
            v_found := true;
        END IF;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_found THEN
        RAISE EXCEPTION 'No se puede revertir sin perder información: hay facturas de compra con una base según el proveedor distinta de su total';
    END IF;
END;
$$;
"""


HELP_TEXT = (
    "Hasta la función 7: la base (total sin IVA) que figura en la factura del proveedor; "
    "debe coincidir con la suma de las líneas para registrar."
)


class Migration(migrations.Migration):
    dependencies = [
        ("invoicing", "0004_purchase_guarantees"),
        ("accounting", "0020_purchase_invoice_reference"),
        ("parties", "0003_party_supplier_payment_term"),
    ]

    operations = [
        migrations.RunSQL(KEY_FUNCTION, reverse_sql=KEY_FUNCTION_REVERSE),
        migrations.AddField(
            model_name="purchaseinvoice",
            name="supplier_total",
            field=models.DecimalField(
                decimal_places=2,
                max_digits=20,
                null=True,
                help_text=HELP_TEXT,
                verbose_name="base sin IVA de la factura del proveedor",
            ),
        ),
        migrations.RunSQL(BACKFILL, reverse_sql=migrations.RunSQL.noop),
        migrations.AlterField(
            model_name="purchaseinvoice",
            name="supplier_total",
            field=models.DecimalField(
                decimal_places=2,
                max_digits=20,
                help_text=HELP_TEXT,
                verbose_name="base sin IVA de la factura del proveedor",
            ),
        ),
        migrations.AddConstraint(
            model_name="purchaseinvoice",
            constraint=models.CheckConstraint(
                condition=models.Q(("supplier_total__gte", 0)),
                name="purchase_invoice_supplier_total_non_negative",
            ),
        ),
        migrations.AddConstraint(
            model_name="purchaseinvoice",
            constraint=models.CheckConstraint(
                condition=models.Q(("status", "draft"))
                | models.Q(("supplier_total", models.F("total"))),
                name="purchase_invoice_supplier_total_matches",
            ),
        ),
        migrations.RunPython(grant_column, revoke_column),
        migrations.RunSQL(RULES, reverse_sql=RULES_REVERSE),
        # La última: al revertir se ejecuta la primera, con la columna aún presente.
        migrations.RunSQL(migrations.RunSQL.noop, reverse_sql=REVERT_GUARD),
    ]
