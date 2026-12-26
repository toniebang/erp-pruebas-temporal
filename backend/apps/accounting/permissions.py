"""Roles permitidos por operación de contabilidad.

Única tabla de roles: la usan los servicios (``require_company_role``) y las vistas
(``action_roles``), para que la API y el dominio no puedan divergir.
"""

from apps.core.models import Role

READ_ROLES = (Role.ADMIN, Role.ACCOUNTANT, Role.VIEWER)
CREATE_ACCOUNT_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
# Renombrar: contador solo si la cuenta no tiene movimientos (lo comprueba el servicio);
# con movimientos, solo admin (decisión del usuario).
RENAME_ACCOUNT_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
RENAME_ACCOUNT_WITH_ENTRIES_ROLES = (Role.ADMIN,)
SET_ACCOUNT_ACTIVE_ROLES = (Role.ADMIN,)  # activar y desactivar
# Marcar si una cuenta admite movimientos o solo agrupa (decisión del usuario: solo admin).
SET_ACCOUNT_POSTING_ROLES = (Role.ADMIN,)
# Marcar si una cuenta exige tercero en sus líneas (función 5, decisión del usuario: solo
# admin; también crear una cuenta que lo exige).
SET_ACCOUNT_PARTY_ROLES = (Role.ADMIN,)
POST_ENTRY_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
REVERSE_ENTRY_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
CHANGE_BASE_CURRENCY_ROLES = (Role.ADMIN,)
# Diarios: crear, renombrar, activar y desactivar (decisión del usuario: solo admin).
MANAGE_JOURNAL_ROLES = (Role.ADMIN,)
# Cargar la plantilla del plan de cuentas (decisión del usuario: solo admin).
LOAD_CHART_TEMPLATE_ROLES = (Role.ADMIN,)
# Informes de solo lectura (libro diario, centralización, mayor, balance de comprobación;
# desde la función 5 también el mayor y el balance auxiliares por tercero): todos los
# roles (decisión del usuario).
REPORT_ROLES = READ_ROLES
# Ejercicios y periodos (función 4a, decisión del usuario): solo el administrador crea
# ejercicios y bloquea, desbloquea o cierra periodos; todos los roles los consultan.
MANAGE_FISCAL_YEAR_ROLES = (Role.ADMIN,)
CHANGE_PERIOD_STATUS_ROLES = (Role.ADMIN,)
# Notas a los estados financieros (función 9.5): el contador redacta; la declaración de
# conformidad con el SYSCOHADA la hace un administrador, en nombre de la empresa.
WRITE_NOTES_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
DECLARE_NOTES_ROLES = (Role.ADMIN,)
