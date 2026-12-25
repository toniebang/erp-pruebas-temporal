"""Contabilidad auxiliar de terceros (función 5, decisiones del usuario).

- ``Account.requires_party`` (``false`` por defecto, también en la base): la cuenta exige
  tercero en todas sus líneas (``true``) o no lo admite en ninguna (``false``).
- ``JournalEntryLine.party``: tercero de la línea, opcional, con FK compuesta
  (company_id, party_id) -> parties_party(company_id, id): nunca de otra empresa. La
  tabla de líneas sigue siendo de solo inserción (la columna nueva no cambia los
  permisos: INSERT y SELECT son de tabla; UPDATE, DELETE y TRUNCATE siguen revocados y
  los triggers de inmutabilidad cubren todas las columnas).
- Índice parcial ``line_company_party_entry`` (company, party, entry) para el mayor y el
  balance auxiliares. Sin CONCURRENTLY: la base de desarrollo no tiene datos y no hay
  producción (ver ARCHITECTURE.md, "Informes").
- ``accounting_line_guard`` (V6): tercero obligatorio si la cuenta lo exige y prohibido
  si no; el tercero existe en la empresa y está activo, salvo en una reversión cuyo
  asiento original ya lo usaba (como la exención de cuenta desactivada). Bloquea el
  tercero FOR SHARE después de la cuenta: desactivarlo (FOR NO KEY UPDATE) espera a los
  asientos en curso y estos esperan a una desactivación en curso.
- ``accounting_account_guard`` (V5): ``requires_party`` solo pasa a ``true`` si la cuenta
  no tiene líneas sin tercero, y a ``false`` si no tiene líneas con tercero. El UPDATE
  bloquea la cuenta (espera a los asientos en curso, que la bloquean FOR SHARE) y el
  trigger ve después sus líneas confirmadas.
- ``accounting_check_entry`` (V4, diferida): el espejo de una reversión incluye el
  tercero de cada línea.

Reversible solo sin pérdida de información: al revertir, la primera operación bloquea
cuentas y líneas y se niega si alguna línea tiene tercero o alguna cuenta lo exige.
"""

import importlib

import django.db.models.deletion
from django.db import migrations, models

from apps.core.rls import FUNCTION_SEARCH_PATH, same_company_fk

ACCOUNT = "accounting_account"
ENTRY = "accounting_journalentry"
LINE = "accounting_journalentryline"
PARTY = "parties_party"
COMPANY = "core_company"

_m0008 = importlib.import_module("apps.accounting.migrations.0008_reversal_mirror_and_company_lock")
_m0013 = importlib.import_module("apps.accounting.migrations.0013_account_allows_posting")
_m0014 = importlib.import_module("apps.accounting.migrations.0014_account_hierarchy_activation")

LINE_GUARD_V6 = f"""
CREATE OR REPLACE FUNCTION accounting_line_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_active boolean;
    v_allows_posting boolean;
    v_requires_party boolean;
    v_party_active boolean;
    v_line_count int;
    v_reversal_of bigint;
BEGIN
    -- El asiento se inserta antes que sus líneas y es de la misma empresa (RLS).
    SELECT line_count, reversal_of_id INTO v_line_count, v_reversal_of
      FROM {ENTRY} WHERE id = NEW.entry_id AND company_id = NEW.company_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El asiento % no existe en esta empresa', NEW.entry_id
            USING ERRCODE = '23503';
    END IF;
    IF NEW.line_no < 1 OR NEW.line_no > v_line_count THEN
        RAISE EXCEPTION 'El asiento % está cerrado: solo admite las líneas 1 a % (línea %)',
            NEW.entry_id, v_line_count, NEW.line_no USING ERRCODE = '23514';
    END IF;

    -- FOR SHARE: espera a quien esté creando una subcuenta, desactivando la cuenta o
    -- cambiando si admite movimientos o si exige tercero.
    SELECT is_active, allows_posting, requires_party
      INTO v_active, v_allows_posting, v_requires_party
      FROM {ACCOUNT} WHERE id = NEW.account_id FOR SHARE;
    IF v_active IS NULL OR v_allows_posting IS NULL OR v_requires_party IS NULL THEN
        RAISE EXCEPTION 'La cuenta % no existe en esta empresa', NEW.account_id
            USING ERRCODE = '23514';
    END IF;
    -- Sin excepción para reversiones: una cuenta con movimientos no puede dejar de
    -- admitirlos (accounting_account_guard).
    IF NOT v_allows_posting THEN
        RAISE EXCEPTION 'La cuenta % solo agrupa: no admite movimientos', NEW.account_id
            USING ERRCODE = '23514';
    END IF;
    -- Una reversión anula un asiento ya registrado: puede usar una cuenta desactivada
    -- después, siempre que esa cuenta esté en el asiento que revierte.
    IF NOT v_active AND NOT (
        v_reversal_of IS NOT NULL AND EXISTS (
            SELECT 1 FROM {LINE}
             WHERE company_id = NEW.company_id
               AND entry_id = v_reversal_of
               AND account_id = NEW.account_id
        )
    ) THEN
        RAISE EXCEPTION 'La cuenta % está desactivada', NEW.account_id USING ERRCODE = '23514';
    END IF;
    IF EXISTS (SELECT 1 FROM {ACCOUNT} WHERE parent_id = NEW.account_id) THEN
        RAISE EXCEPTION 'La cuenta % tiene subcuentas: no admite movimientos', NEW.account_id
            USING ERRCODE = '23514';
    END IF;

    -- Tercero (función 5): obligatorio si la cuenta lo exige, prohibido si no. Sin
    -- excepción para reversiones: el indicador solo cambia si las líneas existentes ya
    -- cumplen el valor nuevo (accounting_account_guard).
    IF v_requires_party AND NEW.party_id IS NULL THEN
        RAISE EXCEPTION 'La cuenta % exige un tercero en cada línea', NEW.account_id
            USING ERRCODE = '23514';
    END IF;
    IF NOT v_requires_party AND NEW.party_id IS NOT NULL THEN
        RAISE EXCEPTION 'La cuenta % no admite tercero', NEW.account_id
            USING ERRCODE = '23514';
    END IF;
    IF NEW.party_id IS NOT NULL THEN
        -- FOR SHARE, después de la cuenta (mismo orden que el servicio): desactivar el
        -- tercero (FOR NO KEY UPDATE) espera a este asiento, y este asiento espera a una
        -- desactivación en curso y ve después el estado confirmado.
        SELECT is_active INTO v_party_active
          FROM {PARTY} WHERE id = NEW.party_id AND company_id = NEW.company_id FOR SHARE;
        IF v_party_active IS NULL THEN
            RAISE EXCEPTION 'El tercero % no existe en esta empresa', NEW.party_id
                USING ERRCODE = '23514';
        END IF;
        -- Como las cuentas: una reversión puede usar un tercero desactivado después,
        -- siempre que esté en el asiento que revierte.
        IF NOT v_party_active AND NOT (
            v_reversal_of IS NOT NULL AND EXISTS (
                SELECT 1 FROM {LINE}
                 WHERE company_id = NEW.company_id
                   AND entry_id = v_reversal_of
                   AND party_id = NEW.party_id
            )
        ) THEN
            RAISE EXCEPTION 'El tercero % está desactivado', NEW.party_id
                USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
"""

ACCOUNT_GUARD_V5 = f"""
CREATE OR REPLACE FUNCTION accounting_account_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_parent_code text;
    v_parent_active boolean;
    v_prev text;
BEGIN
    IF TG_OP = 'UPDATE' AND (NEW.code <> OLD.code OR NEW.company_id <> OLD.company_id) THEN
        RAISE EXCEPTION 'El código y la empresa de una cuenta no se pueden cambiar'
            USING ERRCODE = '23514';
    END IF;
    -- Falla cerrado (función 5): las comprobaciones de líneas y cuentas se hacen con la
    -- empresa de la cuenta como empresa activa, no con la del llamante, como
    -- accounting_company_currency_guard. Con otra empresa (o ninguna) la RLS forzada de
    -- las líneas las ocultaría y los EXISTS darían falso: el cambio pasaría sin control.
    -- Se restaura al final; si algo falla, el error deshace también el set_config
    -- (local a la transacción o al savepoint).
    v_prev := current_setting('app.company_id', true);
    PERFORM set_config('app.company_id', NEW.company_id::text, true);
    IF TG_OP = 'UPDATE' AND OLD.allows_posting AND NOT NEW.allows_posting
       AND EXISTS (SELECT 1 FROM {LINE} WHERE account_id = NEW.id) THEN
        RAISE EXCEPTION 'La cuenta % tiene movimientos: debe seguir admitiéndolos', NEW.code
            USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' AND NOT OLD.allows_posting AND NEW.allows_posting
       AND EXISTS (SELECT 1 FROM {ACCOUNT} WHERE parent_id = NEW.id) THEN
        RAISE EXCEPTION 'La cuenta % tiene subcuentas: solo puede agrupar', NEW.code
            USING ERRCODE = '23514';
    END IF;
    -- Tercero (función 5): el indicador solo cambia si las líneas existentes ya cumplen
    -- el valor nuevo. El UPDATE ya espera a los asientos en curso (FOR SHARE) y estas
    -- consultas ven sus líneas confirmadas.
    IF TG_OP = 'UPDATE' AND NOT OLD.requires_party AND NEW.requires_party
       AND EXISTS (SELECT 1 FROM {LINE} WHERE account_id = NEW.id AND party_id IS NULL) THEN
        RAISE EXCEPTION 'La cuenta % tiene movimientos sin tercero: no puede exigirlo', NEW.code
            USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.requires_party AND NOT NEW.requires_party
       AND EXISTS (SELECT 1 FROM {LINE} WHERE account_id = NEW.id AND party_id IS NOT NULL) THEN
        RAISE EXCEPTION 'La cuenta % tiene movimientos con tercero: debe seguir exigiéndolo',
            NEW.code USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.is_active AND NOT NEW.is_active
       AND EXISTS (SELECT 1 FROM {ACCOUNT} WHERE parent_id = NEW.id AND is_active) THEN
        RAISE EXCEPTION 'La cuenta % tiene subcuentas activas: no se puede desactivar', NEW.code
            USING ERRCODE = '23514';
    END IF;
    IF NEW.parent_id IS NOT NULL
       AND (TG_OP = 'INSERT' OR NEW.parent_id IS DISTINCT FROM OLD.parent_id) THEN
        -- FOR UPDATE: espera a los asientos en curso sobre el padre (FOR SHARE) y a quien
        -- lo esté desactivando.
        SELECT code, is_active INTO v_parent_code, v_parent_active
          FROM {ACCOUNT} WHERE id = NEW.parent_id FOR UPDATE;
        IF v_parent_code IS NULL OR v_parent_code = NEW.code
           OR NOT starts_with(NEW.code, v_parent_code) THEN
            RAISE EXCEPTION 'El código % no empieza por el de su cuenta padre', NEW.code
                USING ERRCODE = '23514';
        END IF;
        IF EXISTS (SELECT 1 FROM {LINE} WHERE account_id = NEW.parent_id) THEN
            RAISE EXCEPTION 'La cuenta % ya tiene movimientos: no admite subcuentas', v_parent_code
                USING ERRCODE = '23514';
        END IF;
        IF NOT v_parent_active THEN
            RAISE EXCEPTION 'La cuenta % está desactivada: no admite subcuentas', v_parent_code
                USING ERRCODE = '23514';
        END IF;
    ELSIF TG_OP = 'UPDATE' AND NEW.parent_id IS NOT NULL
          AND NOT OLD.is_active AND NEW.is_active THEN
        -- FOR SHARE: espera a quien esté desactivando el padre.
        SELECT is_active INTO v_parent_active
          FROM {ACCOUNT} WHERE id = NEW.parent_id FOR SHARE;
        IF v_parent_active IS NOT TRUE THEN
            RAISE EXCEPTION 'La cuenta padre de % está desactivada: reactívala antes', NEW.code
                USING ERRCODE = '23514';
        END IF;
    END IF;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    RETURN NEW;
END;
$$;
"""


def _check_entry_v4() -> str:
    """V3 (0008) con ``party_id`` en las dos comparaciones del espejo (EXCEPT)."""
    sql = _m0008.CHECK_ENTRY_V3
    old = "currency, amount_currency, exchange_rate\n"
    assert sql.count(old) == 4, "La comprobación del espejo de la 0008 ha cambiado."
    return sql.replace(old, "currency, amount_currency, exchange_rate, party_id\n")


CHECK_ENTRY_V4 = _check_entry_v4()

# Al revertir (antes que todo lo demás): solo si nada usa terceros todavía.
REVERT_GUARD = f"""
LOCK TABLE {ACCOUNT}, {LINE} IN SHARE ROW EXCLUSIVE MODE;
DO $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_company record;
    v_found boolean := false;
BEGIN
    FOR v_company IN SELECT id FROM {COMPANY} ORDER BY id LOOP
        PERFORM set_config('app.company_id', v_company.id::text, true);
        IF EXISTS (SELECT 1 FROM {LINE}
                    WHERE company_id = v_company.id AND party_id IS NOT NULL)
           OR EXISTS (SELECT 1 FROM {ACCOUNT}
                       WHERE company_id = v_company.id AND requires_party) THEN
            v_found := true;
        END IF;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_found THEN
        RAISE EXCEPTION 'No se puede revertir la migración de terceros sin perder información: hay líneas con tercero o cuentas que lo exigen';
    END IF;
END;
$$;
"""


# Justificante con al menos un carácter visible (revisión de la función 5): además de
# los espacios, ni controles ni rellenos invisibles (U+3164, U+2800...). Copia literal de
# ``apps.core.text.NON_BLANK_DB_REGEX`` (las migraciones no cambian si cambia el código).
# Si algún asiento ya tuviera un justificante solo con esos caracteres, la migración
# falla sin tocar nada; al revertir vuelve el CHECK de la 0012.
DOCUMENT_REFERENCE_DB_REGEX_V2 = '[^\\t\\n\\v\\f\\r\\u001c-\\u001f \\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\u0001-\\u0008\\u000e-\\u001b\\u007f-\\u0084\\u0086-\\u009f\\u00ad\\u061c\\u200b-\\u200f\\u202a-\\u202e\\u2060-\\u2064\\u2066-\\u206f\\ufeff\\u034f\\u115f-\\u1160\\u17b4-\\u17b5\\u180b-\\u180f\\u2800\\u3164\\ufe00-\\ufe0f\\uffa0\\U00016fe4\\U0001d159\\U000e0100-\\U000e01ef]'

class Migration(migrations.Migration):

    dependencies = [
        ("accounting", "0017_fiscal_years_periods"),
        ("parties", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="account",
            name="requires_party",
            field=models.BooleanField(db_default=False, default=False, verbose_name="exige tercero"),
        ),
        migrations.AddField(
            model_name="journalentryline",
            name="party",
            field=models.ForeignKey(blank=True, db_index=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="parties.party", verbose_name="tercero"),
        ),
        same_company_fk(LINE, "party_id", PARTY),
        migrations.AddIndex(
            model_name="journalentryline",
            index=models.Index(condition=models.Q(("party__isnull", False)), fields=["company", "party", "entry"], name="line_company_party_entry"),
        ),
        migrations.RunSQL(LINE_GUARD_V6, reverse_sql=_m0013.LINE_GUARD_V5),
        migrations.RunSQL(ACCOUNT_GUARD_V5, reverse_sql=_m0014.ACCOUNT_GUARD_V4),
        migrations.RunSQL(CHECK_ENTRY_V4, reverse_sql=_m0008.CHECK_ENTRY_V3),
        migrations.RemoveConstraint(model_name="journalentry", name="entry_document_reference"),
        migrations.AddConstraint(
            model_name="journalentry",
            constraint=models.CheckConstraint(
                condition=models.Q(("document_reference__regex", DOCUMENT_REFERENCE_DB_REGEX_V2)),
                name="entry_document_reference",
            ),
        ),
        migrations.RunSQL(migrations.RunSQL.noop, reverse_sql=REVERT_GUARD),
    ]
