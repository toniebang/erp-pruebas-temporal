from django.apps import AppConfig


class InvoicingConfig(AppConfig):
    name = "apps.invoicing"
    label = "invoicing"
    verbose_name = "Facturación"

    def ready(self):
        from . import checks  # noqa: F401  (registra las comprobaciones del sistema)
