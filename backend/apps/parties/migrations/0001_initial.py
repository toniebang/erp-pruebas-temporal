"""Terceros (función 5): tabla ``parties_party``.

Garantías en la base:
- RLS forzada por empresa.
- La aplicación (``erp_app``) no puede borrar ni vaciar la tabla, y solo puede hacer
  UPDATE de los campos editables y de ``is_active`` (permisos de columna). Los terceros
  no se borran: se desactivan.
- Trigger ``parties_party_guard`` (BEFORE UPDATE OR DELETE, y de sentencia en
  TRUNCATE): ``id``, ``company_id``, ``created_at`` y ``created_by_id`` no cambian, y el
  borrado y el vaciado se rechazan, también para el rol dueño (segunda barrera).
- Restricciones únicas con la empresa (código y NIF, cuando no están vacíos) y CHECK de
  formato: código, razón social no vacía, tipo, NIF normalizado (ASCII visible, sin
  minúsculas) y país de 2 letras mayúsculas.

Reversible solo sin pérdida de datos: al revertir, la primera operación bloquea la tabla
(SHARE ROW EXCLUSIVE) y se niega si alguna empresa tiene terceros.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

from apps.core.rls import (
    FUNCTION_SEARCH_PATH,
    enable_company_rls,
    restrict_app_update_to_columns,
    revoke_from_app_role,
)

COMPANY = "core_company"
PARTY = "parties_party"
EDITABLE_COLUMNS = (
    "code",
    "name",
    "trade_name",
    "kind",
    "is_customer",
    "is_supplier",
    "tax_id",
    "country",
    "legal_form",
    "trade_register_number",
    "address",
    "city",
    "email",
    "phone",
    "notes",
    "is_active",
)

PARTY_GUARD = f"""
CREATE FUNCTION parties_party_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    IF TG_OP IN ('DELETE', 'TRUNCATE') THEN
        RAISE EXCEPTION 'Los terceros no se borran: se desactivan' USING ERRCODE = '23514';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.company_id IS DISTINCT FROM OLD.company_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at
       OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id THEN
        RAISE EXCEPTION 'El id, la empresa y la creación de un tercero no cambian'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER parties_party_guard BEFORE UPDATE OR DELETE ON {PARTY}
    FOR EACH ROW EXECUTE FUNCTION parties_party_guard();
-- TRUNCATE no dispara triggers de fila: necesita uno de sentencia.
CREATE TRIGGER parties_party_no_truncate BEFORE TRUNCATE ON {PARTY}
    FOR EACH STATEMENT EXECUTE FUNCTION parties_party_guard();
"""

PARTY_GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS parties_party_no_truncate ON {PARTY};
DROP TRIGGER IF EXISTS parties_party_guard ON {PARTY};
DROP FUNCTION IF EXISTS parties_party_guard();
"""

# Al revertir (antes que todo lo demás): solo si ninguna empresa tiene terceros.
REVERT_GUARD = f"""
LOCK TABLE {PARTY} IN SHARE ROW EXCLUSIVE MODE;
DO $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_company record;
    v_found boolean := false;
BEGIN
    FOR v_company IN SELECT id FROM {COMPANY} ORDER BY id LOOP
        PERFORM set_config('app.company_id', v_company.id::text, true);
        IF EXISTS (SELECT 1 FROM {PARTY} WHERE company_id = v_company.id) THEN
            v_found := true;
        END IF;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_found THEN
        RAISE EXCEPTION 'No se puede revertir la migración de terceros sin perder información: hay empresas con terceros';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('core', '0008_idempotency_keys'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Party',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(blank=True, default='', max_length=20, verbose_name='código')),
                ('name', models.CharField(max_length=200, verbose_name='razón social o nombre')),
                ('trade_name', models.CharField(blank=True, default='', max_length=200, verbose_name='nombre comercial')),
                ('kind', models.CharField(choices=[('company', 'Persona jurídica'), ('individual', 'Persona física')], max_length=10, verbose_name='tipo de persona')),
                ('is_customer', models.BooleanField(default=False, verbose_name='cliente')),
                ('is_supplier', models.BooleanField(default=False, verbose_name='proveedor')),
                ('tax_id', models.CharField(blank=True, default='', max_length=50, verbose_name='NIF o identificación fiscal')),
                ('country', models.CharField(default='GQ', max_length=2, verbose_name='país (ISO 3166-1)')),
                ('legal_form', models.CharField(blank=True, default='', max_length=100, verbose_name='forma jurídica')),
                ('trade_register_number', models.CharField(blank=True, default='', max_length=50, verbose_name='número RCCM / Registro Mercantil')),
                ('address', models.CharField(blank=True, default='', max_length=255, verbose_name='dirección')),
                ('city', models.CharField(blank=True, default='', max_length=100, verbose_name='ciudad')),
                ('email', models.EmailField(blank=True, default='', max_length=254, verbose_name='email')),
                ('phone', models.CharField(blank=True, default='', max_length=30, verbose_name='teléfono')),
                ('notes', models.CharField(blank=True, default='', max_length=500, verbose_name='notas')),
                ('is_active', models.BooleanField(default=True, verbose_name='activo')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='creado')),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='core.company')),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'tercero',
                'verbose_name_plural': 'terceros',
                'ordering': ['name', 'id'],
                'indexes': [models.Index(fields=['company', 'name'], name='party_company_name')],
                'constraints': [models.UniqueConstraint(fields=('company', 'id'), name='party_unique_company_id'), models.UniqueConstraint(condition=models.Q(('code', ''), _negated=True), fields=('company', 'code'), name='party_unique_code'), models.UniqueConstraint(condition=models.Q(('tax_id', ''), _negated=True), fields=('company', 'tax_id'), name='party_unique_tax_id'), models.CheckConstraint(condition=models.Q(('code', ''), ('code__regex', '^[A-Z0-9][A-Z0-9._/-]{0,19}$'), _connector='OR'), name='party_code_format'), models.CheckConstraint(condition=models.Q(('name__regex', '[^\\t\\n\\v\\f\\r\\u001c-\\u001f \\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\u0001-\\u0008\\u000e-\\u001b\\u007f-\\u0084\\u0086-\\u009f\\u00ad\\u061c\\u200b-\\u200f\\u202a-\\u202e\\u2060-\\u2064\\u2066-\\u206f\\ufeff\\u034f\\u115f-\\u1160\\u17b4-\\u17b5\\u180b-\\u180f\\u2800\\u3164\\ufe00-\\ufe0f\\uffa0\\U00016fe4\\U0001d159\\U000e0100-\\U000e01ef]')), name='party_name_not_blank'), models.CheckConstraint(condition=models.Q(('kind__in', ['company', 'individual'])), name='party_kind_valid'), models.CheckConstraint(condition=models.Q(('tax_id', ''), models.Q(('tax_id__regex', '^[!-~]{1,50}$'), models.Q(('tax_id__regex', '[a-z]'), _negated=True)), _connector='OR'), name='party_tax_id_normalized'), models.CheckConstraint(condition=models.Q(('country__regex', '^[A-Z]{2}$')), name='party_country_format')],
            },
        ),
        enable_company_rls(PARTY),
        revoke_from_app_role(PARTY, "DELETE, TRUNCATE"),
        restrict_app_update_to_columns(PARTY, EDITABLE_COLUMNS),
        migrations.RunSQL(PARTY_GUARD, reverse_sql=PARTY_GUARD_REVERSE),
        migrations.RunSQL(migrations.RunSQL.noop, reverse_sql=REVERT_GUARD),
    ]
