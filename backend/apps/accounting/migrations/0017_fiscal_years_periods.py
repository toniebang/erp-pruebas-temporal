"""Ejercicios y periodos contables (función 4a) y bloqueo de la contabilización fuera de
un periodo abierto.

Tablas nuevas (RLS por empresa, sin DELETE ni TRUNCATE para la aplicación):
- ``accounting_fiscalyear``: inmutable (sin UPDATE; triggers de solo inserción).
  ``accounting_fiscal_year_guard`` (BEFORE INSERT) bloquea la empresa FOR NO KEY UPDATE
  (serializa las altas de ejercicios de una empresa) y exige:
  - primer ejercicio de la empresa: termina el 31-dic del año en que empieza o, si empieza
    en el segundo semestre, el 31-dic del año siguiente (AUDCIF art. 7, POR VERIFICAR);
  - los siguientes: empiezan el día siguiente al fin del último y terminan el 31-dic de
    ese año (contiguos, sin huecos ni solapes, nunca antes del primero).
  ``accounting_fiscal_year_tiled`` (constraint trigger DIFERIDO): al confirmar, los
  periodos del ejercicio lo cubren exactamente.
- ``accounting_accountingperiod``: periodos mensuales. ``accounting_period_insert_guard``
  exige que se inserten en orden, que el primero empiece con el ejercicio, que cada uno
  termine a fin de mes (o con el ejercicio) y que nazcan abiertos. Como el ejercicio solo
  se ve en la transacción que lo crea y al confirmar debe estar completo, la estructura
  queda fija. La aplicación solo puede hacer UPDATE de ``status``, ``status_changed_at``
  y ``status_changed_by_id``; ``accounting_period_guard`` (BEFORE UPDATE) exige:
  estructura inmutable; ``closed`` es definitivo; solo open<->locked y open/locked ->
  closed; cerrar exige que el periodo haya terminado (fin anterior a hoy en
  Africa/Malabo) y que todos los periodos anteriores de la empresa estén cerrados;
  ``status_changed_at`` = now() y ``status_changed_by_id`` obligatorio.

Más garantías (revisiones de la 4a):
- Actor: crear un ejercicio y cambiar el estado de un periodo exige que ``created_by`` /
  ``status_changed_by`` sea un usuario activo con membresía activa de administrador en
  la empresa, y la empresa activa (``accounting_is_company_admin``). ``created_at`` lo
  fija la base (now()).
- Como mucho el ejercicio del año siguiente al actual (Africa/Malabo).
- El primer ejercicio empieza como tarde en la fecha del asiento más antiguo de la
  empresa, si lo hay.
- Historial ``accounting_period_status_change`` (solo inserción, RLS): lo escribe el
  trigger AFTER UPDATE ``accounting_period_status_history``; un INSERT directo se rechaza
  (``accounting_period_status_change_guard``, ver su comentario).

Asientos: ``accounting_entry_fiscal_period`` (BEFORE INSERT; por nombre va después de
``accounting_entry_company_lock`` y antes de ``accounting_entry_guard``) exige que la
fecha del asiento (también de las reversiones) caiga en un periodo ``open`` de su empresa
y bloquea ese periodo FOR SHARE: bloquearlo o cerrarlo (UPDATE, FOR NO KEY UPDATE) espera
a los asientos en curso, y los asientos esperan a un cambio de estado en curso. Orden:
empresa -> periodo -> diario -> cuentas, como el servicio. Sustituye a "sin límite hacia
atrás" (D-025).

IMPORTANTE: las empresas existentes no reciben ejercicios. Tras esta migración NINGUNA
empresa puede contabilizar hasta que un administrador cree su primer ejercicio
(``POST /api/accounting/fiscal-years/``). La base de desarrollo no tiene datos.

Reversible solo sin pérdida de datos: al revertir, la primera operación bloquea la tabla
de ejercicios (SHARE ROW EXCLUSIVE) y se niega si alguna empresa tiene ejercicios.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

from apps.core.rls import (
    FUNCTION_SEARCH_PATH,
    enable_company_rls,
    make_append_only,
    restrict_app_update_to_columns,
    revoke_from_app_role,
    same_company_fk,
)

COMPANY = "core_company"
FISCAL_YEAR = "accounting_fiscalyear"
PERIOD = "accounting_accountingperiod"
ENTRY = "accounting_journalentry"
# Debe coincidir con settings.TIME_ZONE y con la 0012 (accounting_entry_guard); lo
# comprueba tests/accounting/test_fiscal_database.py.
TIME_ZONE = "Africa/Malabo"
# Debe coincidir con services.MAX_YEARS_AHEAD (lo comprueba una prueba).
MAX_YEARS_AHEAD = 1
HISTORY = "accounting_period_status_change"

# Actor válido de un cambio en ejercicios y periodos: usuario activo con membresía ACTIVA
# de administrador en la empresa, y empresa activa (como require_company_role).
IS_COMPANY_ADMIN = f"""
CREATE FUNCTION accounting_is_company_admin(p_user bigint, p_company bigint)
RETURNS boolean LANGUAGE sql STABLE
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
    SELECT EXISTS (
        SELECT 1
          FROM core_membership m
          JOIN core_company c ON c.id = m.company_id
          JOIN core_user u ON u.id = m.user_id
         WHERE m.user_id = p_user AND m.company_id = p_company
           AND m.role = 'admin' AND m.is_active AND c.is_active AND u.is_active
    );
$$;
"""

IS_COMPANY_ADMIN_REVERSE = "DROP FUNCTION IF EXISTS accounting_is_company_admin(bigint, bigint);"

FISCAL_YEAR_GUARD = f"""
CREATE FUNCTION accounting_fiscal_year_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_last_end date;
    v_oldest date;
    v_year int := extract(year FROM NEW.start_date)::int;
    v_current_year int := extract(year FROM (now() AT TIME ZONE '{TIME_ZONE}'))::int;
BEGIN
    -- Serializa las altas de ejercicios de la empresa: dos altas simultáneas no pueden
    -- ver ambas "no hay ejercicios" ni el mismo último ejercicio. También espera a los
    -- asientos en curso (que bloquean la empresa FOR SHARE).
    PERFORM 1 FROM {COMPANY} WHERE id = NEW.company_id FOR NO KEY UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'La empresa % no existe o no es la activa', NEW.company_id
            USING ERRCODE = '23503';
    END IF;
    NEW.created_at := now();
    IF NOT accounting_is_company_admin(NEW.created_by_id, NEW.company_id) THEN
        RAISE EXCEPTION 'Solo un administrador activo de la empresa crea ejercicios'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.start_date IS NULL OR NEW.end_date IS NULL OR NEW.end_date < NEW.start_date THEN
        RAISE EXCEPTION 'Fechas del ejercicio no válidas' USING ERRCODE = '23514';
    END IF;
    -- Como mucho, el ejercicio del año siguiente al actual (services.MAX_YEARS_AHEAD).
    IF v_year > v_current_year + {MAX_YEARS_AHEAD} THEN
        RAISE EXCEPTION 'El ejercicio no puede empezar después del año %',
            v_current_year + {MAX_YEARS_AHEAD} USING ERRCODE = '23514';
    END IF;
    SELECT max(end_date) INTO v_last_end FROM {FISCAL_YEAR} WHERE company_id = NEW.company_id;
    IF v_last_end IS NULL THEN
        -- El primer ejercicio debe cubrir los asientos ya registrados (anteriores a esta
        -- migración): empieza como tarde en la fecha del más antiguo.
        SELECT min(date) INTO v_oldest FROM {ENTRY} WHERE company_id = NEW.company_id;
        IF v_oldest IS NOT NULL AND NEW.start_date > v_oldest THEN
            RAISE EXCEPTION 'El primer ejercicio debe empezar como tarde el % (asiento más antiguo)',
                v_oldest USING ERRCODE = '23514';
        END IF;
        -- Primer ejercicio (AUDCIF art. 7, POR VERIFICAR): termina el 31-dic de su año
        -- o, si empieza en el segundo semestre, el 31-dic del año siguiente.
        IF NEW.end_date <> make_date(v_year, 12, 31)
           AND NOT (extract(month FROM NEW.start_date) >= 7
                    AND NEW.end_date = make_date(v_year + 1, 12, 31)) THEN
            RAISE EXCEPTION 'El primer ejercicio termina el 31-dic de su año (o del siguiente si empieza en el segundo semestre)'
                USING ERRCODE = '23514';
        END IF;
    ELSE
        IF NEW.start_date <> v_last_end + 1 THEN
            RAISE EXCEPTION 'El ejercicio debe empezar el % (día siguiente al fin del último)',
                v_last_end + 1 USING ERRCODE = '23514';
        END IF;
        IF NEW.end_date <> make_date(v_year, 12, 31) THEN
            RAISE EXCEPTION 'El ejercicio debe terminar el %', make_date(v_year, 12, 31)
                USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER accounting_fiscal_year_guard BEFORE INSERT ON {FISCAL_YEAR}
    FOR EACH ROW EXECUTE FUNCTION accounting_fiscal_year_guard();

CREATE FUNCTION accounting_fiscal_year_tiled() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_count int;
    v_min date;
    v_max date;
    v_days int;
BEGIN
    -- Diferido: al confirmar la empresa activa puede ser otra; se fija la del ejercicio.
    PERFORM set_config('app.company_id', NEW.company_id::text, true);
    SELECT count(*), min(start_date), max(end_date),
           coalesce(sum(end_date - start_date + 1), 0)
      INTO v_count, v_min, v_max, v_days
      FROM {PERIOD} WHERE company_id = NEW.company_id AND fiscal_year_id = NEW.id;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_count = 0 OR v_min IS DISTINCT FROM NEW.start_date
       OR v_max IS DISTINCT FROM NEW.end_date
       OR v_days IS DISTINCT FROM (NEW.end_date - NEW.start_date + 1) THEN
        RAISE EXCEPTION 'Los periodos no cubren exactamente el ejercicio % (del % al %)',
            NEW.id, NEW.start_date, NEW.end_date USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
CREATE CONSTRAINT TRIGGER accounting_fiscal_year_tiled AFTER INSERT ON {FISCAL_YEAR}
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION accounting_fiscal_year_tiled();
"""

FISCAL_YEAR_GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS accounting_fiscal_year_tiled ON {FISCAL_YEAR};
DROP FUNCTION IF EXISTS accounting_fiscal_year_tiled();
DROP TRIGGER IF EXISTS accounting_fiscal_year_guard ON {FISCAL_YEAR};
DROP FUNCTION IF EXISTS accounting_fiscal_year_guard();
"""

PERIOD_GUARDS = f"""
CREATE FUNCTION accounting_period_insert_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_fy_start date;
    v_fy_end date;
    v_expected date;
    v_month_end date;
BEGIN
    SELECT start_date, end_date INTO v_fy_start, v_fy_end
      FROM {FISCAL_YEAR} WHERE id = NEW.fiscal_year_id AND company_id = NEW.company_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El ejercicio % no existe en esta empresa', NEW.fiscal_year_id
            USING ERRCODE = '23503';
    END IF;
    -- En orden: el primero empieza con el ejercicio; cada uno, al día siguiente del
    -- anterior; ninguno después del fin del ejercicio.
    SELECT coalesce(max(end_date) + 1, v_fy_start) INTO v_expected
      FROM {PERIOD} WHERE company_id = NEW.company_id AND fiscal_year_id = NEW.fiscal_year_id;
    IF NEW.start_date IS DISTINCT FROM v_expected OR v_expected > v_fy_end THEN
        RAISE EXCEPTION 'El periodo no sigue al anterior dentro del ejercicio (se esperaba %)',
            v_expected USING ERRCODE = '23514';
    END IF;
    -- Mensual: termina a fin de mes (o con el ejercicio).
    v_month_end := (make_date(extract(year FROM NEW.start_date)::int,
                              extract(month FROM NEW.start_date)::int, 1)
                    + interval '1 month')::date - 1;
    IF NEW.end_date IS DISTINCT FROM least(v_month_end, v_fy_end) THEN
        RAISE EXCEPTION 'El periodo debe terminar el %', least(v_month_end, v_fy_end)
            USING ERRCODE = '23514';
    END IF;
    IF NEW.status IS DISTINCT FROM 'open' OR NEW.status_changed_at IS NOT NULL
       OR NEW.status_changed_by_id IS NOT NULL THEN
        RAISE EXCEPTION 'Un periodo nace abierto' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER accounting_period_insert_guard BEFORE INSERT ON {PERIOD}
    FOR EACH ROW EXECUTE FUNCTION accounting_period_insert_guard();

CREATE FUNCTION accounting_period_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    IF TG_OP <> 'UPDATE' THEN
        RAISE EXCEPTION 'Los periodos no se borran (%)', TG_OP USING ERRCODE = '23514';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.company_id IS DISTINCT FROM OLD.company_id
       OR NEW.fiscal_year_id IS DISTINCT FROM OLD.fiscal_year_id
       OR NEW.start_date IS DISTINCT FROM OLD.start_date
       OR NEW.end_date IS DISTINCT FROM OLD.end_date THEN
        RAISE EXCEPTION 'Las fechas, el ejercicio y la empresa de un periodo no cambian'
            USING ERRCODE = '23514';
    END IF;
    IF OLD.status = 'closed' THEN
        RAISE EXCEPTION 'El periodo del % al % está cerrado: no cambia', OLD.start_date,
            OLD.end_date USING ERRCODE = '23514';
    END IF;
    IF NOT ((OLD.status = 'open' AND NEW.status IN ('locked', 'closed'))
            OR (OLD.status = 'locked' AND NEW.status IN ('open', 'closed'))) THEN
        RAISE EXCEPTION 'Cambio de estado no permitido: % -> %', OLD.status, NEW.status
            USING ERRCODE = '23514';
    END IF;
    IF NEW.status_changed_by_id IS NULL THEN
        RAISE EXCEPTION 'Falta quién cambia el estado del periodo' USING ERRCODE = '23514';
    END IF;
    IF NOT accounting_is_company_admin(NEW.status_changed_by_id, NEW.company_id) THEN
        RAISE EXCEPTION 'Solo un administrador activo de la empresa cambia el estado de un periodo'
            USING ERRCODE = '23514';
    END IF;
    NEW.status_changed_at := now();
    -- Solo se cierra un periodo ya terminado (decisión del usuario): fin anterior a hoy
    -- en Africa/Malabo, con now() (inicio de la transacción), como el servicio.
    IF NEW.status = 'closed'
       AND NOT (OLD.end_date < (now() AT TIME ZONE '{TIME_ZONE}')::date) THEN
        RAISE EXCEPTION 'El periodo del % al % aún no ha terminado: no se puede cerrar',
            OLD.start_date, OLD.end_date USING ERRCODE = '23514';
    END IF;
    -- Cierre en orden cronológico. Un cierre anterior aún sin confirmar no se ve: se
    -- rechaza (lado seguro).
    IF NEW.status = 'closed' AND EXISTS (
        SELECT 1 FROM {PERIOD}
         WHERE company_id = NEW.company_id AND start_date < NEW.start_date
           AND status <> 'closed'
    ) THEN
        RAISE EXCEPTION 'Hay periodos anteriores al % sin cerrar', NEW.start_date
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER accounting_period_guard BEFORE UPDATE OR DELETE ON {PERIOD}
    FOR EACH ROW EXECUTE FUNCTION accounting_period_guard();
CREATE TRIGGER accounting_period_no_truncate BEFORE TRUNCATE ON {PERIOD}
    FOR EACH STATEMENT EXECUTE FUNCTION accounting_period_guard();
"""

PERIOD_GUARDS_REVERSE = f"""
DROP TRIGGER IF EXISTS accounting_period_no_truncate ON {PERIOD};
DROP TRIGGER IF EXISTS accounting_period_guard ON {PERIOD};
DROP FUNCTION IF EXISTS accounting_period_guard();
DROP TRIGGER IF EXISTS accounting_period_insert_guard ON {PERIOD};
DROP FUNCTION IF EXISTS accounting_period_insert_guard();
"""

HISTORY_TRIGGERS = f"""
-- Escribe el historial: una fila por cada cambio de estado (la guarda del periodo ya
-- exige que todo UPDATE sea una transición válida con actor administrador).
CREATE FUNCTION accounting_period_status_history() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    INSERT INTO {HISTORY} (company_id, period_id, old_status, new_status, changed_by_id,
                           changed_at)
    VALUES (NEW.company_id, NEW.id, OLD.status, NEW.status, NEW.status_changed_by_id,
            NEW.status_changed_at);
    RETURN NULL;
END;
$$;
CREATE TRIGGER accounting_period_status_history AFTER UPDATE ON {PERIOD}
    FOR EACH ROW EXECUTE FUNCTION accounting_period_status_history();

-- Solo el trigger escribe el historial. Sin SECURITY DEFINER (la RLS forzada se aplica
-- también al dueño y no se quiere una función con privilegios del dueño): erp_app
-- conserva INSERT, pero esta guarda exige que la inserción venga de dentro de un
-- trigger (pg_trigger_depth() > 1: un INSERT directo tiene profundidad 1) y que cuadre
-- con el periodo recién cambiado en esta transacción (estado, actor y now()).
CREATE FUNCTION accounting_period_status_change_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    IF pg_trigger_depth() < 2 THEN
        RAISE EXCEPTION 'El historial de estados de los periodos solo lo escribe la base'
            USING ERRCODE = '23514';
    END IF;
    NEW.changed_at := now();
    IF NOT EXISTS (
        SELECT 1 FROM {PERIOD}
         WHERE id = NEW.period_id AND company_id = NEW.company_id
           AND status = NEW.new_status
           AND status_changed_by_id = NEW.changed_by_id
           AND status_changed_at = now()
    ) THEN
        RAISE EXCEPTION 'El historial no cuadra con el periodo %', NEW.period_id
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER accounting_period_status_change_guard BEFORE INSERT ON {HISTORY}
    FOR EACH ROW EXECUTE FUNCTION accounting_period_status_change_guard();
"""

HISTORY_TRIGGERS_REVERSE = f"""
DROP TRIGGER IF EXISTS accounting_period_status_change_guard ON {HISTORY};
DROP FUNCTION IF EXISTS accounting_period_status_change_guard();
DROP TRIGGER IF EXISTS accounting_period_status_history ON {PERIOD};
DROP FUNCTION IF EXISTS accounting_period_status_history();
"""

ENTRY_PERIOD_GUARD = f"""
CREATE FUNCTION accounting_entry_fiscal_period() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_status text;
    v_start date;
    v_end date;
BEGIN
    -- FOR SHARE: bloquear o cerrar el periodo (UPDATE) espera a este asiento, y este
    -- asiento espera a un cambio de estado en curso y ve después el estado confirmado.
    SELECT status, start_date, end_date INTO v_status, v_start, v_end
      FROM {PERIOD}
     WHERE company_id = NEW.company_id AND start_date <= NEW.date
     ORDER BY start_date DESC LIMIT 1
       FOR SHARE;
    IF NOT FOUND OR v_end < NEW.date THEN
        RAISE EXCEPTION 'Ningún ejercicio contable cubre la fecha %', NEW.date
            USING ERRCODE = '23514';
    END IF;
    IF v_status IS DISTINCT FROM 'open' THEN
        RAISE EXCEPTION 'El periodo del % al % no está abierto (%)', v_start, v_end, v_status
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER accounting_entry_fiscal_period BEFORE INSERT ON {ENTRY}
    FOR EACH ROW EXECUTE FUNCTION accounting_entry_fiscal_period();
"""

ENTRY_PERIOD_GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS accounting_entry_fiscal_period ON {ENTRY};
DROP FUNCTION IF EXISTS accounting_entry_fiscal_period();
"""

# Al revertir (antes que todo lo demás): solo si ninguna empresa tiene ejercicios.
REVERT_GUARD = f"""
-- Nadie puede crear un ejercicio entre la comprobación y el borrado de las tablas (el
-- bloqueo dura hasta el final de la transacción de la migración).
LOCK TABLE {FISCAL_YEAR} IN SHARE ROW EXCLUSIVE MODE;
DO $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_company record;
    v_found boolean := false;
BEGIN
    FOR v_company IN SELECT id FROM {COMPANY} ORDER BY id LOOP
        PERFORM set_config('app.company_id', v_company.id::text, true);
        IF EXISTS (SELECT 1 FROM {FISCAL_YEAR} WHERE company_id = v_company.id) THEN
            v_found := true;
        END IF;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_found THEN
        RAISE EXCEPTION 'No se puede revertir la migración de ejercicios sin perder información: hay empresas con ejercicios';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('accounting', '0016_account_code_prefix_index'),
        ('core', '0008_idempotency_keys'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='FiscalYear',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('start_date', models.DateField(verbose_name='inicio')),
                ('end_date', models.DateField(verbose_name='fin')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='creado')),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='core.company')),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'ejercicio',
                'verbose_name_plural': 'ejercicios',
                'ordering': ['start_date'],
            },
        ),
        migrations.CreateModel(
            name='AccountingPeriod',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('start_date', models.DateField(verbose_name='inicio')),
                ('end_date', models.DateField(verbose_name='fin')),
                ('status', models.CharField(choices=[('open', 'Abierto'), ('locked', 'Bloqueado'), ('closed', 'Cerrado')], default='open', max_length=10, verbose_name='estado')),
                ('status_changed_at', models.DateTimeField(blank=True, null=True, verbose_name='cambio de estado')),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='core.company')),
                ('status_changed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('fiscal_year', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='periods', to='accounting.fiscalyear', verbose_name='ejercicio')),
            ],
            options={
                'verbose_name': 'periodo',
                'verbose_name_plural': 'periodos',
                'ordering': ['start_date'],
            },
        ),
        migrations.AddConstraint(
            model_name='fiscalyear',
            constraint=models.UniqueConstraint(fields=('company', 'start_date'), name='fiscal_year_unique_start'),
        ),
        migrations.AddConstraint(
            model_name='fiscalyear',
            constraint=models.UniqueConstraint(fields=('company', 'id'), name='fiscal_year_unique_company_id'),
        ),
        migrations.AddConstraint(
            model_name='fiscalyear',
            constraint=models.CheckConstraint(condition=models.Q(('end_date__gte', models.F('start_date'))), name='fiscal_year_dates_ordered'),
        ),
        migrations.AddConstraint(
            model_name='accountingperiod',
            constraint=models.UniqueConstraint(fields=('company', 'start_date'), name='period_unique_start'),
        ),
        migrations.AddConstraint(
            model_name='accountingperiod',
            constraint=models.UniqueConstraint(fields=('company', 'id'), name='period_unique_company_id'),
        ),
        migrations.AddConstraint(
            model_name='accountingperiod',
            constraint=models.CheckConstraint(condition=models.Q(('end_date__gte', models.F('start_date'))), name='period_dates_ordered'),
        ),
        migrations.AddConstraint(
            model_name='accountingperiod',
            constraint=models.CheckConstraint(condition=models.Q(('status__in', ['open', 'locked', 'closed'])), name='period_status_valid'),
        ),
        migrations.AddConstraint(
            model_name='accountingperiod',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status_changed_at__isnull', True), ('status_changed_by__isnull', True)), models.Q(('status_changed_at__isnull', False), ('status_changed_by__isnull', False)), _connector='OR'), name='period_status_change_complete'),
        ),
        migrations.CreateModel(
            name='PeriodStatusChange',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('old_status', models.CharField(choices=[('open', 'Abierto'), ('locked', 'Bloqueado'), ('closed', 'Cerrado')], max_length=10, verbose_name='estado anterior')),
                ('new_status', models.CharField(choices=[('open', 'Abierto'), ('locked', 'Bloqueado'), ('closed', 'Cerrado')], max_length=10, verbose_name='estado nuevo')),
                ('changed_at', models.DateTimeField(verbose_name='fecha')),
                ('changed_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='core.company')),
                ('period', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='status_changes', to='accounting.accountingperiod')),
            ],
            options={
                'verbose_name': 'cambio de estado de periodo',
                'verbose_name_plural': 'cambios de estado de periodo',
                'db_table': 'accounting_period_status_change',
                'ordering': ['id'],
                'constraints': [models.CheckConstraint(condition=models.Q(('old_status__in', ['open', 'locked', 'closed']), ('new_status__in', ['open', 'locked', 'closed']), models.Q(('old_status', models.F('new_status')), _negated=True)), name='period_status_change_valid')],
            },
        ),
        migrations.RunSQL(IS_COMPANY_ADMIN, reverse_sql=IS_COMPANY_ADMIN_REVERSE),
        enable_company_rls(FISCAL_YEAR),
        *make_append_only(FISCAL_YEAR),
        migrations.RunSQL(FISCAL_YEAR_GUARD, reverse_sql=FISCAL_YEAR_GUARD_REVERSE),
        enable_company_rls(PERIOD),
        same_company_fk(PERIOD, "fiscal_year_id", FISCAL_YEAR),
        revoke_from_app_role(PERIOD, "DELETE, TRUNCATE"),
        restrict_app_update_to_columns(
            PERIOD, ("status", "status_changed_at", "status_changed_by_id")
        ),
        migrations.RunSQL(PERIOD_GUARDS, reverse_sql=PERIOD_GUARDS_REVERSE),
        enable_company_rls(HISTORY),
        same_company_fk(HISTORY, "period_id", PERIOD),
        *make_append_only(HISTORY),
        migrations.RunSQL(HISTORY_TRIGGERS, reverse_sql=HISTORY_TRIGGERS_REVERSE),
        migrations.RunSQL(ENTRY_PERIOD_GUARD, reverse_sql=ENTRY_PERIOD_GUARD_REVERSE),
        migrations.RunSQL(migrations.RunSQL.noop, reverse_sql=REVERT_GUARD),
    ]
