"""Registro inmutable de cambios de usuarios y accesos (D-268, apps.core.access_log).

- ``core_accessevent``: append-only. La aplicación solo puede leerla: las filas las escribe
  el trigger, que es SECURITY DEFINER (rol dueño), así que con el rol de la aplicación no se
  pueden evitar, cambiar ni borrar (el origen y la persona son declarados).
- Triggers en ``core_user`` y ``core_membership`` para cualquier vía de escritura.

Tabla nueva y vacía: los cambios anteriores no se reconstruyen. Reversible: deshacerla borra
el registro.
"""

from django.db import migrations, models

from apps.core.rls import FUNCTION_SEARCH_PATH, make_append_only, revoke_from_app_role

USER_COLUMNS = ("email", "full_name", "password", "is_active", "is_staff", "is_superuser")
MEMBERSHIP_COLUMNS = (
    "user_id",
    "company_id",
    "role",
    "is_active",
    "can_view_dashboard",
    "can_manage_payroll",
)

FUNCTION = f"""
CREATE FUNCTION core_access_audit() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_old jsonb := '{{}}';
    v_new jsonb := '{{}}';
    v_row jsonb;
    v_changes jsonb := '{{}}';
    v_column text;
    v_source text := coalesce(nullif(current_setting('app.access_source', true), ''), 'sql');
    v_is_user boolean := TG_TABLE_NAME = 'core_user';
    v_audited text := coalesce(current_setting('app.access_audited', true), '');
    v_type text;
    v_prev text;
    v_company bigint;
BEGIN
    IF TG_OP <> 'INSERT' THEN v_old := to_jsonb(OLD); END IF;
    IF TG_OP <> 'DELETE' THEN v_new := to_jsonb(NEW); END IF;
    v_row := CASE WHEN TG_OP = 'DELETE' THEN v_old ELSE v_new END;
    v_type := CASE WHEN v_is_user THEN 'core.User' ELSE 'core.Membership' END;

    FOREACH v_column IN ARRAY TG_ARGV LOOP
        CONTINUE WHEN TG_OP = 'UPDATE' AND v_old -> v_column = v_new -> v_column;
        IF v_column = 'password' THEN
            -- Nunca la huella: solo que ha cambiado.
            CONTINUE WHEN TG_OP <> 'UPDATE';
            v_changes := v_changes || jsonb_build_object('password', 'changed');
        ELSIF TG_OP = 'UPDATE' THEN
            v_changes := v_changes || jsonb_build_object(
                v_column, jsonb_build_array(v_old -> v_column, v_new -> v_column));
        ELSE
            v_changes := v_changes || jsonb_build_object(v_column, v_row -> v_column);
        END IF;
    END LOOP;
    IF v_changes = '{{}}' THEN RETURN NULL; END IF;

    INSERT INTO core_accessevent
        (created_at, object_type, object_id, action, user_id, company_id, changes, source,
         actor_id, db_role)
    VALUES (
        now(), v_type, (v_row ->> 'id')::bigint, lower(TG_OP),
        (v_row ->> CASE WHEN v_is_user THEN 'id' ELSE 'user_id' END)::bigint,
        (v_row ->> 'company_id')::bigint, v_changes, v_source,
        nullif(current_setting('app.access_actor', true), '')::bigint, session_user
    );

    -- La empresa: lo que no haya auditado ya un servicio y no sea interno de OhadaERP.
    IF v_audited = 'all' THEN RETURN NULL; END IF;
    v_changes := v_changes - 'is_staff' - 'is_superuser';
    IF v_changes = '{{}}' THEN RETURN NULL; END IF;
    v_changes := v_changes || jsonb_build_object('source', v_source);
    IF NOT v_is_user THEN
        v_changes := jsonb_build_object(
            'user', coalesce(v_changes -> 'user_id', v_row -> 'user_id')) || v_changes
            - 'user_id' - 'company_id';
    END IF;
    v_prev := current_setting('app.company_id', true);
    FOR v_company IN
        SELECT (v_row ->> 'company_id')::bigint WHERE NOT v_is_user
        UNION
        -- Mover una membresía de empresa: también la que la pierde.
        SELECT (v_old ->> 'company_id')::bigint WHERE NOT v_is_user AND TG_OP = 'UPDATE'
        UNION
        SELECT m.company_id FROM core_membership m
        WHERE v_is_user AND m.user_id = (v_row ->> 'id')::bigint AND m.is_active
    LOOP
        CONTINUE WHEN v_company::text = v_audited;
        PERFORM set_config('app.company_id', v_company::text, true);
        INSERT INTO core_auditlog
            (company_id, user_id, action, object_type, object_id, changes, created_at)
        VALUES (
            v_company, NULL,
            CASE TG_OP WHEN 'INSERT' THEN 'create' WHEN 'DELETE' THEN 'delete' ELSE 'update' END,
            v_type, v_row ->> 'id', v_changes, now()
        );
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    RETURN NULL;
END;
$$;
REVOKE EXECUTE ON FUNCTION core_access_audit() FROM PUBLIC;
"""


def _triggers(table: str, columns: tuple[str, ...]) -> str:
    # UPDATE OF: el último acceso y la última actividad se escriben a menudo y no cuentan.
    listed = ", ".join(columns)
    args = ", ".join(f"'{c}'" for c in columns)
    return (
        f"CREATE TRIGGER {table}_access_audit AFTER INSERT OR DELETE OR UPDATE OF {listed} "
        f"ON {table} FOR EACH ROW EXECUTE FUNCTION core_access_audit({args});"
    )


class Migration(migrations.Migration):
    dependencies = [("core", "0022_two_factor")]

    operations = [
        migrations.CreateModel(
            name="AccessEvent",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("created_at", models.DateTimeField(verbose_name="fecha")),
                ("object_type", models.CharField(max_length=100, verbose_name="tipo de objeto")),
                ("object_id", models.BigIntegerField(verbose_name="id del objeto")),
                ("action", models.CharField(max_length=20, verbose_name="acción")),
                ("user_id", models.BigIntegerField(db_index=True, verbose_name="usuario")),
                ("company_id", models.BigIntegerField(null=True, verbose_name="empresa")),
                ("changes", models.JSONField(verbose_name="cambios")),
                ("source", models.CharField(max_length=20, verbose_name="origen")),
                ("actor_id", models.BigIntegerField(null=True, verbose_name="hecho por")),
                ("db_role", models.CharField(max_length=63, verbose_name="rol de la base")),
            ],
            options={
                "verbose_name": "cambio de acceso",
                "verbose_name_plural": "cambios de acceso",
                "ordering": ["-id"],
            },
        ),
        *make_append_only("core_accessevent"),
        revoke_from_app_role("core_accessevent", "INSERT"),
        migrations.RunSQL(FUNCTION, "DROP FUNCTION IF EXISTS core_access_audit();"),
        migrations.RunSQL(
            _triggers("core_user", USER_COLUMNS),
            "DROP TRIGGER IF EXISTS core_user_access_audit ON core_user;",
        ),
        migrations.RunSQL(
            _triggers("core_membership", MEMBERSHIP_COLUMNS),
            "DROP TRIGGER IF EXISTS core_membership_access_audit ON core_membership;",
        ),
    ]
