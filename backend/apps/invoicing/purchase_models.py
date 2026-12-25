"""Facturas de compra (función 6b): facturas recibidas de proveedores y configuración de
compras de la empresa. Se importan desde ``apps.invoicing.models`` (misma app y mismas
migraciones que la facturación de venta).

AVISO NORMATIVO: como en la 6a (D-069, D-083), las facturas de compra de la 6b NO llevan
IVA soportado (llega con la función 7). La línea queda preparada para añadirle el tipo y
la cuota; ``total`` es hoy la suma de las bases. Cada registro devuelve un aviso fijo
(``VAT_NOT_REGISTERED_WARNING`` en ``purchase_services``).

Ciclo de vida (decisión del usuario):
- Borrador (``draft``): sin número interno; se edita y se borra libremente (borrado
  auditado con el contenido completo, como D-088).
- Registrada (``registered``): recibe el número de registro interno correlativo
  ``FC-AAAA-NNNNNN`` (sin huecos, por empresa y ejercicio, año del inicio del ejercicio
  como D-070/D-080), genera su asiento y queda inmutable. Se corregirá con la 6c; su
  asiento no se revierte con ``reverse_entry`` (como D-082).

Numeración doble (decisión del usuario):
- ``supplier_invoice_number``: el número que puso el proveedor (obligatorio). Es el
  justificante del asiento.
- ``number``: número de registro interno ``FC-AAAA-NNNNNN``, asignado al registrar.
- El número del proveedor no se repite para el mismo proveedor entre facturas
  REGISTRADAS, comparado en forma normalizada (``normalize_supplier_invoice_number``):
  índice único parcial en la base. En borrador solo se avisa.

Garantías en la base (migraciones invoicing 0004 y 0005), además de en los servicios:
RLS forzada, claves foráneas compuestas, registrada inmutable (factura y líneas),
numeración sin huecos, total = suma de las líneas = asiento = base sin IVA de la factura
del proveedor, proveedor activo y marcado como proveedor, copia fija del proveedor igual a su
ficha, número del proveedor normalizado calculado por la base, cuentas de gasto por la
regla de compras, cuenta de proveedores de la 40 (salvo 402/408/409), quien crea y quien
registra son administradores o contadores, moneda base.
"""

import re
import unicodedata
import uuid

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from apps.accounting.models import AMOUNT_DECIMALS, AMOUNT_DIGITS, ZERO
from apps.core.files import MAX_FILE_BYTES
from apps.core.models import Currency, TenantModel, User
from apps.core.text import NON_BLANK_DB_REGEX

# Serie de registro de facturas recibidas: una por empresa y ejercicio, como la de venta
# (D-070); el año es el del INICIO del ejercicio (D-080). Formato POR VERIFICAR (FA10).
PURCHASE_NUMBER_PREFIX = "FC"
PURCHASE_NUMBER_REGEX = r"^FC-[0-9]{4}-[0-9]{6,}$"
# Mismas protecciones técnicas que la venta (no son norma).
MAX_PURCHASE_INVOICE_LINES = 200
SUPPLIER_NUMBER_MAX_LENGTH = 60
# Forma normalizada: solo A-Z, 0-9 y letras o cifras no ASCII (ver la función). La base
# lo exige: ninguna letra ASCII minúscula, ningún espacio ni signo ASCII.
SUPPLIER_NUMBER_NORMALIZED_DB_REGEX = r"^[^\x01-\x2F\x3A-\x40\x5B-\x7F]+$"

# Cuentas admitidas (decisiones del usuario; TODO el plan SYSCOHADA revisado POR VERIFICAR
# con un contador local; nombres de la plantilla ``syscohada_2017.json``):
# - Proveedores: la cuenta colectiva debe empezar por 40 ("Proveedores y cuentas
#   relacionadas"), con tercero obligatorio (análogo a D-085 con la 41), SALVO 402
#   (proveedores, efectos a pagar), 408 (proveedores, facturas no recibidas) y 409
#   (proveedores deudores: anticipos) y sus subcuentas (decisión del usuario, POR
#   VERIFICAR con el plan SYSCOHADA). Además activa, que admite movimientos y sin
#   subcuentas.
# - Gastos de una línea (clase 6), por defecto: 60 (compras), 61 (transportes), 62 y 63
#   (servicios exteriores). Prudencia: fuera de la regla por defecto 64 (impuestos y
#   tasas), 65 (otros gastos), 66 (personal) y 67 (financieros), que no suelen venir en
#   una factura de proveedor; el administrador o el contador pueden admitirlos con un
#   prefijo adicional (``extra_expense_prefixes``, como D-084/D-092).
# - Excluidas SIEMPRE, aunque un prefijo las cubra (decisión del usuario):
#   603 (variaciones de existencias: no es una compra), 609 (rebajas obtenidas en el plan
#   francés), las rebajas, descuentos y bonificaciones obtenidos de cada cuenta de compras
#   del SYSCOHADA con el patrón 60x9 (6019, 6029, ..., 6089, y sus subcuentas), 619
#   (rebajas obtenidas en transportes), 68 (dotaciones a las amortizaciones) y 69
#   (dotaciones a las provisiones y deterioros). El impuesto
#   sobre beneficios es de la clase 8 en el SYSCOHADA (89), fuera de la clase 6.
#   La 619 está en la ficha oficial de la cuenta 61 (p. 445). El plan no tiene 629 ni 639:
#   en 62 y 63 las rebajas se abonan en la propia cuenta (docs/normativa/base-ohada.md).
# - Sin clase 2 (el inmovilizado espera a la función 11).
# - Prefijo adicional: de la clase 6, de 2 a 10 cifras (no "6"), sin empezar por un
#   prefijo excluido.
# Lo mismo exige la base (``invoicing_expense_code_allowed``,
# ``invoicing_payable_code_allowed`` e ``invoicing_purchasing_settings_rules``).
PAYABLE_ACCOUNT_PREFIX = "40"
EXCLUDED_PAYABLE_PREFIXES = ("402", "408", "409")
EXPENSE_CLASS_PREFIX = "6"
DEFAULT_EXPENSE_PREFIXES = ("60", "61", "62", "63")
EXCLUDED_EXPENSE_PREFIXES = ("603", "609", "619", "68", "69")
# Rebajas obtenidas por cuenta de compras: 60x9 (x = una cifra) y sus subcuentas.
EXCLUDED_EXPENSE_PATTERN = "60x9"
EXCLUDED_EXPENSE_REGEX = re.compile(r"60[0-9]9")
EXPENSE_PREFIX_REGEX = r"^6[0-9]{1,9}$"
EXPENSE_PREFIX_MAX_LENGTH = 10
MAX_EXTRA_EXPENSE_PREFIXES = 20


def payable_account_allowed(code: str) -> bool:
    """¿Sirve ``code`` como cuenta de proveedores? (ver arriba)."""
    return code.startswith(PAYABLE_ACCOUNT_PREFIX) and not code.startswith(
        EXCLUDED_PAYABLE_PREFIXES
    )


def payable_rule_text() -> str:
    return (
        f"{PAYABLE_ACCOUNT_PREFIX} (salvo "
        + ", ".join(EXCLUDED_PAYABLE_PREFIXES)
        + " y sus subcuentas)"
    )


def expense_code_excluded(code: str) -> bool:
    """Cuentas (o prefijos) de la clase 6 que nunca se admiten en una compra."""
    return code.startswith(EXCLUDED_EXPENSE_PREFIXES) or bool(EXCLUDED_EXPENSE_REGEX.match(code))


def expense_account_allowed(code: str, extra_prefixes) -> bool:
    """¿Admite una línea de factura de compra la cuenta de gasto ``code``? (ver arriba)."""
    if expense_code_excluded(code):
        return False
    if code.startswith(DEFAULT_EXPENSE_PREFIXES):
        return True
    return any(code.startswith(prefix) for prefix in extra_prefixes or ())


def expense_prefix_problem(prefix) -> str | None:
    """Por qué no vale ``prefix`` como prefijo adicional de gastos (None si vale)."""
    if not isinstance(prefix, str) or not re.fullmatch(EXPENSE_PREFIX_REGEX, prefix):
        return (
            f"debe ser de la clase {EXPENSE_CLASS_PREFIX}, solo dígitos y de 2 a "
            f"{EXPENSE_PREFIX_MAX_LENGTH} cifras"
        )
    if expense_code_excluded(prefix):
        return "no puede empezar por " + _excluded_text()
    return None


def _excluded_text() -> str:
    return ", ".join((*EXCLUDED_EXPENSE_PREFIXES, EXCLUDED_EXPENSE_PATTERN))


def expense_rule_text(extra_prefixes) -> str:
    """Texto de la regla para los mensajes de error."""
    text = ", ".join(DEFAULT_EXPENSE_PREFIXES)
    if extra_prefixes:
        text += ", " + ", ".join(extra_prefixes)
    return text + " (salvo " + _excluded_text() + ")"


def normalize_supplier_invoice_number(value: str) -> str:
    """Forma de comparación del número de factura del proveedor (decisión del usuario):

    1. NFKC (caracteres de ancho completo, ligaduras, superíndices... a su forma común);
    2. plegado de mayúsculas y minúsculas (``str.casefold``: "ß", "ẞ" y "SS" son lo
       mismo; "ς" y "σ" también), después mayúsculas (``str.upper``) y otra vez NFKC;
    3. las cifras decimales de cualquier escritura (categoría Nd: arábigo-índicas,
       devanagari...) pasan a sus cifras ASCII (``unicodedata.decimal``): "F-١" = "F-1";
    4. se conservan SOLO las letras (categorías L*) y las cifras: guiones, barras,
       puntos, espacios, signos, marcas combinantes que no se componen y otros
       caracteres numéricos que no son cifras (números romanos o fracciones que NFKC no
       descompone, categorías Nl/No) desaparecen.

    Así "fv-2026/001", "FV 2026 001" y "ＦＶ２０２６００１" son el mismo número. Los ceros
    a la izquierda SÍ cuentan ("001" ≠ "1"): un proveedor puede usarlos como parte del
    número. Si el número no tiene ninguna letra ni cifra, la forma normalizada es vacía
    (el servicio lo rechaza).

    La base calcula lo mismo (``invoicing_supplier_number_key``, invoicing 0005) y exige
    que el número normalizado guardado sea exactamente su resultado. Para letras que la
    versión de Unicode de la base aún no conoce los dos cálculos pueden diferir: el
    servicio lo detecta antes de guardar y rechaza el número con un mensaje claro."""
    text = unicodedata.normalize("NFKC", value)
    text = unicodedata.normalize("NFKC", text.casefold().upper())
    kept = []
    for ch in text:
        category = unicodedata.category(ch)
        if category == "Nd":
            kept.append(str(unicodedata.decimal(ch)))
        elif category[0] == "L":
            kept.append(ch)
    return "".join(kept)


def purchase_series_year(fiscal_year_start) -> int:
    """Año del número de registro: el del inicio del ejercicio (D-080)."""
    return fiscal_year_start.year


def format_purchase_number(year: int, sequence_number: int) -> str:
    """``FC-2026-000001`` (con más de 999 999 en un ejercicio el número crece)."""
    return f"{PURCHASE_NUMBER_PREFIX}-{year:04d}-{sequence_number:06d}"


class PurchaseInvoiceStatus(models.TextChoices):
    DRAFT = "draft", _("Borrador")
    REGISTERED = "registered", _("Registrada")


class PurchasingSettings(TenantModel):
    """Configuración de compras de la empresa (1:1): diario de compras, cuenta de
    proveedores (40), cuenta de gasto por defecto y prefijos de gasto adicionales.

    No hay diario de compras por defecto (como el de ventas en la 6a): lo configura el
    administrador o el contador. Los diarios no tienen tipo: el "diario de compras" es el
    que se configure aquí."""

    purchase_journal = models.ForeignKey(
        "accounting.Journal",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("diario de compras"),
    )
    # Cuenta colectiva de proveedores: admite movimientos y exige tercero.
    payable_account = models.ForeignKey(
        "accounting.Account",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("cuenta de proveedores"),
    )
    # Cuenta de gasto (clase 6) que se propone en las líneas que no indican otra.
    default_expense_account = models.ForeignKey(
        "accounting.Account",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("cuenta de gasto por defecto"),
    )
    extra_expense_prefixes = ArrayField(
        models.CharField(max_length=EXPENSE_PREFIX_MAX_LENGTH),
        verbose_name=_("otros prefijos de gasto admitidos"),
        default=list,
        blank=True,
    )
    updated_at = models.DateTimeField(_("modificado"), auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")

    class Meta:
        verbose_name = _("configuración de compras")
        verbose_name_plural = _("configuraciones de compras")
        constraints = [
            models.UniqueConstraint(fields=["company"], name="purchasing_settings_one_per_company"),
        ]

    def __str__(self) -> str:
        return f"Compras de la empresa {self.company_id}"


class PurchaseInvoiceSequence(TenantModel):
    """Contador de la serie de registro de facturas recibidas de un ejercicio, sin
    huecos (tabla propia, como ``InvoiceSequence``)."""

    fiscal_year = models.ForeignKey(
        "accounting.FiscalYear", on_delete=models.PROTECT, related_name="+"
    )
    last_value = models.BigIntegerField(_("último número"))

    class Meta:
        verbose_name = _("serie de facturas recibidas")
        verbose_name_plural = _("series de facturas recibidas")
        constraints = [
            models.UniqueConstraint(
                fields=["company", "fiscal_year"],
                name="purchase_invoice_sequence_unique_fiscal_year",
            ),
            models.CheckConstraint(
                condition=Q(last_value__gte=1), name="purchase_invoice_sequence_positive"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.fiscal_year_id}: {self.last_value}"


SUPPLIER_SNAPSHOT_FIELDS = (
    "supplier_name",
    "supplier_tax_id",
    "supplier_address",
    "supplier_city",
    "supplier_country",
    "supplier_kind",
)


class PurchaseInvoice(TenantModel):
    """Factura de compra (recibida). Ver la cabecera del módulo.

    Fechas (decisión del usuario):
    - ``supplier_invoice_date``: fecha de la factura del proveedor, obligatoria y no
      futura (también en borrador).
    - ``registration_date``: fecha de registro = fecha del asiento (periodo abierto y no
      futura; mismas reglas que los asientos). Puede ser de cualquier periodo abierto,
      también anterior a la de facturas ya registradas (decisión del usuario): el número
      ``FC`` sigue el orden de registro, no el de las fechas, y el registro avisa
      (``OUT_OF_DATE_ORDER_WARNING``; el libro lo señala). En borrador opcional: al
      registrar, la indicada o hoy (Africa/Malabo). No puede ser anterior a la fecha de
      la factura del proveedor (decisión técnica: no se registra un gasto antes de que
      exista su factura).
    - ``due_date``: el indicado o fecha de la factura del proveedor + plazo de pago de
      PROVEEDOR del tercero (``Party.supplier_payment_term_days``, decisión del usuario;
      el ``payment_term_days`` es el de cliente); sin plazo de proveedor, la propia fecha
      de la factura (contado). No anterior a la fecha de la factura.

    Copia fija del proveedor al registrar (``supplier_*``), comparada por la base con su
    ficha. ``notes`` es interno: el lector no lo ve (D-087)."""

    status = models.CharField(
        _("estado"),
        max_length=10,
        choices=PurchaseInvoiceStatus.choices,
        default=PurchaseInvoiceStatus.DRAFT,
    )
    supplier = models.ForeignKey(
        "parties.Party", on_delete=models.PROTECT, related_name="+", verbose_name=_("proveedor")
    )
    currency = models.CharField(_("moneda"), max_length=3, choices=Currency.choices)
    supplier_invoice_number = models.CharField(
        _("número de la factura del proveedor"), max_length=SUPPLIER_NUMBER_MAX_LENGTH
    )
    # Forma de comparación (normalize_supplier_invoice_number); la fija el servicio.
    supplier_invoice_number_normalized = models.CharField(
        _("número del proveedor normalizado"), max_length=SUPPLIER_NUMBER_MAX_LENGTH * 3
    )
    supplier_invoice_date = models.DateField(_("fecha de la factura del proveedor"))
    registration_date = models.DateField(_("fecha de registro"), null=True, blank=True)
    due_date = models.DateField(_("vencimiento"), null=True, blank=True)
    notes = models.CharField(_("observaciones"), max_length=500, blank=True, default="")
    total = models.DecimalField(
        _("total"), max_digits=AMOUNT_DIGITS, decimal_places=AMOUNT_DECIMALS, default=ZERO
    )
    # Base sin IVA que figura en la factura del proveedor (decisiones del usuario; el
    # nombre de la columna se mantiene): obligatoria. Hasta la función 7 es la base (total
    # sin IVA); en la función 7 pasará a ser el total con IVA. En borrador puede no
    # coincidir con la suma de las líneas (``total``; se avisa); para registrar debe
    # coincidir exactamente (servicio y CHECK ``purchase_invoice_supplier_total_matches``).
    supplier_total = models.DecimalField(
        _("base sin IVA de la factura del proveedor"),
        max_digits=AMOUNT_DIGITS,
        decimal_places=AMOUNT_DECIMALS,
        help_text=_(
            "Hasta la función 7: la base (total sin IVA) que figura en la factura del "
            "proveedor; debe coincidir con la suma de las líneas para registrar."
        ),
    )
    # Control de concurrencia optimista del borrador, como ``Invoice.version``: sube con
    # cada cambio (cabecera, líneas y el registro); la API exige ``expected_version`` al
    # editar y al registrar. Trigger ``invoicing_purchase_invoice_version_guard`` (0011).
    version = models.PositiveIntegerField(_("versión"), default=1, db_default=1)

    # Numeración interna (al registrar).
    fiscal_year = models.ForeignKey(
        "accounting.FiscalYear",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("ejercicio"),
    )
    sequence_number = models.PositiveIntegerField(_("número en la serie"), null=True, blank=True)
    number = models.CharField(  # noqa: DJ001  (NULL en borrador: único solo si existe)
        _("número de registro"), max_length=30, null=True, blank=True
    )
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("asiento"),
    )

    # Copia fija del proveedor.
    supplier_name = models.CharField(max_length=200, blank=True, default="")
    supplier_tax_id = models.CharField(max_length=50, blank=True, default="")
    supplier_address = models.CharField(max_length=255, blank=True, default="")
    supplier_city = models.CharField(max_length=100, blank=True, default="")
    supplier_country = models.CharField(max_length=2, blank=True, default="")
    supplier_kind = models.CharField(max_length=10, blank=True, default="")

    created_at = models.DateTimeField(_("creada"), auto_now_add=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    updated_at = models.DateTimeField(_("modificada"), auto_now=True)
    registered_at = models.DateTimeField(_("registrada el"), null=True, blank=True)
    registered_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )

    class Meta:
        verbose_name = _("factura de compra")
        verbose_name_plural = _("facturas de compra")
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "id"], name="purchase_invoice_unique_company_id"
            ),
            models.UniqueConstraint(
                fields=["company", "fiscal_year", "sequence_number"],
                name="purchase_invoice_unique_sequence_number",
            ),
            models.UniqueConstraint(
                fields=["company", "number"], name="purchase_invoice_unique_number"
            ),
            models.UniqueConstraint(
                fields=["company", "journal_entry"], name="purchase_invoice_unique_journal_entry"
            ),
            # El número del proveedor no se repite para el mismo proveedor entre las
            # facturas registradas (forma normalizada; decisión del usuario).
            models.UniqueConstraint(
                fields=["company", "supplier", "supplier_invoice_number_normalized"],
                condition=Q(status="registered"),
                name="purchase_invoice_unique_supplier_number",
            ),
            models.CheckConstraint(
                condition=Q(status__in=PurchaseInvoiceStatus.values),
                name="purchase_invoice_status_valid",
            ),
            # Solo XAF por ahora (D-071); que sea la moneda base lo exige el trigger.
            models.CheckConstraint(
                condition=Q(currency="XAF"), name="purchase_invoice_currency_xaf"
            ),
            models.CheckConstraint(
                condition=Q(total__gte=0), name="purchase_invoice_total_non_negative"
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1), name="purchase_invoice_version_positive"
            ),
            models.CheckConstraint(
                condition=Q(supplier_total__gte=0),
                name="purchase_invoice_supplier_total_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(status=PurchaseInvoiceStatus.DRAFT) | Q(supplier_total=F("total")),
                name="purchase_invoice_supplier_total_matches",
            ),
            models.CheckConstraint(
                condition=Q(supplier_invoice_number__regex=NON_BLANK_DB_REGEX),
                name="purchase_invoice_supplier_number_not_blank",
            ),
            models.CheckConstraint(
                condition=Q(
                    supplier_invoice_number_normalized__regex=SUPPLIER_NUMBER_NORMALIZED_DB_REGEX
                ),
                name="purchase_invoice_supplier_number_normalized_shape",
            ),
            models.CheckConstraint(
                condition=Q(due_date__gte=F("supplier_invoice_date")),
                name="purchase_invoice_due_after_invoice_date",
            ),
            models.CheckConstraint(
                condition=Q(registration_date__gte=F("supplier_invoice_date")),
                name="purchase_invoice_registered_after_invoice_date",
            ),
            models.CheckConstraint(
                condition=Q(sequence_number__gte=1),
                name="purchase_invoice_sequence_number_positive",
            ),
            models.CheckConstraint(
                condition=Q(number__regex=PURCHASE_NUMBER_REGEX),
                name="purchase_invoice_number_format",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status=PurchaseInvoiceStatus.DRAFT,
                        fiscal_year__isnull=True,
                        sequence_number__isnull=True,
                        number__isnull=True,
                        journal_entry__isnull=True,
                        registered_at__isnull=True,
                        registered_by__isnull=True,
                    )
                    | Q(
                        status=PurchaseInvoiceStatus.REGISTERED,
                        fiscal_year__isnull=False,
                        sequence_number__isnull=False,
                        number__isnull=False,
                        journal_entry__isnull=False,
                        registered_at__isnull=False,
                        registered_by__isnull=False,
                        registration_date__isnull=False,
                        due_date__isnull=False,
                        total__gt=0,
                        supplier_name__regex=NON_BLANK_DB_REGEX,
                        supplier_country__regex=r"^[A-Z]{2}$",
                    )
                ),
                name="purchase_invoice_status_shape",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "status", "registration_date"],
                name="purchase_inv_status_date",
            ),
            models.Index(
                fields=["company", "supplier", "supplier_invoice_number_normalized"],
                name="purchase_inv_supplier_number",
            ),
        ]

    def __str__(self) -> str:
        return self.number or f"Borrador {self.pk} ({self.supplier_invoice_number})"


class PurchaseInvoiceLine(TenantModel):
    """Línea de factura de compra: como ``InvoiceLine`` (importe = cantidad × precio ×
    (1 − descuento/100), ROUND_HALF_UP por línea a los decimales de la moneda; regla POR
    VERIFICAR, FA13), con una cuenta de gasto de la clase 6. La función 7 añadirá el IVA
    soportado de la línea."""

    invoice = models.ForeignKey(PurchaseInvoice, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveSmallIntegerField(_("línea"))
    description = models.CharField(_("descripción"), max_length=255)
    quantity = models.DecimalField(_("cantidad"), max_digits=18, decimal_places=4)
    unit_price = models.DecimalField(_("precio unitario"), max_digits=20, decimal_places=4)
    discount_percent = models.DecimalField(
        _("descuento comercial en factura (%)"), max_digits=5, decimal_places=2, default=ZERO
    )
    account = models.ForeignKey(
        "accounting.Account", on_delete=models.PROTECT, related_name="+", verbose_name=_("cuenta")
    )
    amount = models.DecimalField(
        _("importe"), max_digits=AMOUNT_DIGITS, decimal_places=AMOUNT_DECIMALS
    )

    class Meta:
        verbose_name = _("línea de factura de compra")
        verbose_name_plural = _("líneas de factura de compra")
        ordering = ["invoice_id", "line_no"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "invoice", "line_no"],
                name="purchase_invoice_line_unique_number",
            ),
            models.CheckConstraint(
                condition=Q(line_no__gte=1, line_no__lte=MAX_PURCHASE_INVOICE_LINES),
                name="purchase_invoice_line_no_range",
            ),
            models.CheckConstraint(
                condition=Q(description__regex=NON_BLANK_DB_REGEX),
                name="purchase_invoice_line_description_not_blank",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0), name="purchase_invoice_line_quantity_positive"
            ),
            models.CheckConstraint(
                condition=Q(unit_price__gte=0), name="purchase_invoice_line_price_non_negative"
            ),
            models.CheckConstraint(
                condition=Q(discount_percent__gte=0, discount_percent__lte=100),
                name="purchase_invoice_line_discount_range",
            ),
            models.CheckConstraint(
                condition=Q(amount__gte=0), name="purchase_invoice_line_amount_non_negative"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.invoice_id}/{self.line_no} {self.amount}"


MAX_ATTACHMENTS = 5
MAX_ATTACHMENT_BYTES = MAX_FILE_BYTES


class PurchaseInvoiceAttachment(TenantModel):
    """Un hueco por adjunto activo. Se conserva el origen si se borra el borrador."""

    invoice = models.ForeignKey(
        PurchaseInvoice, null=True, on_delete=models.SET_NULL, related_name="attachments"
    )
    original_invoice_id = models.PositiveBigIntegerField()
    slot = models.PositiveSmallIntegerField()
    storage_key = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    filename = models.CharField(max_length=180)
    content_type = models.CharField(max_length=32)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    deleted_by = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name="+")
    deleted_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(slot__range=(1, MAX_ATTACHMENTS)), name="purchase_attachment_slot"
            ),
            models.UniqueConstraint(
                fields=("company", "invoice", "slot"),
                condition=Q(deleted_at__isnull=True),
                name="purchase_attachment_active_slot",
            ),
            models.CheckConstraint(
                condition=Q(size__range=(1, MAX_ATTACHMENT_BYTES)), name="purchase_attachment_size"
            ),
            models.CheckConstraint(
                condition=(Q(invoice_id=F("original_invoice_id")) | Q(invoice__isnull=True))
                & (
                    Q(invoice__isnull=False, deleted_at__isnull=True, deleted_by__isnull=True)
                    | Q(deleted_at__isnull=False, deleted_by__isnull=False)
                ),
                name="purchase_attachment_state",
            ),
        ]
