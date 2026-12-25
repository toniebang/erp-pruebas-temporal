"""Invitaciones por email (D-152, segunda entrega): ``core_invitation``.

Garantías en Postgres:
- RLS forzada por empresa (``app.company_id``).
- Restricción única parcial ``invitation_one_open_per_email``: una sola invitación
  abierta (sin aceptar ni revocar) por (empresa, ``lower(email)``).
- CHECK: rol invitable (contador o consulta), idioma, formato del SHA-256, caducidad
  posterior a la creación, un solo desenlace (aceptada o revocada) y aceptada con usuario.
- El rol de la aplicación no borra ni vacía la tabla y solo puede hacer UPDATE de las
  columnas del ciclo de vida (token, caducidad, envío, aceptación, revocación).
- ``core_invitation_guard`` (BEFORE UPDATE OR DELETE): una invitación cerrada no cambia,
  no se tocan sus datos de origen (empresa, email, rol, idioma, autor, creación) y no se
  borra.

Reversible solo si la tabla está vacía: al deshacer se comprueba (ya sin RLS) y se niega
si hay invitaciones, para no perder su historial (la auditoría las referencia).
"""

import django.db.models.deletion
import django.db.models.functions.text
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

from apps.core.rls import (
    FUNCTION_SEARCH_PATH,
    enable_company_rls,
    restrict_app_update_to_columns,
    revoke_from_app_role,
)

TABLE = "core_invitation"

GUARD = f"""
CREATE FUNCTION core_invitation_guard() RETURNS trigger LANGUAGE plpgsql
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
    RETURN NEW;
END;
$$;
CREATE TRIGGER core_invitation_guard BEFORE UPDATE OR DELETE ON {TABLE}
    FOR EACH ROW EXECUTE FUNCTION core_invitation_guard();
"""

GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS core_invitation_guard ON {TABLE};
DROP FUNCTION IF EXISTS core_invitation_guard();
"""


def refuse_if_not_empty(apps, schema_editor):
    """Al deshacer (con la RLS ya desactivada): no borrar invitaciones existentes."""
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(f"LOCK TABLE {TABLE} IN SHARE ROW EXCLUSIVE MODE")
        cursor.execute(f"SELECT EXISTS (SELECT 1 FROM {TABLE})")
        if cursor.fetchone()[0]:
            raise RuntimeError(
                "core 0014 no se puede deshacer: hay invitaciones guardadas y se perdería "
                "su historial."
            )


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0013_membership_last_login'),
    ]

    operations = [
        migrations.CreateModel(
            name='Invitation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('email', models.EmailField(max_length=254, verbose_name='email')),
                ('role', models.CharField(choices=[('admin', 'Administrador'), ('accountant', 'Contador'), ('viewer', 'Consulta')], max_length=20, verbose_name='rol')),
                ('language', models.CharField(choices=[('es', 'Español'), ('fr', 'Français'), ('en', 'English')], default='es', max_length=2, verbose_name='idioma')),
                ('token_hash', models.CharField(max_length=64, verbose_name='huella del token')),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now, verbose_name='creada')),
                ('expires_at', models.DateTimeField(verbose_name='caduca')),
                ('last_sent_at', models.DateTimeField(blank=True, null=True, verbose_name='último envío')),
                ('accepted_at', models.DateTimeField(blank=True, null=True, verbose_name='aceptada')),
                ('revoked_at', models.DateTimeField(blank=True, null=True, verbose_name='revocada')),
                ('accepted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='core.company')),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'invitación',
                'verbose_name_plural': 'invitaciones',
                'constraints': [models.UniqueConstraint(fields=('company', 'token_hash'), name='invitation_unique_token'), models.UniqueConstraint(django.db.models.functions.text.Lower('email'), models.F('company'), condition=models.Q(('accepted_at__isnull', True), ('revoked_at__isnull', True)), name='invitation_one_open_per_email'), models.CheckConstraint(condition=models.Q(('role__in', ['accountant', 'viewer'])), name='invitation_role_invitable'), models.CheckConstraint(condition=models.Q(('language__in', ['es', 'fr', 'en'])), name='invitation_language_valid'), models.CheckConstraint(condition=models.Q(('token_hash__regex', '^[0-9a-f]{64}$')), name='invitation_token_hash_format'), models.CheckConstraint(condition=models.Q(('email', ''), _negated=True), name='invitation_email_set'), models.CheckConstraint(condition=models.Q(('expires_at__gt', models.F('created_at'))), name='invitation_expires_after_creation'), models.CheckConstraint(condition=models.Q(('accepted_at__isnull', True), ('revoked_at__isnull', True), _connector='OR'), name='invitation_single_outcome'), models.CheckConstraint(condition=models.Q(models.Q(('accepted_at__isnull', True), ('accepted_by__isnull', True)), models.Q(('accepted_at__isnull', False), ('accepted_by__isnull', False)), _connector='OR'), name='invitation_accepted_by_set')],
            },
        ),
        migrations.RunPython(migrations.RunPython.noop, refuse_if_not_empty),
        enable_company_rls(TABLE),
        migrations.RunSQL(GUARD, GUARD_REVERSE),
        revoke_from_app_role(TABLE, "DELETE, TRUNCATE"),
        restrict_app_update_to_columns(
            TABLE,
            ("token_hash", "expires_at", "last_sent_at", "accepted_at", "accepted_by_id", "revoked_at"),
        ),
    ]
