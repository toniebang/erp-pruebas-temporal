"""Empresa activa: contexto en Python + variable de sesión de Postgres para la RLS.

Hay dos barreras de aislamiento:
1. En Python, ``TenantManager`` filtra por la empresa activa y falla si no hay ninguna.
2. En Postgres, las políticas RLS leen ``app.company_id`` y ocultan o rechazan
   cualquier fila de otra empresa, aunque el código olvide filtrar.

Límite conocido: ``app.company_id`` es una variable de sesión que cualquier SQL del rol
de la aplicación puede cambiar. La RLS protege de un filtro olvidado, no de una
inyección SQL; contra eso, nada de SQL crudo con datos del usuario sin parámetros.

Las tareas en segundo plano y los callbacks ``on_commit`` no heredan la empresa:
deben recibir ``company_id`` y abrir su propio ``company_context``.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import TYPE_CHECKING

from django.db import connection, transaction

if TYPE_CHECKING:
    from .models import Company

DB_SETTING = "app.company_id"

_current_company_id: ContextVar[int | None] = ContextVar("current_company_id", default=None)


class NoActiveCompanyError(RuntimeError):
    """Se intentó acceder a datos de negocio sin empresa activa."""


def get_current_company_id() -> int | None:
    return _current_company_id.get()


def require_current_company_id() -> int:
    company_id = _current_company_id.get()
    if company_id is None:
        raise NoActiveCompanyError("No hay empresa activa: usa company_context().")
    return company_id


def _set_db_company(company_id: int | None) -> None:
    value = "" if company_id is None else str(int(company_id))
    with connection.cursor() as cursor:
        # is_local = true: el valor desaparece al terminar la transacción.
        cursor.execute("SELECT set_config(%s, %s, true)", [DB_SETTING, value])


def _get_db_company() -> str:
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting(%s, true)", [DB_SETTING])
        return cursor.fetchone()[0] or ""


def _activate(company: Company | int) -> Token:
    """Fija la empresa en Python y en Postgres. Privado: usa ``company_context``."""
    if not connection.in_atomic_block:
        raise RuntimeError("La empresa activa solo puede fijarse dentro de una transacción.")
    company_id = company if isinstance(company, int) else company.pk
    _set_db_company(company_id)
    return _current_company_id.set(company_id)


@contextmanager
def company_context(company: Company | int):
    """Única forma pública de activar una empresa: ejecuta el bloque con esa empresa
    activa, dentro de su propia transacción o savepoint.

    Al salir restaura la empresa anterior también en Postgres, para que no se filtre
    al resto de una transacción más amplia.
    """
    previous = _current_company_id.get()
    with transaction.atomic():
        if previous is not None and _get_db_company() != str(previous):
            # Contexto residual (p. ej. de otra transacción ya cerrada): no lo heredamos.
            raise RuntimeError("Empresa activa residual en este hilo; no se puede anidar.")
        token = _activate(company)
        try:
            yield
        except BaseException:
            # El rollback del savepoint/transacción ya revierte el ajuste en Postgres.
            _current_company_id.reset(token)
            raise
        else:
            try:
                _set_db_company(previous)
            finally:
                # Siempre: si la base falla aquí (transacción rota), el hilo no debe
                # quedarse con una empresa residual.
                _current_company_id.reset(token)
