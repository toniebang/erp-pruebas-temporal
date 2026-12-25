"""Facturación de ventas (función 6a): facturas de venta, datos fiscales del emisor y
configuración de facturación de la empresa.

AVISO NORMATIVO (``docs/normativa/facturacion-ge.md``, FA1 y FA2). VERIFICADO: la Orden
Ministerial 04/2025, de 5 de septiembre, obliga a reflejar el IVA en todas las facturas
de venta y prevé sanciones por incumplirlo. POR VERIFICAR (FA2): el alcance de la
"nulidad" que su exposición de motivos atribuye a los arts. 24.2 y 138.1 de la Ley
1/2024 (qué efectos tiene sobre una factura sin IVA). Las facturas de la función 6a NO
llevan IVA (decisión del usuario: el IVA llega en la función 7), así que NO SON APTAS
PARA USO REAL hasta la función 7; cada emisión lo recuerda con un aviso fijo
(``VAT_NOT_INCLUDED_WARNING`` en los servicios, decisión del usuario). No se añaden
campos de impuestos ficticios: la función 7 añadirá a la línea el tipo de IVA y su
cuota, y a la factura la base, la cuota por tipo y el total con IVA (``total`` es hoy
la suma de las bases).

Ciclo de vida (decisión del usuario):
- Borrador (``draft``): sin número; se edita y se borra libremente (borrado auditado).
- Emitida (``issued``): recibe el número correlativo de su serie, genera su asiento y
  queda inmutable. Se corregirá con un abono (función 6c); no hay anulación.

Garantías en la base (migración invoicing 0001), además de en los servicios:
- RLS forzada por empresa en todas las tablas; claves foráneas compuestas (company_id, x).
- Una factura emitida y sus líneas no se modifican ni se borran (triggers, 23514).
- La emisión (único paso de borrador a emitida) exige: el número que acaba de dar la
  serie del ejercicio con el formato ``FV-AAAA-NNNNNN``; fecha no futura, dentro del
  ejercicio y no anterior a la de la última factura emitida de la serie; al menos una
  línea, total = suma de las líneas > 0; asiento de la empresa con esa fecha, el número
  como justificante, cargo al cliente por el total y abono por cuenta igual a la suma de
  las líneas, en el diario de ventas configurado y con cargo a la cuenta de clientes
  configurada; cuentas de ingresos admitidas por la configuración; copia fija del emisor
  y del cliente IGUAL a los datos actuales del perfil fiscal, del NIF de la empresa y de
  la ficha del cliente (leídos con la empresa y el cliente bloqueados).
- Como máximo ``MAX_INVOICE_LINES`` líneas (CHECK del número de línea + unicidad).
- Numeración sin huecos: la serie empieza en 1, avanza de uno en uno y, al confirmar,
  todo número dado tiene su factura emitida (constraint trigger diferido).
- La moneda de la factura es la moneda base de la empresa y, en la 6a, solo XAF; la
  moneda base no cambia si la empresa tiene facturas.
"""

import re
from decimal import Decimal

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from apps.accounting.models import (
    AMOUNT_DECIMALS,
    AMOUNT_DIGITS,
    INVOICE_REFERENCE_REGEX,
    ZERO,
)
from apps.core.models import Currency, TenantModel, User
from apps.core.text import NON_BLANK_DB_REGEX

# Serie de facturas de venta: una por empresa y ejercicio (decisión del usuario). Número
# visible ``FV-{año}-{número de 6 cifras}``.
#
# El AÑO es el del INICIO del ejercicio (decisión del usuario): en un ejercicio irregular
# (p. ej. el primer ejercicio largo, del 1-jul-2026 al 31-dic-2027) todas sus facturas
# llevan 2026, también las emitidas en 2027. Así la primera factura de la empresa lleva
# el año en que se emite y el número identifica la serie sin ambigüedad (los ejercicios
# no se solapan ni pueden empezar dos en el mismo año). Si cambiara la decisión, solo
# cambia ``invoice_series_year`` (y el trigger de la base).
# Series, reinicio anual y forma del número: POR VERIFICAR (FA10).
INVOICE_NUMBER_PREFIX = "FV"
# El mismo patrón que la contabilidad reserva a los asientos de factura (decisión del
# usuario): ningún asiento manual puede llevar un justificante con esta forma.
INVOICE_NUMBER_REGEX = INVOICE_REFERENCE_REGEX
# Máximo de líneas por factura (decisión del usuario): protección técnica (tamaño de la
# petición y del asiento, que tiene una línea más que cuentas de ingresos distintas y
# como máximo 500). No es norma. La base lo exige con un CHECK del número de línea.
MAX_INVOICE_LINES = 200
# Cantidad: hasta 14 enteros y 4 decimales. Precio unitario: hasta 16 enteros y 4
# decimales (un precio unitario puede tener fracciones de franco aunque el importe de la
# línea se redondee a francos enteros). Descuento en %: de 0 a 100 con 2 decimales.
QUANTITY_DIGITS, QUANTITY_DECIMALS = 18, 4
PRICE_DIGITS, PRICE_DECIMALS = 20, 4
DISCOUNT_DIGITS, DISCOUNT_DECIMALS = 5, 2
HUNDRED = Decimal("100")
LINE_DESCRIPTION_MAX_LENGTH = 255
NOTES_MAX_LENGTH = 500

# Cuentas admitidas (decisiones del usuario; cotejadas con el plan SYSCOHADA revisado,
# docs/normativa/base-ohada.md, D-276).
# - Clientes: la cuenta colectiva debe empezar por 41.
# - Ingresos de una línea: admitida por prefijo Y que no sea de rebajas. Prefijos: 70
#   siempre, más los adicionales de la configuración (``extra_revenue_prefixes``,
#   auditados; los cambian administrador y contador).
# - Rebajas concedidas excluidas SIEMPRE, aunque un prefijo las cubra (p. ej. "70"): las
#   70x9 del plan oficial (7019, 7029, ..., 7069) y sus subcuentas. También la 709, que
#   es del plan francés y no existe en el SYSCOHADA.
# - Prefijo adicional: de la clase 7, al menos 2 dígitos (no "7"), sin empezar por 72,
#   73, 78 ni 79 ni por una cuenta de rebajas.
# Lo mismo exige la base (función SQL ``invoicing_revenue_code_allowed`` y trigger
# ``invoicing_settings_rules``).
RECEIVABLE_ACCOUNT_PREFIX = "41"
REVENUE_CLASS_PREFIX = "7"
DEFAULT_REVENUE_PREFIX = "70"
EXCLUDED_REVENUE_PREFIX = "709"  # rebajas concedidas en el plan francés
# Rebajas concedidas por cuenta de ventas: 70x9 (x = una cifra) y sus subcuentas.
EXCLUDED_REVENUE_PATTERN = "70x9"
EXCLUDED_REVENUE_REGEX = re.compile(r"70[0-9]9")
REVENUE_PREFIX_REGEX = r"^7[0-9]{1,9}$"
FORBIDDEN_REVENUE_PREFIX_STARTS = ("72", "73", "78", "79", EXCLUDED_REVENUE_PREFIX)
REVENUE_PREFIX_MAX_LENGTH = 10
MAX_EXTRA_REVENUE_PREFIXES = 20


def revenue_code_excluded(code: str) -> bool:
    """Cuentas (o prefijos) de rebajas concedidas, que nunca se admiten en una venta."""
    return code.startswith(EXCLUDED_REVENUE_PREFIX) or bool(EXCLUDED_REVENUE_REGEX.match(code))


def revenue_account_allowed(code: str, extra_prefixes) -> bool:
    """¿Admite una línea de factura la cuenta de ingresos ``code``? (ver arriba)."""
    if revenue_code_excluded(code):
        return False
    if code.startswith(DEFAULT_REVENUE_PREFIX):
        return True
    return any(code.startswith(prefix) for prefix in extra_prefixes or ())


def revenue_prefix_problem(prefix) -> str | None:
    """Por qué no vale ``prefix`` como prefijo adicional de ingresos (None si vale)."""
    if not isinstance(prefix, str) or not re.fullmatch(REVENUE_PREFIX_REGEX, prefix):
        return (
            f"debe ser de la clase {REVENUE_CLASS_PREFIX}, solo dígitos y de 2 a "
            f"{REVENUE_PREFIX_MAX_LENGTH} cifras"
        )
    if prefix.startswith(FORBIDDEN_REVENUE_PREFIX_STARTS) or revenue_code_excluded(prefix):
        return "no puede empezar por " + ", ".join(
            (*FORBIDDEN_REVENUE_PREFIX_STARTS, EXCLUDED_REVENUE_PATTERN)
        )
    return None


def revenue_rule_text(extra_prefixes) -> str:
    """Texto de la regla para los mensajes de error."""
    text = f"{DEFAULT_REVENUE_PREFIX} (salvo {EXCLUDED_REVENUE_PREFIX}, {EXCLUDED_REVENUE_PATTERN})"
    if extra_prefixes:
        text += " o " + ", ".join(extra_prefixes)
    return text


def invoice_series_year(fiscal_year_start) -> int:
    """Año del número de factura: el del inicio del ejercicio (ver arriba)."""
    return fiscal_year_start.year


def format_invoice_number(year: int, sequence_number: int) -> str:
    """``FV-2026-000001``. Con más de 999 999 facturas en un ejercicio el número crece
    (``FV-2026-1000000``); la base exige el mismo formato."""
    return f"{INVOICE_NUMBER_PREFIX}-{year:04d}-{sequence_number:06d}"


class InvoiceStatus(models.TextChoices):
    DRAFT = "draft", _("Borrador")
    ISSUED = "issued", _("Emitida")


class InvoiceLanguage(models.TextChoices):
    """Idiomas admitidos del documento impreso de la factura (decisión del usuario: por
    factura). LISTA CENTRAL Y AMPLIABLE: español, francés e inglés.
    Para añadir un idioma:
    1. añadir aquí su valor;
    2. añadir sus textos fijos y su formato numérico en ``apps.invoicing.printing``
       (``LANGUAGES``; una prueba exige que todo idioma de esta lista los tenga);
    3. una migración que sustituya el CHECK ``invoice_language_valid`` (``makemigrations``
       la genera sola, porque el CHECK se construye con ``InvoiceLanguage.values``).
    Sin regla legal conocida sobre el idioma de la factura: POR VERIFICAR (FA12)."""

    ES = "es", "Español"
    FR = "fr", "Français"
    EN = "en", "English"


# Idioma por defecto de una factura nueva cuando no se indica (decisión técnica: el
# tercero no tiene idioma preferido; el más simple, español).
DEFAULT_INVOICE_LANGUAGE = InvoiceLanguage.ES


# --------------------------------------------------------------- datos de la empresa


class IssuerType(models.TextChoices):
    COMPANY = "company", _("Sociedad")
    INDIVIDUAL = "individual", _("Persona física")
    OTHER = "other", _("Otra entidad")


class CompanyFiscalProfile(TenantModel):
    """Datos fiscales y mercantiles de la empresa como emisora de facturas (1:1 con la
    empresa). El NIF es ``Company.tax_id`` (ya existía); el resto vive aquí.

    Por qué un modelo aparte y no columnas de ``Company`` (decisión técnica):
    - ``core_company`` tiene la lectura ABIERTA a todas las empresas por SQL (la
      autenticación la lee antes de fijar la empresa activa, core 0006): domicilio,
      capital y RCCM quedarían a la vista de cualquier empresa. Esta tabla tiene RLS
      forzada por empresa, como todo dato de negocio.
    - Cada UPDATE de ``core_company`` dispara los guardas de moneda base y compite con el
      bloqueo FOR SHARE de la empresa que toman los asientos; los datos fiscales se
      editan aquí sin tocar esa fila (salvo el NIF).
    - Se puede ampliar (otros establecimientos, datos para la función 7) sin migrar la
      tabla de empresas, que es de ``core``.

    Menciones que la factura debe llevar: AUSCGIE art. 17 y AUDCG art. 59 (denominación,
    forma, capital, domicilio social, RCCM con número y lugar de inscripción): POR
    VERIFICAR (FA9, R1 a R3). Decisión del usuario: razón social, NIF y domicilio son
    obligatorios para emitir; RCCM, forma y capital se copian si existen.

    Solo el administrador la edita (servicio ``update_fiscal_profile``), con auditoría
    del valor anterior y nuevo de cada campo. No se borra.
    """

    legal_name = models.CharField(_("razón social"), max_length=200, blank=True, default="")
    street_address = models.CharField(
        _("domicilio (calle y número)"), max_length=255, blank=True, default=""
    )
    city = models.CharField(_("ciudad"), max_length=100, blank=True, default="")
    region = models.CharField(_("región o provincia"), max_length=100, blank=True, default="")
    country = models.CharField(_("país (ISO 3166-1)"), max_length=2, default="GQ")
    issuer_type = models.CharField(
        _("tipo de emisor"),
        max_length=16,
        choices=IssuerType.choices,
        blank=True,
        default="",
        db_default="",
    )
    legal_form = models.CharField(_("forma jurídica"), max_length=100, blank=True, default="")
    # Capital social en la moneda base de la empresa (decimales según la moneda).
    share_capital = models.DecimalField(
        _("capital social"),
        max_digits=AMOUNT_DIGITS,
        decimal_places=AMOUNT_DECIMALS,
        null=True,
        blank=True,
    )
    # RCCM (Registro de Comercio y del Crédito Mobiliario / Registro Mercantil): texto
    # libre, formato POR VERIFICAR (R4-R5), como en los terceros.
    trade_register_number = models.CharField(
        _("número RCCM / Registro Mercantil"), max_length=50, blank=True, default=""
    )
    trade_register_place = models.CharField(
        _("lugar de inscripción en el RCCM"), max_length=100, blank=True, default=""
    )
    updated_at = models.DateTimeField(_("modificado"), auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")

    class Meta:
        verbose_name = _("datos fiscales de la empresa")
        verbose_name_plural = _("datos fiscales de las empresas")
        constraints = [
            models.CheckConstraint(
                condition=Q(issuer_type__in=["", *IssuerType.values]),
                name="fiscal_issuer_type_valid",
            ),
            models.UniqueConstraint(fields=["company"], name="fiscal_profile_one_per_company"),
            models.CheckConstraint(
                condition=Q(country__regex=r"^[A-Z]{2}$"), name="fiscal_profile_country_format"
            ),
            models.CheckConstraint(
                condition=Q(share_capital__isnull=True) | Q(share_capital__gte=0),
                name="fiscal_profile_share_capital_non_negative",
            ),
        ]

    def __str__(self) -> str:
        return self.legal_name or f"Empresa {self.company_id}"


class InvoicingSettings(TenantModel):
    """Configuración de facturación de la empresa (1:1): diario de ventas, cuenta de
    clientes y cuenta de ingresos por defecto.

    La cuenta de clientes debe empezar por 41 y las de ingresos cumplir la regla de
    ``revenue_account_allowed`` (prefijo 70 salvo 709 y 70x9, más los prefijos de la clase 7 que
    se admitan aquí): decisiones del usuario, plan POR VERIFICAR (SY1, SY2). La subcuenta
    exacta la eligen el administrador o el contador. Los diarios no tienen tipo en este
    ERP, así que el "diario de ventas" es el que se configure aquí.

    Pendiente (función 5, decisión aplazada): cuenta de clientes por tercero. Hoy hay una
    sola cuenta colectiva por empresa.
    """

    sales_journal = models.ForeignKey(
        "accounting.Journal",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("diario de ventas"),
    )
    # Cuenta colectiva de clientes: admite movimientos y exige tercero (requires_party).
    receivable_account = models.ForeignKey(
        "accounting.Account",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("cuenta de clientes"),
    )
    # Cuenta de ingresos (clase 7) que se propone en las líneas que no indican otra.
    default_revenue_account = models.ForeignKey(
        "accounting.Account",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("cuenta de ingresos por defecto"),
    )
    # Prefijos de la clase 7 admitidos además de 70 (salvo 709 y 70x9). Ordenados y sin repetir.
    extra_revenue_prefixes = ArrayField(
        models.CharField(max_length=REVENUE_PREFIX_MAX_LENGTH),
        verbose_name=_("otros prefijos de ingresos admitidos"),
        default=list,
        blank=True,
    )
    updated_at = models.DateTimeField(_("modificado"), auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")

    class Meta:
        verbose_name = _("configuración de facturación")
        verbose_name_plural = _("configuraciones de facturación")
        constraints = [
            models.UniqueConstraint(fields=["company"], name="invoicing_settings_one_per_company"),
        ]

    def __str__(self) -> str:
        return f"Facturación de la empresa {self.company_id}"


# --------------------------------------------------------------------------- facturas


class InvoiceSequence(TenantModel):
    """Contador de la serie de facturas de venta de un ejercicio, sin huecos.

    Tabla propia (no ``accounting_sequence``): así la regla "ninguna serie de
    accounting_sequence antes de entry_posting" (antes entry_registration) no cambia. Se
    incrementa con un único INSERT ... ON CONFLICT DO UPDATE en la transacción de la
    emisión, que deja la fila bloqueada hasta el final: las emisiones del mismo
    ejercicio se serializan y, si la transacción se deshace, el número vuelve a quedar
    libre.
    """

    fiscal_year = models.ForeignKey(
        "accounting.FiscalYear", on_delete=models.PROTECT, related_name="+"
    )
    last_value = models.BigIntegerField(_("último número"))

    class Meta:
        verbose_name = _("serie de facturas")
        verbose_name_plural = _("series de facturas")
        constraints = [
            models.UniqueConstraint(
                fields=["company", "fiscal_year"], name="invoice_sequence_unique_fiscal_year"
            ),
            models.CheckConstraint(
                condition=Q(last_value__gte=1), name="invoice_sequence_positive"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.fiscal_year_id}: {self.last_value}"


# Campos de la copia fija (``snapshot``) que se rellenan al emitir.
ISSUER_SNAPSHOT_FIELDS = (
    "issuer_legal_name",
    "issuer_tax_id",
    "issuer_street_address",
    "issuer_city",
    "issuer_region",
    "issuer_country",
    "issuer_type",
    "issuer_legal_form",
    "issuer_share_capital",
    "issuer_trade_register_number",
    "issuer_trade_register_place",
)
CUSTOMER_SNAPSHOT_FIELDS = (
    "customer_name",
    "customer_tax_id",
    "customer_address",
    "customer_city",
    "customer_country",
    "customer_kind",
)


class Invoice(TenantModel):
    """Factura de venta. Ver la cabecera del módulo (ciclo de vida, aviso sobre el IVA y
    garantías de la base).

    Moneda: la moneda base de la empresa, que debe ser XAF (decisión del usuario; la
    multimoneda llega en la función 8b). Totales: ``total`` = suma de los importes de las
    líneas (sin IVA en la 6a; la función 7 añadirá base, cuota y total con IVA).

    Copia fija (decisión del usuario): al emitir se guardan los datos del emisor
    (``issuer_*``) y del cliente (``customer_*``) de ese momento; después no cambian
    aunque cambien las fichas. En borrador están vacíos. La base comprueba al emitir que
    la copia es igual a los datos actuales (``invoicing_invoice_guard``).

    ``notes`` (observaciones) es interno: el lector no lo ve (decisión del usuario).
    """

    status = models.CharField(
        _("estado"), max_length=10, choices=InvoiceStatus.choices, default=InvoiceStatus.DRAFT
    )
    customer = models.ForeignKey(
        "parties.Party", on_delete=models.PROTECT, related_name="+", verbose_name=_("cliente")
    )
    currency = models.CharField(_("moneda"), max_length=3, choices=Currency.choices)
    # En borrador, opcionales: al emitir, la fecha es la indicada o hoy (Africa/Malabo) y
    # el vencimiento el indicado o fecha + plazo de pago del cliente (sin ninguno de los
    # dos, la propia fecha de emisión: decisión del usuario).
    issue_date = models.DateField(_("fecha de emisión"), null=True, blank=True)
    due_date = models.DateField(_("vencimiento"), null=True, blank=True)
    # Fecha de entrega del bien o de fin de la prestación del servicio (P30). Opcional y
    # editable solo en borrador (``invoicing_invoice_guard`` bloquea toda modificación de
    # una emitida). Puede ser anterior o posterior a la fecha de emisión: solo genera un
    # aviso no bloqueante (``services.delivery_notice``; plazo POR VERIFICAR, 8.1).
    delivery_date = models.DateField(_("fecha de entrega"), null=True, blank=True)
    notes = models.CharField(
        _("observaciones"), max_length=NOTES_MAX_LENGTH, blank=True, default=""
    )
    # Idioma del PDF (``InvoiceLanguage``). Se elige en el borrador; desde la emisión es
    # inmutable como el resto de la factura (trigger ``invoicing_invoice_guard``). También
    # DEFAULT en la base: un INSERT por SQL que no lo indique recibe el idioma por defecto.
    language = models.CharField(
        _("idioma"),
        max_length=2,
        choices=InvoiceLanguage.choices,
        default=DEFAULT_INVOICE_LANGUAGE,
        db_default=DEFAULT_INVOICE_LANGUAGE,
    )
    total = models.DecimalField(
        _("total"), max_digits=AMOUNT_DIGITS, decimal_places=AMOUNT_DECIMALS, default=ZERO
    )
    # Control de concurrencia optimista del borrador (hallazgo menor 5 de la revisión de
    # seguridad de la F6): empieza en 1 y sube de uno en uno con cada cambio (cabecera o
    # líneas, y la emisión), en la misma transacción y con la factura bloqueada. La API
    # exige ``expected_version`` al editar y al emitir (409 ``version_conflict`` si no
    # coincide). Solo lectura en la API. La base exige 1 al crear y +1 o sin cambio en
    # cada UPDATE (trigger ``invoicing_invoice_version_guard``, migración 0011).
    version = models.PositiveIntegerField(_("versión"), default=1, db_default=1)

    # Numeración (al emitir).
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
        _("número"), max_length=30, null=True, blank=True
    )
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("asiento"),
    )

    # Copia fija del emisor.
    issuer_legal_name = models.CharField(max_length=200, blank=True, default="")
    issuer_tax_id = models.CharField(max_length=50, blank=True, default="")
    issuer_street_address = models.CharField(max_length=255, blank=True, default="")
    issuer_city = models.CharField(max_length=100, blank=True, default="")
    issuer_region = models.CharField(max_length=100, blank=True, default="")
    issuer_country = models.CharField(max_length=2, blank=True, default="")
    issuer_type = models.CharField(
        _("tipo de emisor"),
        max_length=16,
        choices=IssuerType.choices,
        blank=True,
        default="",
        db_default="",
    )
    issuer_legal_form = models.CharField(max_length=100, blank=True, default="")
    issuer_share_capital = models.DecimalField(
        max_digits=AMOUNT_DIGITS, decimal_places=AMOUNT_DECIMALS, null=True, blank=True
    )
    issuer_trade_register_number = models.CharField(max_length=50, blank=True, default="")
    issuer_trade_register_place = models.CharField(max_length=100, blank=True, default="")
    # Copia fija del cliente.
    customer_name = models.CharField(max_length=200, blank=True, default="")
    customer_tax_id = models.CharField(max_length=50, blank=True, default="")
    customer_address = models.CharField(max_length=255, blank=True, default="")
    customer_city = models.CharField(max_length=100, blank=True, default="")
    customer_country = models.CharField(max_length=2, blank=True, default="")
    customer_kind = models.CharField(max_length=10, blank=True, default="")

    created_at = models.DateTimeField(_("creada"), auto_now_add=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    updated_at = models.DateTimeField(_("modificada"), auto_now=True)
    issued_at = models.DateTimeField(_("emitida el"), null=True, blank=True)
    issued_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )

    class Meta:
        verbose_name = _("factura de venta")
        verbose_name_plural = _("facturas de venta")
        ordering = ["-created_at", "-id"]
        constraints = [
            # Destino de las claves foráneas compuestas (company_id, id).
            models.UniqueConstraint(fields=["company", "id"], name="invoice_unique_company_id"),
            models.UniqueConstraint(
                fields=["company", "fiscal_year", "sequence_number"],
                name="invoice_unique_sequence_number",
            ),
            models.UniqueConstraint(fields=["company", "number"], name="invoice_unique_number"),
            # Un asiento corresponde a una sola factura.
            models.UniqueConstraint(
                fields=["company", "journal_entry"], name="invoice_unique_journal_entry"
            ),
            models.CheckConstraint(
                condition=Q(status__in=InvoiceStatus.values), name="invoice_status_valid"
            ),
            # Solo XAF en la 6a (decisión del usuario; multimoneda en la función 8b). Que
            # además sea la moneda base de la empresa lo exige el trigger.
            models.CheckConstraint(condition=Q(currency="XAF"), name="invoice_currency_xaf"),
            models.CheckConstraint(
                condition=Q(language__in=InvoiceLanguage.values), name="invoice_language_valid"
            ),
            models.CheckConstraint(
                condition=Q(issuer_type__in=["", *IssuerType.values])
                & (Q(status=InvoiceStatus.ISSUED) | Q(issuer_type="")),
                name="invoice_issuer_type_valid",
            ),
            models.CheckConstraint(condition=Q(total__gte=0), name="invoice_total_non_negative"),
            models.CheckConstraint(condition=Q(version__gte=1), name="invoice_version_positive"),
            models.CheckConstraint(
                condition=Q(due_date__gte=F("issue_date")), name="invoice_due_after_issue"
            ),
            models.CheckConstraint(
                condition=Q(sequence_number__gte=1), name="invoice_sequence_number_positive"
            ),
            models.CheckConstraint(
                condition=Q(number__regex=INVOICE_NUMBER_REGEX), name="invoice_number_format"
            ),
            # Borrador: sin numeración, asiento ni datos de emisión. Emitida: todo eso,
            # fechas, total positivo y la copia fija con los datos obligatorios.
            models.CheckConstraint(
                condition=(
                    Q(
                        status=InvoiceStatus.DRAFT,
                        fiscal_year__isnull=True,
                        sequence_number__isnull=True,
                        number__isnull=True,
                        journal_entry__isnull=True,
                        issued_at__isnull=True,
                        issued_by__isnull=True,
                    )
                    | Q(
                        status=InvoiceStatus.ISSUED,
                        fiscal_year__isnull=False,
                        sequence_number__isnull=False,
                        number__isnull=False,
                        journal_entry__isnull=False,
                        issued_at__isnull=False,
                        issued_by__isnull=False,
                        issue_date__isnull=False,
                        due_date__isnull=False,
                        total__gt=0,
                        issuer_legal_name__regex=NON_BLANK_DB_REGEX,
                        issuer_tax_id__regex=NON_BLANK_DB_REGEX,
                        issuer_street_address__regex=NON_BLANK_DB_REGEX,
                        issuer_city__regex=NON_BLANK_DB_REGEX,
                        issuer_country__regex=r"^[A-Z]{2}$",
                        customer_name__regex=NON_BLANK_DB_REGEX,
                    )
                ),
                name="invoice_status_shape",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "status", "issue_date"], name="invoice_company_status_date"
            ),
        ]

    def __str__(self) -> str:
        return self.number or f"Borrador {self.pk}"


class InvoiceLine(TenantModel):
    """Línea de factura: descripción libre, cantidad, precio unitario, descuento
    comercial en factura (%) y cuenta de ingresos. Sin catálogo de artículos (decisión
    del usuario).

    El descuento es un descuento comercial en factura que reduce el importe de la línea
    (y el ingreso contabilizado). Su tratamiento contable (importe neto en la 70x o
    bruto con la rebaja en otra cuenta) es POR VERIFICAR con el contador.

    ``amount`` = cantidad × precio × (1 − descuento/100), redondeado a los decimales de la
    moneda de la factura (XAF: 0) con ROUND_HALF_UP, línea a línea; el total es la suma de
    las líneas ya redondeadas. Regla de redondeo (por línea o por total; a francos
    enteros): POR VERIFICAR (FA13). La base comprueba el mismo cálculo (trigger).

    La función 7 añadirá el tipo de IVA de la línea y su cuota.
    """

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveSmallIntegerField(_("línea"))
    description = models.CharField(_("descripción"), max_length=LINE_DESCRIPTION_MAX_LENGTH)
    quantity = models.DecimalField(
        _("cantidad"), max_digits=QUANTITY_DIGITS, decimal_places=QUANTITY_DECIMALS
    )
    unit_price = models.DecimalField(
        _("precio unitario"), max_digits=PRICE_DIGITS, decimal_places=PRICE_DECIMALS
    )
    discount_percent = models.DecimalField(
        _("descuento comercial en factura (%)"),
        max_digits=DISCOUNT_DIGITS,
        decimal_places=DISCOUNT_DECIMALS,
        default=ZERO,
        help_text=_(
            "Descuento comercial en factura, en %, que reduce el importe de la línea. "
            "Tratamiento contable POR VERIFICAR."
        ),
    )
    account = models.ForeignKey(
        "accounting.Account", on_delete=models.PROTECT, related_name="+", verbose_name=_("cuenta")
    )
    amount = models.DecimalField(
        _("importe"), max_digits=AMOUNT_DIGITS, decimal_places=AMOUNT_DECIMALS
    )

    class Meta:
        verbose_name = _("línea de factura")
        verbose_name_plural = _("líneas de factura")
        ordering = ["invoice_id", "line_no"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "invoice", "line_no"], name="invoice_line_unique_number"
            ),
            # Número de línea de 1 a MAX_INVOICE_LINES y único por factura: tope de líneas.
            models.CheckConstraint(
                condition=Q(line_no__gte=1, line_no__lte=MAX_INVOICE_LINES),
                name="invoice_line_no_range",
            ),
            models.CheckConstraint(
                condition=Q(description__regex=NON_BLANK_DB_REGEX),
                name="invoice_line_description_not_blank",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0), name="invoice_line_quantity_positive"
            ),
            models.CheckConstraint(
                condition=Q(unit_price__gte=0), name="invoice_line_price_non_negative"
            ),
            models.CheckConstraint(
                condition=Q(discount_percent__gte=0, discount_percent__lte=100),
                name="invoice_line_discount_range",
            ),
            models.CheckConstraint(
                condition=Q(amount__gte=0), name="invoice_line_amount_non_negative"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.invoice_id}/{self.line_no} {self.amount}"


# Facturas de compra (función 6b): en su propio módulo, misma app y mismas migraciones.
# Se importan aquí para que Django los registre con la app y para importarlos desde
# ``apps.invoicing.models`` como los de venta.
from .purchase_models import (  # noqa: E402, F401
    PurchaseInvoice,
    PurchaseInvoiceAttachment,
    PurchaseInvoiceLine,
    PurchaseInvoiceSequence,
    PurchaseInvoiceStatus,
    PurchasingSettings,
)
