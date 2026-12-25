from django.apps import AppConfig


class AccountingConfig(AppConfig):
    name = "apps.accounting"
    label = "accounting"
    verbose_name = "Contabilidad"

    def ready(self):
        from . import signals  # noqa: F401  (registra las señales)
