"""Topes de envío de invitaciones (revisión de seguridad M1 de D-152).

- ``core_invitation.send_count`` (1..5, CHECK ``invitation_send_count_range``): correos
  programados de la invitación. El rol de la aplicación puede actualizarlo y
  ``core_invitation_guard`` exige que solo suba de uno en uno.
- ``core_invitationsend``: un registro por correo programado (alta o reenvío), con RLS,
  FK compuesta a la invitación de la misma empresa, solo inserción y ``created_at``
  fijado por la base con ``now()``. Con él se cuentan, con la empresa bloqueada, el
  intervalo entre reenvíos y el tope diario por empresa.

Las invitaciones existentes quedan con ``send_count = 1`` y sin registros de envío (no
cuentan para el tope de las 24 horas siguientes al despliegue).

Reversible: al deshacer se pierden los contadores de envío (dato operativo; cada envío
sigue en la auditoría) y se restaura el trigger de la 0014.
"""

import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

from apps.core.rls import (
    FUNCTION_SEARCH_PATH,
    _app_role,
    enable_company_rls,
    make_append_only,
    same_company_fk,
)

SENDS = "core_invitationsend"

_GUARD_HEAD = f"""
CREATE OR REPLACE FUNCTION core_invitation_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Las invitaciones no se borran' USING ERRCODE = '23514';
    END IF;
    IF OLD.accepted_at IS NOT NULL OR OLD.revoked_at IS NOT NULL THEN
        RAISE EXCEPTION 'Una invitación aceptada o revocada no cambia'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.company_id IS DISTINCT FROM OLD.company_id
       OR NEW.email IS DISTINCT FROM OLD.email
       OR NEW.role IS DISTINCT FROM OLD.role
       OR NEW.language IS DISTINCT FROM OLD.language
       OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Los datos de origen de una invitación no cambian'
            USING ERRCODE = '23514';
    END IF;
"""
_GUARD_TAIL = """
    RETURN NEW;
END;
$$;
"""
# Versión de la 0015: send_count solo sube de uno en uno.
GUARD = (
    _GUARD_HEAD
    + """
    IF NEW.send_count IS DISTINCT FROM OLD.send_count
       AND NEW.send_count IS DISTINCT FROM OLD.send_count + 1 THEN
        RAISE EXCEPTION 'El contador de envíos de una invitación solo sube de uno en uno'
            USING ERRCODE = '23514';
    END IF;
"""
    + _GUARD_TAIL
)
# Versión de la 0014 (al deshacer).
GUARD_0014 = _GUARD_HEAD + _GUARD_TAIL

SEND_INSERT = f"""
CREATE FUNCTION core_invitationsend_insert() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    NEW.created_at := now();
    RETURN NEW;
END;
$$;
CREATE TRIGGER core_invitationsend_insert BEFORE INSERT ON {SENDS}
    FOR EACH ROW EXECUTE FUNCTION core_invitationsend_insert();
"""
SEND_INSERT_REVERSE = f"""
DROP TRIGGER IF EXISTS core_invitationsend_insert ON {SENDS};
DROP FUNCTION IF EXISTS core_invitationsend_insert();
"""


def grant_send_count(apps, schema_editor):
    role = _app_role(schema_editor)
    schema_editor.execute(f'GRANT UPDATE ("send_count") ON "core_invitation" TO {role}')


def revoke_send_count(apps, schema_editor):
    role = _app_role(schema_editor)
    schema_editor.execute(f'REVOKE UPDATE ("send_count") ON "core_invitation" FROM {role}')


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0014_invitation'),
    ]

    operations = [
        migrations.CreateModel(
            name='InvitationSend',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now(), verbose_name='fecha')),
            ],
            options={
                'verbose_name': 'envío de invitación',
                'verbose_name_plural': 'envíos de invitaciones',
            },
        ),
        migrations.AddField(
            model_name='invitation',
            name='send_count',
            field=models.PositiveSmallIntegerField(default=1, verbose_name='envíos'),
        ),
        migrations.AddConstraint(
            model_name='invitation',
            constraint=models.UniqueConstraint(fields=('company', 'id'), name='invitation_company_id'),
        ),
        migrations.AddConstraint(
            model_name='invitation',
            constraint=models.CheckConstraint(condition=models.Q(('send_count__gte', 1), ('send_count__lte', 5)), name='invitation_send_count_range'),
        ),
        migrations.AddField(
            model_name='invitationsend',
            name='company',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='core.company'),
        ),
        migrations.AddField(
            model_name='invitationsend',
            name='invitation',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='core.invitation'),
        ),
        migrations.AddIndex(
            model_name='invitationsend',
            index=models.Index(fields=['company', 'created_at'], name='invitationsend_company_time'),
        ),
        migrations.AddIndex(
            model_name='invitationsend',
            index=models.Index(fields=['company', 'invitation', 'created_at'], name='invitationsend_invitation'),
        ),
        enable_company_rls(SENDS),
        same_company_fk(SENDS, "invitation_id", "core_invitation"),
        migrations.RunSQL(SEND_INSERT, SEND_INSERT_REVERSE),
        *make_append_only(SENDS),
        migrations.RunPython(grant_send_count, revoke_send_count),
        migrations.RunSQL(GUARD, GUARD_0014),
    ]
