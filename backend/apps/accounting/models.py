"""Plan de cuentas y asientos de partida doble.

Garantías en la base de datos (migración 0002), además de en los servicios:
- RLS por empresa en todas las tablas.
- Claves foráneas compuestas (company_id, id): nada apunta a otra empresa.
- Asientos y líneas inmutables (sin UPDATE/DELETE/TRUNCATE para la aplicación + triggers).
- Partida doble: un constraint trigger diferido comprueba al confirmar la transacción
  que cada asiento tiene al menos 2 líneas y Σ Debe = Σ Haber.
- Solo se contabiliza en cuentas activas, sin subcuentas y que admiten movimientos
  (``allows_posting``, migración 0013); las reversiones, también en cuentas desactivadas
  que ya estaban en el asiento original (migración 0007).
- Asientos cerrados (migración 0007): el asiento declara ``line_count`` al crearse y
  solo admite las líneas 1..line_count; al confirmar debe tener exactamente esas.
- Las cuentas no se borran; su código y su empresa no cambian.
- Diarios (migraciones 0010-0012): cada asiento pertenece a un diario; numeración sin
  huecos por empresa, diario y año; no se contabiliza en un diario desactivado (salvo
  reversiones, que van al diario del original); los diarios no se borran y su código
  no cambia.
- Fechas (migración 0012): ni la fecha del asiento ni la del justificante pueden ser
  posteriores a hoy en Africa/Malabo.
- Justificante obligatorio (``document_reference``), también en las reversiones (cada
  una lleva el suyo).
- Número de registro (``registration_number``, migración 0012; por ejercicio desde la
  0021): correlativo sin huecos por empresa y EJERCICIO, común a todos los diarios.
  Número de contabilización (``posting_number``, 0021): correlativo por empresa, sin
  reinicio, interno (foto fija de los informes).
- Corrección por storno (migración 0021): la reversión repite las líneas del original en
  la misma columna con los importes en negativo; solo sus líneas (``is_storno``) pueden
  ser negativas.
- Terceros (migración 0018, función 5): una línea lleva tercero si y solo si su cuenta lo
  exige (``Account.requires_party``); el tercero es de la misma empresa y está activo
  (salvo en reversiones que lo copian del original), y la reversión copia el tercero de
  cada línea.
- Ejercicios y periodos (migración 0017, función 4a): ejercicios contiguos e inmutables
  con periodos mensuales que los cubren exactamente; solo se contabiliza (también las
  reversiones) con fecha en un periodo abierto; un periodo cerrado no cambia y los
  cierres van en orden cronológico.
"""

import datetime
from decimal import Decimal

from django.core.validators import RegexValidator
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from apps.core.models import Currency, TenantModel, User
from apps.core.text import NON_BLANK_DB_REGEX

# NUMERIC(20, 2): hasta 10^18 con 2 decimales. La escala real depende de la moneda
# (ISO 4217: XAF 0 decimales; EUR y USD 2) y se valida en el servicio y en la base.
AMOUNT_DIGITS = 20
AMOUNT_DECIMALS = 2
ZERO = Decimal("0")
# Máximo de líneas por asiento (decisión del usuario, protección técnica: tamaño de las
# peticiones, de la auditoría y de las comprobaciones de los triggers). También en la BD.
MAX_ENTRY_LINES = 500

code_validator = RegexValidator(r"^[0-9]+$", _("El código solo puede contener dígitos."))

# Código de diario: 2 a 5 letras mayúsculas o dígitos, empezando por letra (VEN, OD, BAN1).
JOURNAL_CODE_REGEX = r"^[A-Z][A-Z0-9]{1,4}$"
journal_code_validator = RegexValidator(
    JOURNAL_CODE_REGEX,
    _("El código del diario tiene de 2 a 5 letras mayúsculas o dígitos y empieza por letra."),
)
# Diario que se crea con cada empresa. Es una convención, no una norma: los demás
# diarios los crea cada empresa.
DEFAULT_JOURNAL_CODE = "OD"
DEFAULT_JOURNAL_NAME = "Operaciones diversas"
DOCUMENT_REFERENCE_MAX_LENGTH = 100
# Justificante que la migración 0011 puso a los asientos anteriores a los diarios. Los
# servicios lo rechazan en asientos nuevos: solo identifica asientos migrados.
LEGACY_DOCUMENT_REFERENCE = "Sin justificante (asiento anterior a los diarios)"
# Justificante reservado a los asientos de las facturas de venta (función 6a, decisión
# del usuario): el número de la factura, ``FV-AAAA-NNNNNN`` (forma exacta). Un asiento
# manual o una reversión no puede usarlo ni sus variantes de forma completa (D-096: año de
# 4 cifras y número de 6 o más, sin distinguir mayúsculas, con otros separadores o sin
# ellos, guiones Unicode: ``services.looks_like_invoice_reference``); la emisión sí
# (``post_invoice_entry``).
# También en la base (constraint trigger diferido ``accounting_invoice_reference_reserved``,
# migración 0019).
INVOICE_REFERENCE_REGEX = r"^FV-[0-9]{4}-[0-9]{6,}$"
# Al menos un carácter visible: ni espacios, ni controles, ni rellenos invisibles
# (``apps.core.text.NON_BLANK_DB_REGEX``; CHECK actualizado en la migración 0018).
DOCUMENT_REFERENCE_DB_REGEX = NON_BLANK_DB_REGEX


class Account(TenantModel):
    """Cuenta del plan contable de una empresa.

    La jerarquía se deduce del código: el padre es la cuenta existente cuyo código es
    el prefijo más largo. La estructura de códigos del SYSCOHADA (clases, longitudes)
    está POR VERIFICAR: aquí solo se exige que sean dígitos.
    """

    code = models.CharField(_("código"), max_length=20, validators=[code_validator])
    name = models.CharField(_("nombre"), max_length=200)
    parent = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="children"
    )
    is_active = models.BooleanField(_("activa"), default=True)
    # False: cuenta solo de agrupación (las de la plantilla del plan): no admite líneas de
    # asiento aunque no tenga subcuentas. Lo exigen el servicio y la base (migración 0013).
    # Solo pasa a False si la cuenta no tiene movimientos; a True, siempre.
    allows_posting = models.BooleanField(_("admite movimientos"), default=True, db_default=True)
    # Contabilidad auxiliar (función 5, decisión del usuario): True = toda línea en esta
    # cuenta lleva un tercero (cuentas colectivas de clientes, proveedores...); False =
    # ninguna lo lleva. Lo fija el administrador y lo exigen el servicio y la base
    # (accounting_line_guard, accounting_account_guard; migración 0018). Solo cambia si
    # las líneas existentes ya cumplen el valor nuevo.
    requires_party = models.BooleanField(_("exige tercero"), default=False, db_default=False)
    created_at = models.DateTimeField(_("creada"), auto_now_add=True)

    class Meta:
        verbose_name = _("cuenta")
        verbose_name_plural = _("cuentas")
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="account_unique_code"),
            # Destino de las claves foráneas compuestas (company_id, id).
            models.UniqueConstraint(fields=["company", "id"], name="account_unique_company_id"),
            models.CheckConstraint(
                condition=Q(code__regex=r"^[0-9]+$"), name="account_code_digits"
            ),
            models.CheckConstraint(condition=~Q(parent=F("id")), name="account_not_own_parent"),
        ]
        indexes = [
            # Subárbol por prefijo (``code LIKE '60%'``) en los informes (función 3). El
            # índice único (company, code) usa la intercalación de la base y no sirve para
            # LIKE salvo con la intercalación C; varchar_pattern_ops (code es varchar) sí.
            models.Index(
                fields=["company", "code"],
                name="account_code_prefix",
                opclasses=["int8_ops", "varchar_pattern_ops"],
            ),
        ]

    def __str__(self) -> str:
        return f"{self.code} {self.name}"


class Journal(TenantModel):
    """Diario contable (ventas, compras, bancos, operaciones diversas...).

    Cada diario tiene su propia serie de numeración por año: ``VEN-2026-000001``. El
    código forma parte del número visible de los asientos, así que no cambia (trigger);
    el nombre sí. No se borra: se desactiva.
    """

    code = models.CharField(_("código"), max_length=5, validators=[journal_code_validator])
    name = models.CharField(_("nombre"), max_length=100)
    is_active = models.BooleanField(_("activo"), default=True)
    created_at = models.DateTimeField(_("creado"), auto_now_add=True)

    class Meta:
        verbose_name = _("diario")
        verbose_name_plural = _("diarios")
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="journal_unique_code"),
            # Destino de las claves foráneas compuestas (company_id, id).
            models.UniqueConstraint(fields=["company", "id"], name="journal_unique_company_id"),
            models.CheckConstraint(
                condition=Q(code__regex=JOURNAL_CODE_REGEX), name="journal_code_format"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.code} {self.name}"


def format_entry_number(journal_code: str, year: int, sequence_number: int) -> str:
    """Número visible de un asiento: ``{diario}-{año}-{número de 6 cifras}``."""
    return f"{journal_code}-{year}-{sequence_number:06d}"


class Sequence(TenantModel):
    """Contador correlativo sin huecos por empresa y serie. Asientos: una serie por
    diario y año, ``journal_entry:{journal_id}:{año}`` (p. ej. ``journal_entry:7:2026``).

    Se incrementa en la misma transacción que el documento: si esta se deshace, el
    número también. Las transacciones concurrentes esperan al bloqueo de la fila.
    """

    key = models.CharField(_("serie"), max_length=50)
    last_value = models.BigIntegerField(_("último número"), default=0)

    class Meta:
        verbose_name = _("secuencia")
        verbose_name_plural = _("secuencias")
        constraints = [
            models.UniqueConstraint(fields=["company", "key"], name="sequence_unique_key"),
            models.CheckConstraint(condition=Q(last_value__gte=0), name="sequence_non_negative"),
        ]

    def __str__(self) -> str:
        return f"{self.key}: {self.last_value}"


class JournalEntry(TenantModel):
    """Asiento contable. Se crea ya contabilizado y es inmutable: se corrige revirtiéndolo
    (storno en negativo por línea, total o parcial desde la migración 0023).

    Tres numeraciones sin huecos:
    - ``number``: por empresa, diario y año (``OD-2026-000001``).
    - ``registration_number``: por empresa y EJERCICIO (``fiscal_year``), común a todos
      los diarios; vuelve a 1 al empezar cada ejercicio (un primer ejercicio de 18 meses
      es una sola serie). Respuesta del contador (P9, 15-12-2026), que sustituye D-023.
      POR VERIFICAR (segunda consulta, 2.1 a 2.4): si el reinicio es al empezar el
      ejercicio o el 1 de enero, si el número lleva el año y si el ejercicio en curso
      puede conservar la serie anterior.
      El orden de registro es (ejercicio, número). Los asientos anteriores a la 0021
      conservan el número que tenían (serie continua de la empresa, sin renumerar): en un
      ejercicio con asientos de antes de la 0021 la serie no empieza necesariamente en 1
      y puede tener saltos si se contabilizó en dos ejercicios a la vez.
    - ``posting_number``: por empresa, común a todo y sin reinicio (la serie que antes
      era ``registration_number``; en los asientos anteriores a la 0021 es igual a él).
      Interno: orden absoluto de contabilización, foto fija de los informes
      (``reports.Snapshot``).
    """

    journal = models.ForeignKey(
        Journal, on_delete=models.PROTECT, related_name="+", verbose_name=_("diario")
    )
    # Ejercicio que contiene ``date``: lo fija el servicio y la base lo comprueba
    # (accounting_entry_number_guard). FK compuesta (company, fiscal_year) en la base.
    fiscal_year = models.ForeignKey(
        "FiscalYear",
        on_delete=models.PROTECT,
        related_name="+",
        db_index=False,
        verbose_name=_("ejercicio"),
    )
    registration_number = models.PositiveIntegerField(_("número de registro"))
    posting_number = models.PositiveIntegerField(_("número de contabilización"))
    year = models.PositiveSmallIntegerField(_("año"))
    sequence_number = models.PositiveIntegerField(_("número"))
    date = models.DateField(_("fecha"))
    # Solo cuando la fecha real pertenece a un periodo ya cerrado.
    operation_date = models.DateField(_("fecha de operación"), null=True, blank=True)
    description = models.CharField(_("concepto"), max_length=255)
    # Justificante (factura, recibo, extracto...): obligatorio. La reversión hereda el
    # del asiento original (lo exige la base).
    document_reference = models.CharField(
        _("referencia del justificante"), max_length=DOCUMENT_REFERENCE_MAX_LENGTH
    )
    document_date = models.DateField(_("fecha del justificante"), null=True, blank=True)
    # Número de líneas, fijado por el servicio al crear el asiento. La base rechaza
    # líneas con line_no fuera de 1..line_count (asiento cerrado) y comprueba al
    # confirmar que tiene exactamente line_count líneas. Inmutable, como todo el asiento.
    line_count = models.PositiveSmallIntegerField(_("número de líneas"))
    is_partial = models.BooleanField(_("storno parcial"), default=False, db_default=False)
    reversal_of = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("revierte a"),
    )
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(_("creado"), auto_now_add=True)

    class Meta:
        verbose_name = _("asiento")
        verbose_name_plural = _("asientos")
        ordering = ["year", "journal_id", "sequence_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "journal", "year", "sequence_number"],
                name="entry_unique_number",
            ),
            models.UniqueConstraint(fields=["company", "id"], name="entry_unique_company_id"),
            # Un asiento solo se puede revertir una vez. El servicio identifica esta
            # restricción por su nombre: no renombrarla sin cambiar reverse_entry.
            models.UniqueConstraint(
                fields=["company", "reversal_of"],
                condition=Q(is_partial=False),
                name="entry_reversed_once",
            ),
            models.CheckConstraint(
                condition=Q(is_partial=False) | Q(reversal_of__isnull=False),
                name="partial_requires_original",
            ),
            models.CheckConstraint(condition=Q(line_count__gte=2), name="entry_line_count_min"),
            models.CheckConstraint(
                condition=Q(line_count__lte=MAX_ENTRY_LINES), name="entry_line_count_max"
            ),
            models.CheckConstraint(
                condition=Q(sequence_number__gte=1), name="entry_number_positive"
            ),
            models.CheckConstraint(
                condition=~Q(reversal_of=F("id")), name="entry_not_reversal_of_itself"
            ),
            # Justificante no vacío: al menos un carácter visible.
            models.CheckConstraint(
                condition=Q(document_reference__regex=DOCUMENT_REFERENCE_DB_REGEX),
                name="entry_document_reference",
            ),
            # Número de registro por ejercicio (migración 0021, sustituye a la única por
            # empresa). Su índice sirve también al orden (ejercicio, número).
            models.UniqueConstraint(
                fields=["company", "fiscal_year", "registration_number"],
                name="entry_unique_registration",
            ),
            models.CheckConstraint(
                condition=Q(registration_number__gte=1), name="entry_registration_positive"
            ),
            models.UniqueConstraint(
                fields=["company", "posting_number"], name="entry_unique_posting"
            ),
            models.CheckConstraint(
                condition=Q(posting_number__gte=1), name="entry_posting_positive"
            ),
        ]
        indexes = [
            # Informes (función 3): libro diario general por rango de fechas en orden
            # cronológico y de registro, y filtro de fechas del mayor y del balance.
            models.Index(
                fields=["company", "date", "registration_number"], name="entry_company_date_reg"
            ),
        ]

    @property
    def number(self) -> str:
        """Necesita el diario (usar ``select_related("journal")`` en listados)."""
        return format_entry_number(self.journal.code, self.year, self.sequence_number)

    def __str__(self) -> str:
        return f"{self.number} {self.description}"


class JournalEntryLine(TenantModel):
    """Línea de asiento. Debe y Haber en la moneda base de la empresa; opcionalmente,
    el importe en moneda extranjera y el tipo de cambio aplicado (informativos: el
    cuadre siempre se comprueba en moneda base).

    Signo (migración 0021, storno): en un asiento normal, un solo lado positivo; en una
    corrección (storno, ``is_storno``), un solo lado NEGATIVO, en la misma columna que la
    línea del original, y también ``amount_currency`` negativo. ``is_storno`` copia en la
    línea si su asiento es una reversión (``reversal_of``), porque una CHECK de la línea
    no ve el asiento: lo fija el servicio y la base exige que coincida
    (``accounting_line_guard``). Las reversiones anteriores a la 0021 (Debe y Haber
    intercambiados, importes positivos) tienen ``is_storno = False``: son válidas como
    histórico y se distinguen por su forma."""

    entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="lines")
    original_line_no = models.PositiveSmallIntegerField(_("línea de origen"), null=True)
    is_storno = models.BooleanField(_("línea de storno"), default=False, db_default=False)
    line_no = models.PositiveSmallIntegerField(_("línea"))
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    debit = models.DecimalField(
        _("debe"), max_digits=AMOUNT_DIGITS, decimal_places=AMOUNT_DECIMALS, default=ZERO
    )
    credit = models.DecimalField(
        _("haber"), max_digits=AMOUNT_DIGITS, decimal_places=AMOUNT_DECIMALS, default=ZERO
    )
    description = models.CharField(_("concepto"), max_length=255, blank=True)
    # NULL (no "") cuando no hay moneda extranjera: la CHECK exige los tres campos o ninguno.
    currency = models.CharField(  # noqa: DJ001
        _("moneda"), max_length=3, choices=Currency.choices, null=True, blank=True
    )
    amount_currency = models.DecimalField(
        _("importe en moneda"),
        max_digits=AMOUNT_DIGITS,
        decimal_places=AMOUNT_DECIMALS,
        null=True,
        blank=True,
    )
    # Unidades de moneda BASE por unidad de ``currency``: importe en moneda base ≈
    # amount_currency × exchange_rate. No se valida esa coherencia ni el redondeo
    # (POR VERIFICAR, art. 50-58 AUDCIF).
    exchange_rate = models.DecimalField(
        _("tipo de cambio"), max_digits=18, decimal_places=8, null=True, blank=True
    )
    # Tercero (contabilidad auxiliar, función 5): obligatorio si la cuenta exige tercero
    # (``Account.requires_party``) y prohibido si no. FK compuesta (company, party) en la
    # base: nunca de otra empresa. Sin índice propio: lo cubre ``line_company_party_entry``.
    party = models.ForeignKey(
        "parties.Party",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        db_index=False,
        verbose_name=_("tercero"),
    )

    class Meta:
        verbose_name = _("línea de asiento")
        verbose_name_plural = _("líneas de asiento")
        ordering = ["entry_id", "line_no"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "entry", "line_no"], name="line_unique_number"
            ),
            models.CheckConstraint(condition=Q(line_no__gte=1), name="line_no_positive"),
            # Signo (0021): importes >= 0 en las líneas normales y <= 0 en las de storno.
            models.CheckConstraint(
                condition=Q(original_line_no__isnull=True) | Q(is_storno=True),
                name="original_line_only_on_storno",
            ),
            models.CheckConstraint(
                condition=(Q(is_storno=False) & Q(debit__gte=0) & Q(credit__gte=0))
                | (Q(is_storno=True) & Q(debit__lte=0) & Q(credit__lte=0)),
                name="line_amounts_sign",
            ),
            # Exactamente uno de Debe o Haber es distinto de cero: positivo en las líneas
            # normales, negativo en las de storno.
            models.CheckConstraint(
                condition=(
                    Q(is_storno=False)
                    & ((Q(debit__gt=0) & Q(credit=0)) | (Q(debit=0) & Q(credit__gt=0)))
                )
                | (
                    Q(is_storno=True)
                    & ((Q(debit__lt=0) & Q(credit=0)) | (Q(debit=0) & Q(credit__lt=0)))
                ),
                name="line_one_side",
            ),
            # Moneda extranjera: los tres campos juntos o ninguno.
            models.CheckConstraint(
                condition=(
                    Q(currency__isnull=True)
                    & Q(amount_currency__isnull=True)
                    & Q(exchange_rate__isnull=True)
                )
                | (
                    # isnull=False explícito: con NULL, "x > 0" da NULL y Postgres
                    # daría la CHECK por cumplida.
                    Q(currency__isnull=False)
                    & Q(amount_currency__isnull=False)
                    & Q(exchange_rate__isnull=False)
                    & Q(currency__in=Currency.values)
                    # Con el signo de la línea: negativo en el storno (0021).
                    & (
                        (Q(is_storno=False) & Q(amount_currency__gt=0))
                        | (Q(is_storno=True) & Q(amount_currency__lt=0))
                    )
                    & Q(exchange_rate__gt=0)
                ),
                name="line_foreign_currency_complete",
            ),
        ]
        indexes = [
            # Informes (función 3): líneas de una cuenta (libro mayor, balance) con su
            # asiento, sin recorrer las de toda la empresa.
            models.Index(fields=["company", "account", "entry"], name="line_company_account_entry"),
            # Mayor y balance auxiliares (función 5): líneas de un tercero.
            models.Index(
                fields=["company", "party", "entry"],
                name="line_company_party_entry",
                condition=Q(party__isnull=False),
            ),
        ]

    def __str__(self) -> str:
        return f"{self.entry_id}/{self.line_no} {self.account_id} D{self.debit} H{self.credit}"


# --------------------------------------------------------------------------- ejercicios


class FiscalYear(TenantModel):
    """Ejercicio contable (exercice) de una empresa (función 4a).

    Reglas (decisión del usuario, AUDCIF art. 7, POR VERIFICAR en
    ``docs/normativa/ejercicio-cierre-audcif.md``):
    - Todo ejercicio va del 1 de enero al 31 de diciembre, salvo el PRIMERO de la
      empresa, que empieza en la fecha que elija el administrador y termina el 31 de
      diciembre de ese año; si empieza en el segundo semestre (julio a diciembre) puede
      terminar el 31 de diciembre del año siguiente (ejercicio largo, opcional, POR
      VERIFICAR), con hasta 18 periodos.
    - Los siguientes se crean en orden, sin huecos ni solapes: inicio = fin del anterior
      + 1 día. No se crea ninguno anterior al primero.
    - Fechas inmutables; no se borra (sin UPDATE ni DELETE para la aplicación + triggers).

    Numeración de asientos: el número visible sigue siendo por diario y AÑO NATURAL
    (``CODE-YYYY-NNNNNN``): un primer ejercicio largo abarca dos series de cada diario
    (si debe ser por ejercicio: POR VERIFICAR). El número de registro
    (``JournalEntry.registration_number``) sí es por ejercicio desde la 0021 (P9 del
    contador): vuelve a 1 en cada ejercicio, también en uno de 18 meses (una sola serie).

    Garantías en la base (migración 0017): contigüidad y forma de las fechas (trigger
    ``accounting_fiscal_year_guard``, que bloquea la empresa para serializar las altas)
    y periodos que cubren exactamente el ejercicio (constraint trigger diferido
    ``accounting_fiscal_year_tiled``).
    """

    start_date = models.DateField(_("inicio"))
    end_date = models.DateField(_("fin"))
    created_at = models.DateTimeField(_("creado"), auto_now_add=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")

    class Meta:
        verbose_name = _("ejercicio")
        verbose_name_plural = _("ejercicios")
        ordering = ["start_date"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "start_date"], name="fiscal_year_unique_start"
            ),
            # Destino de las claves foráneas compuestas (company_id, id).
            models.UniqueConstraint(fields=["company", "id"], name="fiscal_year_unique_company_id"),
            models.CheckConstraint(
                condition=Q(end_date__gte=F("start_date")), name="fiscal_year_dates_ordered"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.start_date.isoformat()} / {self.end_date.isoformat()}"


class StatementNote(TenantModel):
    """Texto de una nota a los estados financieros (función 9.5). Solo inserción: una fila
    por cambio y la de mayor ``version`` es la vigente. ``2A`` es la declaración de
    conformidad con el SYSCOHADA y no lleva texto."""

    fiscal_year = models.ForeignKey(FiscalYear, on_delete=models.PROTECT, related_name="notes")
    section = models.CharField(max_length=4)
    version = models.PositiveIntegerField()
    text = models.CharField(max_length=5000, blank=True)
    declared = models.BooleanField(default=False)
    # Huella de las cifras y los textos declarados: si cambian, la declaración caduca.
    basis = models.CharField(max_length=64, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    author = models.CharField(max_length=254)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["company", "fiscal_year", "section", "version"],
                name="statement_note_version",
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1), name="statement_note_version_positive"
            ),
            models.CheckConstraint(
                condition=Q(section="2A", text="") | (~Q(section="2A") & Q(declared=False)),
                name="statement_note_declaration",
            ),
            models.CheckConstraint(
                condition=Q(basis="") | Q(declared=True), name="statement_note_basis"
            ),
        ]


def close_deadline(end_date: datetime.date) -> datetime.date:
    """Último día del trimestre siguiente al de ``end_date`` (AUDCIF
    art. 22; ver ``AccountingPeriod.close_deadline``)."""
    quarter_end_month = ((end_date.month - 1) // 3 + 2) * 3  # 6, 9, 12 o 15
    year = end_date.year + (quarter_end_month - 1) // 12
    month = (quarter_end_month - 1) % 12 + 1
    following = datetime.date(year + month // 12, month % 12 + 1, 1)
    return following - datetime.timedelta(days=1)


def close_overdue_cutoff(today: datetime.date) -> datetime.date:
    """Un periodo sin cerrar está fuera de plazo si su ``end_date`` es anterior a esta
    fecha: el primer día del trimestre anterior al de ``today``. Equivale a
    ``close_deadline(end_date) < today`` y permite filtrar en la base."""
    quarter_start_month = (today.month - 1) // 3 * 3 + 1
    month = quarter_start_month - 3
    year = today.year
    if month < 1:
        month += 12
        year -= 1
    return datetime.date(year, month, 1)


class PeriodStatus(models.TextChoices):
    """Estado de un periodo (decisión del usuario):
    - ``open`` <-> ``locked``: bloqueo y desbloqueo por el administrador.
    - ``open``/``locked`` -> ``closed``: clôture informatique (AUDCIF art. 22, POR
      VERIFICAR), definitiva. Un periodo cerrado no vuelve a cambiar.
    Solo se contabiliza en periodos ``open``."""

    OPEN = "open", _("Abierto")
    LOCKED = "locked", _("Bloqueado")
    CLOSED = "closed", _("Cerrado")


class AccountingPeriod(TenantModel):
    """Periodo mensual de un ejercicio. El primero del primer ejercicio puede ser parcial
    (de la fecha de inicio al fin de ese mes).

    Los crea el servicio con el ejercicio y su estructura no cambia: la aplicación solo
    puede hacer UPDATE de ``status``, ``status_changed_at`` y ``status_changed_by``, y un
    trigger (``accounting_period_guard``) exige las transiciones válidas y el orden
    cronológico de los cierres. No se borran.
    """

    fiscal_year = models.ForeignKey(
        FiscalYear, on_delete=models.PROTECT, related_name="periods", verbose_name=_("ejercicio")
    )
    start_date = models.DateField(_("inicio"))
    end_date = models.DateField(_("fin"))
    status = models.CharField(
        _("estado"), max_length=10, choices=PeriodStatus.choices, default=PeriodStatus.OPEN
    )
    status_changed_at = models.DateTimeField(_("cambio de estado"), null=True, blank=True)
    status_changed_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )

    class Meta:
        verbose_name = _("periodo")
        verbose_name_plural = _("periodos")
        ordering = ["start_date"]
        constraints = [
            # Un periodo por fecha de inicio y empresa. La búsqueda "periodo que contiene
            # la fecha del asiento" usa este índice.
            models.UniqueConstraint(fields=["company", "start_date"], name="period_unique_start"),
            models.UniqueConstraint(fields=["company", "id"], name="period_unique_company_id"),
            models.CheckConstraint(
                condition=Q(end_date__gte=F("start_date")), name="period_dates_ordered"
            ),
            models.CheckConstraint(
                condition=Q(status__in=PeriodStatus.values), name="period_status_valid"
            ),
            # Quién y cuándo cambió el estado: los dos o ninguno (recién creado).
            models.CheckConstraint(
                condition=Q(status_changed_at__isnull=True, status_changed_by__isnull=True)
                | Q(status_changed_at__isnull=False, status_changed_by__isnull=False),
                name="period_status_change_complete",
            ),
        ]

    @property
    def label(self) -> str:
        """``AAAA-MM`` (hay como mucho un periodo por mes y empresa)."""
        return f"{self.start_date.year:04d}-{self.start_date.month:02d}"

    @property
    def close_deadline(self):
        """Fecha límite orientativa del cierre: último día del trimestre SIGUIENTE al que
        contiene ``end_date`` (p. ej. un periodo de febrero: 30 de junio).

        AUDCIF art. 22, 3.º (p. 22 del texto oficial): cierre al menos trimestral, «au plus
        tard à la fin du trimestre qui suit la fin de chaque période considérée». Solo es
        un indicador calculado (decisión del usuario): nada se cierra automáticamente.
        """
        return close_deadline(self.end_date)

    def is_close_overdue(self, today) -> bool:
        """Sin cerrar y con la fecha límite de cierre ya pasada (``today`` en Malabo)."""
        return self.status != PeriodStatus.CLOSED and self.close_deadline < today

    def __str__(self) -> str:
        return f"{self.start_date.isoformat()} / {self.end_date.isoformat()} ({self.status})"


class PeriodStatusChange(TenantModel):
    """Historial de cambios de estado de un periodo, escrito SOLO por la base: el trigger
    AFTER UPDATE ``accounting_period_status_history`` del periodo inserta una fila por
    cada cambio (migración 0017). Inmutable (solo inserción); el rol de la aplicación no
    puede insertar directamente (``accounting_period_status_change_guard`` exige que la
    inserción venga de un trigger y que cuadre con el periodo). Complementa el AuditLog
    del servicio: este historial existe aunque el cambio se haga por SQL directo.
    """

    period = models.ForeignKey(
        AccountingPeriod, on_delete=models.PROTECT, related_name="status_changes"
    )
    old_status = models.CharField(_("estado anterior"), max_length=10, choices=PeriodStatus.choices)
    new_status = models.CharField(_("estado nuevo"), max_length=10, choices=PeriodStatus.choices)
    changed_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    changed_at = models.DateTimeField(_("fecha"))

    class Meta:
        db_table = "accounting_period_status_change"
        verbose_name = _("cambio de estado de periodo")
        verbose_name_plural = _("cambios de estado de periodo")
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(old_status__in=PeriodStatus.values)
                & Q(new_status__in=PeriodStatus.values)
                & ~Q(old_status=F("new_status")),
                name="period_status_change_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.period_id}: {self.old_status} -> {self.new_status}"
