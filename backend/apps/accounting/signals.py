"""Señales de contabilidad.

Toda empresa nueva nace con el diario "OD" (Operaciones diversas), venga de donde venga
(comando ``create_company``, admin u otra vía futura): sin diario no se puede
contabilizar. Las empresas que ya existían lo reciben en la migración 0011.
"""

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.core.models import Company

from . import services


@receiver(post_save, sender=Company, dispatch_uid="accounting_default_journal")
def create_default_journal_for_new_company(sender, instance, created, raw=False, **kwargs):
    # raw: loaddata (fixtures), sin efectos secundarios: el volcado ya trae sus diarios.
    if created and not raw:
        # Misma transacción que la creación de la empresa si la hay; si no (autocommit),
        # al menos el diario y su auditoría van juntos.
        with transaction.atomic():
            services._create_default_journal(instance)
