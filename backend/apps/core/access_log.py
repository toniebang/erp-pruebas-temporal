"""Registro de cambios de usuarios y accesos (D-268).

El trigger ``core_access_audit`` (migración core 0023) anota en ``core_accessevent`` TODO
cambio de una cuenta (email, nombre, contraseña, activa, permisos internos) o de una
membresía (rol, activa, dashboard, nóminas), venga de la aplicación, del admin de Django, de
un comando o de SQL directo. La contraseña nunca se copia: solo consta que cambió.

Si el cambio no lo ha auditado ya un servicio, el trigger lo añade además a la auditoría de
cada empresa afectada, sin los permisos internos de OhadaERP (``is_staff``,
``is_superuser``) ni la persona del equipo que lo hizo: solo su origen (``source``).

Los servicios que escriben su propio registro en ``AuditLog`` envuelven la escritura con
``access_change(..., audited=...)`` para que la empresa no lo vea repetido: con la empresa
que ya tiene su fila si el cambio afecta a varias (la contraseña es la misma en todas), o
``True`` si no hay que avisar a ninguna más. Olvidarlo no pierde nada: sale dos veces.

El origen y la persona son los que declara quien escribe: con SQL y la cuenta de la
aplicación se pueden poner otros. La fecha, los valores y ``db_role`` los pone la base.
``sql`` significa «vía no identificada» (también ``changepassword`` de Django).
"""

from contextlib import contextmanager

from django.db import connection, transaction

SOURCE_SETTING = "app.access_source"
ACTOR_SETTING = "app.access_actor"
AUDITED_SETTING = "app.access_audited"
_SETTINGS = (SOURCE_SETTING, ACTOR_SETTING, AUDITED_SETTING)


def _set(values) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT " + ", ".join(["set_config(%s, %s, true)"] * len(_SETTINGS)),
            [item for pair in zip(_SETTINGS, values, strict=True) for item in pair],
        )


@contextmanager
def access_change(source: str, *, actor=None, audited=False):
    """Dice al trigger quién cambia y por dónde.

    ``audited``: empresa en cuya auditoría ya lo registra quien llama, o ``True`` para no
    avisar a ninguna. Los valores solo viven en la transacción; si algo falla, los deshace
    el punto de guardado.
    """
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT " + ", ".join(["current_setting(%s, true)"] * len(_SETTINGS)),
                list(_SETTINGS),
            )
            previous = cursor.fetchone()
        silenced = "all" if audited is True else str(audited.pk) if audited else ""
        _set((source, str(actor.pk) if actor is not None else "", silenced))
        yield
        _set([value or "" for value in previous])
