"""Nombre con el que la empresa conoce a cada persona (D-293).

El nombre es de la cuenta y cada uno cambia el suyo. Quien deja una empresa conserva en ella
el que tenía al irse: un cambio posterior ni reescribe su historial ni se le cuenta a esa
empresa. Se deduce del registro interno de accesos (D-268), que anota toda baja y todo cambio
de nombre; de él solo sale el nombre que la empresa ya conocía. Una baja anterior a ese
registro no consta en él: vale el nombre previo al primer cambio anotado.
"""

from django.db.models import Max, Q

from .models import AccessEvent, Membership, User


class MemberNames:
    """Dos consultas; tres si alguien ha dejado la empresa."""

    def __init__(self, company_id: int):
        members = dict(
            Membership.objects.filter(company_id=company_id).values_list("user_id", "is_active")
        )
        self.active = {pk for pk, active in members.items() if active}
        left = dict(
            AccessEvent.objects.filter(object_type="core.Membership", company_id=company_id)
            .filter(Q(action="delete") | Q(changes__is_active=[True, False]))
            .order_by()
            .values_list("user_id")
            .annotate(Max("id"))
        )
        gone = (members.keys() | left.keys()) - self.active
        # Antiguos miembros que han cambiado de nombre después: el que tenían al irse.
        self.former: dict[int, str] = {}
        if gone:
            for user_id, event_id, change in (
                AccessEvent.objects.filter(
                    object_type="core.User",
                    action="update",
                    user_id__in=gone,
                    changes__has_key="full_name",
                )
                .order_by("id")
                .values_list("user_id", "id", "changes__full_name")
            ):
                if event_id > left.get(user_id, 0):
                    self.former.setdefault(user_id, change[0])

    def name(self, user_id: int, current: str) -> str:
        return self.former.get(user_id, current)

    def of(self, user: User) -> str:
        return self.name(user.pk, user.full_name)

    def email(self, user: User) -> str | None:
        """El correo de una persona, solo mientras siga en la empresa."""
        return user.email if user.pk in self.active else None


def member_names(context: dict, company_id: int) -> MemberNames:
    """El mismo para todas las filas de una respuesta (``serializer.context``)."""
    if "member_names" not in context:
        context["member_names"] = MemberNames(company_id)
    return context["member_names"]
