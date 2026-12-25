"""Claves de idempotencia (``IdempotencyKey``) y acción de auditoría ``load_template``.

Garantías en Postgres sobre ``core_idempotencykey``:
- RLS forzada por empresa (``app.company_id``).
- ``core_idempotencykey_insert_guard`` (BEFORE INSERT): fija ``created_at := now()`` y
  ``expires_at := now() + 24 h`` sea cual sea el valor enviado (nadie puede crear una
  clave que dure más ni fechada en el pasado), y exige que la fila nazca pendiente
  (``response_status`` y ``response_body`` nulos): solo se completa con el UPDATE.
- CHECK ``idempotency_response_body_size``: el cuerpo guardado ocupa como máximo 2 MiB.
- El rol de la aplicación solo puede hacer UPDATE de ``response_status`` y
  ``response_body`` (completar la clave); sin TRUNCATE.
- ``core_idempotencykey_guard`` (BEFORE UPDATE OR DELETE): una clave solo pasa una vez de
  pendiente a completada, sin cambiar nada más; una clave vigente (``expires_at`` > now())
  no se borra. Solo se borran las caducadas (purga o reutilización de la clave).
- ``core_idempotencykey_completed`` (constraint trigger diferido): al confirmar, toda
  clave insertada en la transacción debe estar completada. Una clave pendiente no puede
  quedar guardada.

Reversible: al revertir se borra la tabla. Solo contiene respuestas guardadas durante 24 h
para repetir peticiones; no son datos contables (los asientos y su auditoría quedan).
"""

import apps.core.models
import django.db.models.deletion
import django.db.models.functions.datetime
from django.conf import settings
from django.db import migrations, models

from apps.core.rls import FUNCTION_SEARCH_PATH, enable_company_rls, restrict_app_update_to_columns

TABLE = "core_idempotencykey"

GUARD = f"""
CREATE FUNCTION core_idempotencykey_insert_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    IF NEW.response_status IS NOT NULL OR NEW.response_body IS NOT NULL THEN
        RAISE EXCEPTION 'Una clave de idempotencia nace pendiente, sin respuesta'
            USING ERRCODE = '23514';
    END IF;
    NEW.created_at := now();
    NEW.expires_at := now() + interval '24 hours';
    RETURN NEW;
END;
$$;
CREATE TRIGGER core_idempotencykey_insert_guard BEFORE INSERT ON {TABLE}
    FOR EACH ROW EXECUTE FUNCTION core_idempotencykey_insert_guard();

CREATE FUNCTION core_idempotencykey_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.expires_at > now() THEN
            RAISE EXCEPTION 'Una clave de idempotencia vigente no se borra'
                USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.response_status IS NOT NULL THEN
        RAISE EXCEPTION 'Una clave de idempotencia completada no cambia'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.response_status IS NULL
       OR NEW.id IS DISTINCT FROM OLD.id
       OR NEW.company_id IS DISTINCT FROM OLD.company_id
       OR NEW.user_id IS DISTINCT FROM OLD.user_id
       OR NEW.endpoint IS DISTINCT FROM OLD.endpoint
       OR NEW.key IS DISTINCT FROM OLD.key
       OR NEW.request_hash IS DISTINCT FROM OLD.request_hash
       OR NEW.created_at IS DISTINCT FROM OLD.created_at
       OR NEW.expires_at IS DISTINCT FROM OLD.expires_at THEN
        RAISE EXCEPTION 'Una clave de idempotencia solo se completa con su respuesta'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER core_idempotencykey_guard BEFORE UPDATE OR DELETE ON {TABLE}
    FOR EACH ROW EXECUTE FUNCTION core_idempotencykey_guard();

CREATE FUNCTION core_idempotencykey_completed() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_status integer;
    v_found boolean;
BEGIN
    -- Al confirmar, la empresa activa ya puede haberse restaurado: se fija la de la fila
    -- para que la RLS no la oculte (como los triggers diferidos de contabilidad).
    PERFORM set_config('app.company_id', NEW.company_id::text, true);
    SELECT response_status INTO v_status FROM {TABLE} WHERE id = NEW.id;
    v_found := FOUND;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    -- Sin fila: se borró en la misma transacción (solo posible si ya había caducado);
    -- no queda nada pendiente guardado.
    IF v_found AND v_status IS NULL THEN
        RAISE EXCEPTION 'Clave de idempotencia sin respuesta al confirmar'
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
CREATE CONSTRAINT TRIGGER core_idempotencykey_completed AFTER INSERT ON {TABLE}
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION core_idempotencykey_completed();
"""

GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS core_idempotencykey_completed ON {TABLE};
DROP TRIGGER IF EXISTS core_idempotencykey_guard ON {TABLE};
DROP TRIGGER IF EXISTS core_idempotencykey_insert_guard ON {TABLE};
DROP FUNCTION IF EXISTS core_idempotencykey_completed();
DROP FUNCTION IF EXISTS core_idempotencykey_guard();
DROP FUNCTION IF EXISTS core_idempotencykey_insert_guard();
"""


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0007_company_managers'),
    ]

    operations = [
        migrations.AlterField(
            model_name='auditlog',
            name='action',
            field=models.CharField(choices=[('create', 'Creación'), ('update', 'Modificación'), ('delete', 'Eliminación'), ('reverse', 'Reversión'), ('load_template', 'Carga de plantilla')], max_length=20, verbose_name='acción'),
        ),
        migrations.CreateModel(
            name='IdempotencyKey',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('endpoint', models.CharField(max_length=200, verbose_name='endpoint')),
                ('key', models.CharField(max_length=255, verbose_name='clave')),
                ('request_hash', models.CharField(max_length=64, verbose_name='huella de la petición')),
                ('response_status', models.PositiveSmallIntegerField(blank=True, null=True, verbose_name='estado HTTP')),
                ('response_body', models.TextField(blank=True, null=True, verbose_name='cuerpo de la respuesta')),
                ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now(), verbose_name='creada')),
                ('expires_at', models.DateTimeField(verbose_name='caduca')),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='core.company')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'clave de idempotencia',
                'verbose_name_plural': 'claves de idempotencia',
                'indexes': [models.Index(fields=['company', 'expires_at'], name='idempotency_company_expires')],
                'constraints': [models.UniqueConstraint(fields=('company', 'user', 'endpoint', 'key'), name='idempotency_unique_key'), models.CheckConstraint(condition=models.Q(('key__regex', '^[!-~]{1,255}$')), name='idempotency_key_format'), models.CheckConstraint(condition=models.Q(('endpoint', ''), _negated=True), name='idempotency_endpoint_not_empty'), models.CheckConstraint(condition=models.Q(('request_hash__regex', '^[0-9a-f]{64}$')), name='idempotency_request_hash_format'), models.CheckConstraint(condition=models.Q(models.Q(('response_body__isnull', True), ('response_status__isnull', True)), models.Q(('response_body__isnull', False), ('response_status__gte', 200), ('response_status__isnull', False), ('response_status__lte', 299)), _connector='OR'), name='idempotency_response_complete'), models.CheckConstraint(condition=models.Q(('expires_at__gt', models.F('created_at'))), name='idempotency_expires_after_creation'), models.CheckConstraint(condition=models.Q(('response_body__isnull', True), models.lookups.LessThanOrEqual(apps.core.models.OctetLength('response_body'), 2097152), _connector='OR'), name='idempotency_response_body_size')],
            },
        ),
        enable_company_rls(TABLE),
        restrict_app_update_to_columns(TABLE, ("response_status", "response_body")),
        migrations.RunSQL(GUARD, reverse_sql=GUARD_REVERSE),
    ]
