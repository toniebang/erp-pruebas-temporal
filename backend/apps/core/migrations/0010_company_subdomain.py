"""Subdominio por empresa (D-111): la empresa activa se resuelve por el Host.

1. Columna ``subdomain`` (primero NULL).
2. Relleno determinista de las empresas existentes: ``empresa-<id>``. La RLS de
   core_company (core 0006) solo deja modificar la empresa activa, también al dueño:
   se fija ``app.company_id`` fila a fila dentro de la transacción de la migración.
3. NOT NULL + UNIQUE y los CHECK de formato y de nombres reservados (los genera el
   modelo a partir de ``apps.core.subdomains``: un cambio de la lista exige otra
   migración).
4. Trigger ``core_company_subdomain_guard``: el subdominio solo lo cambia el DUEÑO de la
   tabla (comando ``change_company_subdomain`` con la conexión ``owner``). Para el rol de
   la aplicación es inmutable (23514), también por SQL directo.

Reversible solo si es seguro: deshacerla borra la columna, así que se niega si alguna
empresa tiene un subdominio distinto del derivado ``empresa-<id>`` (se perdería un
subdominio asignado por el proveedor).
"""

from django.db import migrations, models

import apps.core.subdomains
from apps.core.rls import FUNCTION_SEARCH_PATH

TABLE = "core_company"

FILL = f"""
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN SELECT id FROM {TABLE} WHERE subdomain IS NULL ORDER BY id LOOP
        PERFORM set_config('app.company_id', r.id::text, true);
        UPDATE {TABLE} SET subdomain = 'empresa-' || r.id WHERE id = r.id;
    END LOOP;
    PERFORM set_config('app.company_id', '', true);
END;
$$;
"""

# Al deshacer: solo si todos los subdominios son los derivados (nada que perder).
UNFILL_CHECK = f"""
DO $$
BEGIN
    LOCK TABLE {TABLE} IN SHARE ROW EXCLUSIVE MODE;
    IF EXISTS (
        SELECT 1 FROM {TABLE}
        WHERE subdomain IS NOT NULL AND subdomain <> 'empresa-' || id
    ) THEN
        RAISE EXCEPTION 'No se puede deshacer core 0010: hay empresas con un subdominio '
            'asignado (distinto de empresa-<id>) que se perdería.'
            USING ERRCODE = '55000';
    END IF;
END;
$$;
"""

GUARD = f"""
CREATE FUNCTION core_company_subdomain_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    IF NEW.subdomain IS DISTINCT FROM OLD.subdomain
       AND current_user <> (SELECT pg_get_userbyid(c.relowner)
                            FROM pg_class c WHERE c.oid = TG_RELID) THEN
        RAISE EXCEPTION 'El subdominio de una empresa no se cambia desde la aplicación'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER core_company_subdomain_guard BEFORE UPDATE ON {TABLE}
    FOR EACH ROW EXECUTE FUNCTION core_company_subdomain_guard();
"""

GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS core_company_subdomain_guard ON {TABLE};
DROP FUNCTION IF EXISTS core_company_subdomain_guard();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0009_auditlog_issue_action"),
    ]

    operations = [
        migrations.AddField(
            model_name="company",
            name="subdomain",
            field=models.CharField(max_length=40, null=True, verbose_name="subdominio"),
        ),
        migrations.RunSQL(sql=FILL, reverse_sql=UNFILL_CHECK),
        migrations.AlterField(
            model_name="company",
            name="subdomain",
            field=models.CharField(
                max_length=40,
                unique=True,
                validators=[apps.core.subdomains.validate_subdomain],
                verbose_name="subdominio",
            ),
        ),
        migrations.AddConstraint(
            model_name="company",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("subdomain__regex", "^[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])$"),
                    models.Q(("subdomain__contains", "--"), _negated=True),
                ),
                name="company_subdomain_format",
            ),
        ),
        migrations.AddConstraint(
            model_name="company",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "subdomain__in",
                        (
                            "admin",
                            "api",
                            "app",
                            "assets",
                            "auth",
                            "blog",
                            "cdn",
                            "demo",
                            "dev",
                            "docs",
                            "help",
                            "login",
                            "mail",
                            "media",
                            "smtp",
                            "staging",
                            "static",
                            "status",
                            "support",
                            "test",
                            "www",
                        ),
                    ),
                    _negated=True,
                ),
                name="company_subdomain_not_reserved",
            ),
        ),
        migrations.RunSQL(sql=GUARD, reverse_sql=GUARD_REVERSE),
    ]
