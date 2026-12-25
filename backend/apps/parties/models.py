"""Terceros: clientes, proveedores y demás personas o entidades con las que opera una
empresa (función 5).

Contabilidad auxiliar (decisión del usuario, práctica SYSCOHADA POR VERIFICAR): los
asientos van a cuentas colectivas (401, 411...) y cada línea de asiento lleva el tercero
(``JournalEntryLine.party``); no hay una subcuenta por tercero. Los saldos y mayores por
tercero se calculan desde las líneas (``apps.accounting.reports``).

Garantías en la base (migración parties 0001), además de en los servicios:
- RLS forzada por empresa.
- Sin DELETE ni TRUNCATE para la aplicación, y un trigger que rechaza el borrado a
  cualquier rol: los terceros no se borran, se desactivan.
- La aplicación solo puede hacer UPDATE de los campos editables; ``company``, ``id``,
  ``created_at`` y ``created_by`` no cambian (permisos de columna y trigger).
- Código y NIF únicos por empresa cuando no están vacíos.
"""

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.core.models import TenantModel, User
from apps.core.text import CONTROL_CHARS_DB_REGEX, NON_BLANK_DB_REGEX

# Código corto elegido por el usuario (CLI001, PROV-07...): 1 a 20 caracteres ASCII,
# letras mayúsculas, dígitos y . _ / -, empezando por letra o dígito. Opcional.
PARTY_CODE_REGEX = r"^[A-Z0-9][A-Z0-9._/-]{0,19}$"
PARTY_CODE_MAX_LENGTH = 20
# NIF u otro identificador fiscal: SIN validación de formato (el formato del NIF de Guinea
# Ecuatorial está cambiando, Decreto 139/2026, POR VERIFICAR; ver
# docs/normativa/terceros-identificacion-ge.md, N3-N5). Solo se normaliza: sin espacios y
# en mayúsculas. Se limita a caracteres ASCII visibles (de "!" a "~"): así mayúsculas y
# unicidad no dependen del locale ni de reglas Unicode (``"ß".upper() == "SS"``). Que un
# identificador fiscal real pueda llevar caracteres no ASCII: POR VERIFICAR (no consta).
TAX_ID_REGEX = r"^[!-~]{1,50}$"
TAX_ID_MAX_LENGTH = 50
# Plazo de pago por defecto (función 6a, decisión del usuario): días desde la fecha de
# emisión de la factura hasta su vencimiento. Opcional. El tope es técnico (evita errores
# de tecleo), no una norma: plazos legales máximos de pago, POR VERIFICAR.
PAYMENT_TERM_MAX_DAYS = 999
COUNTRY_REGEX = r"^[A-Z]{2}$"
# Caracteres prohibidos en el código ANIF (Postgres): los mismos que rechaza el servicio.
ANIF_CODE_FORBIDDEN_DB_REGEX = CONTROL_CHARS_DB_REGEX
DEFAULT_COUNTRY = "GQ"


class PartyKind(models.TextChoices):
    """Tipo de persona. La investigación normativa menciona también las entidades sin
    personalidad jurídica (``N4``): de momento van como ``company`` (POR VERIFICAR si
    hace falta distinguirlas, p. ej. para las retenciones de la función 7)."""

    COMPANY = "company", _("Persona jurídica")
    INDIVIDUAL = "individual", _("Persona física")


class Party(TenantModel):
    """Tercero de una empresa: cliente, proveedor, ambos o ninguno de los dos.

    ``is_customer`` e ``is_supplier`` son marcas de uso (filtros de listas e informes),
    no restricciones: un tercero puede no ser ni cliente ni proveedor (personal, socios,
    administraciones públicas...), porque las cuentas que exigen tercero no son solo las
    de clientes y proveedores.

    No incluye todavía los atributos fiscales que dependen de las retenciones (residencia
    fiscal, régimen, situación de IVA, sujeto a retención): son de la función 7 (ver
    docs/normativa/terceros-identificacion-ge.md, sección 5, todo POR VERIFICAR).
    Tampoco guarda el NIF anterior: los cambios de NIF quedan en la auditoría.
    """

    code = models.CharField(_("código"), max_length=PARTY_CODE_MAX_LENGTH, blank=True, default="")
    name = models.CharField(_("razón social o nombre"), max_length=200)
    trade_name = models.CharField(_("nombre comercial"), max_length=200, blank=True, default="")
    kind = models.CharField(_("tipo de persona"), max_length=10, choices=PartyKind.choices)
    is_customer = models.BooleanField(_("cliente"), default=False)
    is_supplier = models.BooleanField(_("proveedor"), default=False)
    tax_id = models.CharField(
        _("NIF o identificación fiscal"), max_length=TAX_ID_MAX_LENGTH, blank=True, default=""
    )
    country = models.CharField(_("país (ISO 3166-1)"), max_length=2, default=DEFAULT_COUNTRY)
    legal_form = models.CharField(_("forma jurídica"), max_length=100, blank=True, default="")
    # Número del Registro Mercantil / RCCM: texto libre (formato antiguo y nuevo OHADA,
    # POR VERIFICAR en Guinea Ecuatorial, R4-R5).
    trade_register_number = models.CharField(
        _("número RCCM / Registro Mercantil"), max_length=50, blank=True, default=""
    )
    # Código de la Agencia Nacional de Investigación Financiera (ANIF): registro
    # administrativo contra el blanqueo de capitales, distinto del NIF de la DGI (respuesta
    # del contador local, P27, 15-12-2026). Texto libre: su formato está POR VERIFICAR.
    anif_code = models.CharField(
        _("código ANIF"), max_length=50, blank=True, default="", db_default=""
    )
    address = models.CharField(_("dirección"), max_length=255, blank=True, default="")
    city = models.CharField(_("ciudad"), max_length=100, blank=True, default="")
    email = models.EmailField(_("email"), max_length=254, blank=True, default="")
    phone = models.CharField(_("teléfono"), max_length=30, blank=True, default="")
    notes = models.CharField(_("notas"), max_length=500, blank=True, default="")
    # Plazo de pago por defecto en días (función 6a): la factura calcula su vencimiento
    # como fecha de emisión + plazo si no se indica otro. NULL = sin plazo definido.
    payment_term_days = models.PositiveSmallIntegerField(
        _("plazo de pago (días)"), null=True, blank=True
    )
    # Plazo de pago como PROVEEDOR en días (función 6b, decisión del usuario): la factura
    # de compra calcula su vencimiento como fecha de la factura del proveedor + plazo si
    # no se indica otro. NULL = sin plazo (contado). ``payment_term_days`` es el plazo
    # como cliente (facturas de venta).
    supplier_payment_term_days = models.PositiveSmallIntegerField(
        _("plazo de pago como proveedor (días)"), null=True, blank=True
    )
    is_active = models.BooleanField(_("activo"), default=True)
    created_at = models.DateTimeField(_("creado"), auto_now_add=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")

    class Meta:
        verbose_name = _("tercero")
        verbose_name_plural = _("terceros")
        ordering = ["name", "id"]
        constraints = [
            # Destino de las claves foráneas compuestas (company_id, id).
            models.UniqueConstraint(fields=["company", "id"], name="party_unique_company_id"),
            models.UniqueConstraint(
                fields=["company", "code"], condition=~Q(code=""), name="party_unique_code"
            ),
            models.UniqueConstraint(
                fields=["company", "tax_id"], condition=~Q(tax_id=""), name="party_unique_tax_id"
            ),
            models.CheckConstraint(
                condition=Q(code="") | Q(code__regex=PARTY_CODE_REGEX), name="party_code_format"
            ),
            models.CheckConstraint(
                condition=Q(name__regex=NON_BLANK_DB_REGEX), name="party_name_not_blank"
            ),
            models.CheckConstraint(condition=Q(kind__in=PartyKind.values), name="party_kind_valid"),
            # Normalizado: ASCII visible (sin espacios) y sin minúsculas.
            models.CheckConstraint(
                condition=Q(tax_id="")
                | (Q(tax_id__regex=TAX_ID_REGEX) & ~Q(tax_id__regex="[a-z]")),
                name="party_tax_id_normalized",
            ),
            models.CheckConstraint(
                condition=Q(country__regex=COUNTRY_REGEX), name="party_country_format"
            ),
            # Sin caracteres de control también por SQL directo (el servicio ya los rechaza).
            models.CheckConstraint(
                condition=~Q(anif_code__regex=ANIF_CODE_FORBIDDEN_DB_REGEX),
                name="party_anif_code_no_control",
            ),
            models.CheckConstraint(
                condition=Q(payment_term_days__isnull=True)
                | Q(payment_term_days__gte=0, payment_term_days__lte=PAYMENT_TERM_MAX_DAYS),
                name="party_payment_term_range",
            ),
            models.CheckConstraint(
                condition=Q(supplier_payment_term_days__isnull=True)
                | Q(
                    supplier_payment_term_days__gte=0,
                    supplier_payment_term_days__lte=PAYMENT_TERM_MAX_DAYS,
                ),
                name="party_supplier_payment_term_range",
            ),
        ]
        indexes = [
            models.Index(fields=["company", "name"], name="party_company_name"),
        ]

    def __str__(self) -> str:
        return f"{self.code} {self.name}" if self.code else self.name
