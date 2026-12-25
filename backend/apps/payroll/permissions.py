from apps.core.exceptions import NotAuthorizedError
from apps.core.models import Role
from apps.core.permissions import require_company_role

PAYROLL_ROLES = (Role.ADMIN, Role.HR)


def require_payroll(user):
    member = require_company_role(user, Role.values)
    if member.role not in PAYROLL_ROLES and not member.can_manage_payroll:
        raise NotAuthorizedError("Sin acceso a nóminas.")
    return member
