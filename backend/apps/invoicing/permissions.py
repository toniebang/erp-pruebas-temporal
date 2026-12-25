"""Roles permitidos por operación de facturación (función 6a, decisión del usuario).

Única tabla de roles: la usan los servicios (``require_company_role``) y las vistas
(``action_roles``).
"""

from apps.core.models import Role

READ_ROLES = (Role.ADMIN, Role.ACCOUNTANT, Role.VIEWER)
# Crear, editar y borrar borradores, y emitir: administrador y contador (como los
# terceros, D-060). Emitir contabiliza un asiento: coincide con
# ``apps.accounting.permissions.POST_ENTRY_ROLES``.
MANAGE_INVOICE_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
ISSUE_INVOICE_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
# Datos fiscales y mercantiles de la empresa (emisor): solo el administrador (decisión del
# usuario). Configuración de facturación (diario de ventas y cuentas por defecto):
# administrador y contador (decisión del usuario). Ambos los consultan todos los roles.
MANAGE_FISCAL_PROFILE_ROLES = (Role.ADMIN,)
MANAGE_INVOICING_SETTINGS_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
# Ven la dirección del cliente en la copia fija de la factura (D-065 aplicado a la
# factura, confirmado por el usuario). El lector recibe la factura sin ella.
VIEW_CUSTOMER_ADDRESS_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
# Ven las observaciones (``notes``) de la factura, que son internas (decisión del
# usuario). Los emails de usuarios internos (quién creó, emitió o cambió la
# configuración) siguen la tabla común ``apps.core.permissions.
# VIEW_INTERNAL_USER_EMAIL_ROLES``. El lector no recibe ni unas ni otros.
VIEW_INTERNAL_DATA_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
# Libro registro de facturas emitidas: todos los roles, como los informes contables. El
# servicio del libro comprueba ESTA tabla (no la de los informes contables).
REPORT_ROLES = READ_ROLES

# ---------------------------------------------------------- facturas de compra (6b)
# Como en ventas (decisión del usuario para la 6b): administrador y contador crean,
# editan y borran borradores y registran (registrar contabiliza un asiento, como
# ``POST_ENTRY_ROLES``); el lector solo consulta.
MANAGE_PURCHASE_INVOICE_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
REGISTER_PURCHASE_INVOICE_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
# Configuración de compras: administrador y contador (como D-081).
MANAGE_PURCHASING_SETTINGS_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
# Dirección del proveedor en la factura (D-065/D-079) y observaciones (D-087): no para el
# lector. Los emails de usuarios internos siguen la tabla común (D-093).
VIEW_SUPPLIER_ADDRESS_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
# Libro registro de facturas recibidas: todos los roles.
PURCHASE_REPORT_ROLES = READ_ROLES
