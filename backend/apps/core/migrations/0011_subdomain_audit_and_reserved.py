"""Subdominio por empresa, segunda parte (revisiones de la sesión D-111).

1. Lista de nombres reservados ampliada (``apps.core.subdomains``): se regenera el CHECK
   ``company_subdomain_not_reserved``. ANTES se comprueba que ninguna empresa tenga ya un
   subdominio que pasa a estar reservado; si alguna lo tiene, la migración falla con la
   lista (id y subdominio) y no cambia nada: hay que asignarle otro con
   ``change_company_subdomain`` y volver a migrar.
2. La unicidad pasa a una restricción con nombre fijo, ``company_subdomain_unique``: los
   comandos traducen su violación (altas o cambios simultáneos) a "ya está en uso".
3. Trigger ``core_company_subdomain_audit`` (AFTER UPDATE OF subdomain): TODO cambio de
   subdominio deja un registro de auditoría en la empresa, lo haga el comando o
   cualquier otra vía con el rol dueño (p. ej. psql). Guarda el valor anterior y el
   nuevo, el rol de Postgres (``db_role``) y el operador si la sesión fijó
   ``app.audit_operator`` (el comando lo hace con ``set_config(..., true)``); ``source``
   es ``command`` con operador y ``sql`` sin él. El comando ya no escribe la auditoría:
   un único registro por cambio. Como la RLS de ``core_auditlog`` está forzada (también
   para el dueño), la función fija ``app.company_id`` a la empresa durante la inserción y
   restaura el valor anterior (mismo patrón que ``accounting_company_currency_guard``).
   El rol de la aplicación no llega aquí: el trigger BEFORE de la 0010 se lo impide.

Reversible: el CHECK vuelve a la lista anterior (más corta: lo que cumple la nueva la
cumple), la unicidad vuelve a la restricción de Django de la 0010 y se borra el trigger
(los registros de auditoría ya escritos se conservan).
"""

from django.db import migrations, models

import apps.core.subdomains
from apps.core.rls import FUNCTION_SEARCH_PATH

TABLE = "core_company"

# Copia fija de apps.core.subdomains.RESERVED_SUBDOMAINS en esta migración (una
# migración no debe cambiar si la lista cambia después: eso exigirá otra migración).
RESERVED = (
    "abuse", "account", "accounts", "admin", "aide", "api", "app", "apps", "assets",
    "auth", "autoconfig", "autodiscover", "ayuda", "backend", "beta", "billing", "blog",
    "cdn", "ci", "compte", "connexion", "console", "cuenta", "dashboard", "demo", "dev",
    "docs", "email", "erp", "facturacion", "facturation", "files", "frontend", "ftp",
    "git", "grafana", "help", "hostmaster", "id", "images", "imap", "img", "inscription",
    "internal", "intranet", "localhost", "login", "logout", "mail", "media", "metrics",
    "monitor", "mx", "no-reply", "noreply", "ns", "ns1", "ns2", "ns3", "ns4", "oauth",
    "ohada", "ohadaerp", "panel", "pay", "payment", "payments", "pop", "pop3", "portal",
    "postmaster", "preprod", "prod", "public", "registro", "sandbox", "secure",
    "security", "seguridad", "signin", "signup", "smtp", "soporte", "sso", "staging",
    "static", "status", "support", "system", "test", "uploads", "vpn", "webmail", "www",
    "www1", "www2",
)  # fmt: skip

_RESERVED_SQL = ", ".join(f"'{name}'" for name in RESERVED)

RESERVED_CONFLICT_CHECK = f"""
DO $$
DECLARE
    v_conflicts text;
BEGIN
    SELECT string_agg(id::text || ' (' || subdomain || ')', ', ' ORDER BY id)
    INTO v_conflicts
    FROM {TABLE} WHERE subdomain IN ({_RESERVED_SQL});
    IF v_conflicts IS NOT NULL THEN
        RAISE EXCEPTION 'core 0011: estas empresas tienen un subdominio que pasa a estar '
            'reservado: %. Asígnales otro con change_company_subdomain y vuelve a migrar.',
            v_conflicts
            USING ERRCODE = '23514';
    END IF;
END;
$$;
"""

AUDIT = f"""
CREATE FUNCTION core_company_subdomain_audit() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_prev text;
    v_operator text;
BEGIN
    v_operator := nullif(current_setting('app.audit_operator', true), '');
    v_prev := current_setting('app.company_id', true);
    PERFORM set_config('app.company_id', NEW.id::text, true);
    INSERT INTO core_auditlog
        (company_id, user_id, action, object_type, object_id, changes, created_at)
    VALUES (
        NEW.id, NULL, 'update', 'core.Company', NEW.id::text,
        jsonb_build_object(
            'subdomain', jsonb_build_object('old', OLD.subdomain, 'new', NEW.subdomain),
            'source', CASE WHEN v_operator IS NULL THEN 'sql' ELSE 'command' END,
            'operator', v_operator,
            'db_role', current_user::text
        ),
        now()
    );
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    RETURN NULL;
END;
$$;
CREATE TRIGGER core_company_subdomain_audit AFTER UPDATE OF subdomain ON {TABLE}
    FOR EACH ROW WHEN (OLD.subdomain IS DISTINCT FROM NEW.subdomain)
    EXECUTE FUNCTION core_company_subdomain_audit();
"""

AUDIT_REVERSE = f"""
DROP TRIGGER IF EXISTS core_company_subdomain_audit ON {TABLE};
DROP FUNCTION IF EXISTS core_company_subdomain_audit();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0010_company_subdomain"),
    ]

    operations = [
        migrations.RunSQL(sql=RESERVED_CONFLICT_CHECK, reverse_sql=migrations.RunSQL.noop),
        migrations.RemoveConstraint(
            model_name="company",
            name="company_subdomain_not_reserved",
        ),
        migrations.AlterField(
            model_name="company",
            name="subdomain",
            field=models.CharField(
                max_length=40,
                validators=[apps.core.subdomains.validate_subdomain],
                verbose_name="subdominio",
            ),
        ),
        migrations.AddConstraint(
            model_name="company",
            constraint=models.UniqueConstraint(
                fields=("subdomain",), name="company_subdomain_unique"
            ),
        ),
        migrations.AddConstraint(
            model_name="company",
            constraint=models.CheckConstraint(
                condition=models.Q(("subdomain__in", RESERVED), _negated=True),
                name="company_subdomain_not_reserved",
            ),
        ),
        migrations.RunSQL(sql=AUDIT, reverse_sql=AUDIT_REVERSE),
    ]
