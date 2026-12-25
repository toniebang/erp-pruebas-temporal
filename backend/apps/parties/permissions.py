"""Roles permitidos por operación sobre terceros (decisión del usuario).

Única tabla de roles: la usan los servicios (``require_company_role``) y las vistas
(``action_roles``).
"""

from apps.core.models import Role

READ_ROLES = (Role.ADMIN, Role.ACCOUNTANT, Role.VIEWER)
# Crear, editar, activar y desactivar terceros: administrador y contador. Nunca se borran.
MANAGE_PARTY_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
# Ven los datos de contacto (email, teléfono, dirección y notas) en la API: D-065. El
# lector recibe la ficha sin ellos (``PartyPublicSerializer``).
VIEW_CONTACT_ROLES = (Role.ADMIN, Role.ACCOUNTANT)
