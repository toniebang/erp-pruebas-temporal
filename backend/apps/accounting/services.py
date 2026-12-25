"""Servicios de contabilidad. Toda la lógica de negocio va aquí, no en vistas ni serializers.

Todos exigen una empresa activa (``company_context``) y se ejecutan en una transacción.
Las mismas reglas se comprueban también en Postgres (ver migraciones 0002, 0004 y 0007).

Autorización (defensa en profundidad, además de la API): todo servicio que modifica
datos exige que ``user`` tenga membresía activa en la empresa activa con un rol de
``apps.accounting.permissions`` (``require_company_role``). Se comprueba también el
rol, no solo la membresía: el rol es una regla de negocio ("quién puede contabilizar")
y cualquier llamante (API, comando, tarea futura) debe cumplirla. Sin usuario no se
contabiliza: los procesos del sistema que lo necesiten tendrán que diseñarse aparte.

REGLA DE BLOQUEOS: no hacer UPDATE de ``core_company`` (ni ``select_for_update`` de la
empresa) en una transacción que contabiliza. Contabilizar bloquea la empresa en modo
compartido (``_lock_company_for_entry`` y el trigger ``accounting_entry_company_lock``);
si después la misma transacción pide el bloqueo exclusivo de la fila y otra transacción
también contabiliza, ambas se esperan mutuamente (interbloqueo FOR SHARE -> exclusivo).
``change_base_currency`` va siempre en su propia transacción, sin asientos.
Orden de bloqueos al contabilizar: empresa -> periodo -> diario -> cuentas -> terceros ->
número de contabilización (serie única de la empresa, ``entry_posting``) -> número de
registro (serie del ejercicio) -> serie del diario. La serie única va primero: así todas
las transacciones que contabilizan en una empresa se serializan y toman las series en el
mismo orden, y no pueden interbloquearse. El periodo (función 4a) se
bloquea FOR SHARE justo después de la empresa, igual que en los triggers
(``accounting_entry_company_lock`` y después ``accounting_entry_fiscal_period``); cambiar
su estado (``change_period_status``) solo bloquea el periodo (FOR NO KEY UPDATE), y crear
un ejercicio solo la empresa (FOR NO KEY UPDATE): ninguno de los dos espera a la vez a
otro bloqueo del orden, así que no hay ciclo.

NUNCA SUBIR UN BLOQUEO dentro de una transacción (vale para empresa, periodos y
ejercicios): si una transacción ya tiene una fila FOR SHARE (p. ej. el periodo o la
empresa al contabilizar) y después pide FOR NO KEY UPDATE / UPDATE de la misma fila,
dos transacciones iguales se interbloquean. En particular, los futuros asientos de
cierre de la función 4b (regularización y cierre del ejercicio) deben tomar PRIMERO el
bloqueo exclusivo del periodo o de la empresa y contabilizar después, o bien
contabilizar y cambiar el estado en transacciones separadas; nunca contabilizar
(FOR SHARE) y luego cerrar el periodo en la misma transacción.

TERCEROS (función 5): las cuentas y los terceros de las líneas se bloquean FOR SHARE (todas
las cuentas por id y después todos los terceros por id; el trigger accounting_line_guard,
cuenta y tercero de cada línea, ya los encuentra bloqueados). Desactivar o editar un
tercero (``apps.parties.services``) solo bloquea el tercero (FOR NO KEY UPDATE) y cambiar
``requires_party`` solo la cuenta (FOR UPDATE): ninguno espera a la vez a otro bloqueo del
orden, así que no hay ciclo.

EJERCICIOS Y PERIODOS (función 4a): solo se contabiliza (también las reversiones) con
fecha dentro de un periodo ``open`` de la empresa; lo exigen el servicio
(``_lock_open_period``) y el trigger ``accounting_entry_fiscal_period``.

FECHAS: "hoy" es la fecha actual en ``settings.TIME_ZONE`` (Africa/Malabo), calculada
por Postgres con ``now()`` (inicio de la transacción), igual que el trigger
``accounting_entry_guard``: servicio y base no pueden discrepar a medianoche.
"""

from __future__ import annotations

import datetime
import re
import unicodedata
from dataclasses import dataclass, replace
from decimal import ROUND_DOWN, Decimal

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Exists, OuterRef, Sum
from django.db.models.functions import Now

from apps.core import audit
from apps.core.exceptions import DomainError, NotAuthorizedError
from apps.core.models import AuditAction, Company, Currency, User
from apps.core.permissions import require_company_role
from apps.core.tenancy import company_context, require_current_company_id
from apps.core.text import has_control_chars
from apps.parties.models import Party

from . import chart_templates, permissions
from .models import (
    DEFAULT_JOURNAL_CODE,
    DEFAULT_JOURNAL_NAME,
    DOCUMENT_REFERENCE_MAX_LENGTH,
    INVOICE_REFERENCE_REGEX,
    JOURNAL_CODE_REGEX,
    LEGACY_DOCUMENT_REFERENCE,
    MAX_ENTRY_LINES,
    ZERO,
    Account,
    AccountingPeriod,
    FiscalYear,
    Journal,
    JournalEntry,
    JournalEntryLine,
    PeriodStatus,
)

# Justificantes reservados a los asientos de factura (ver models.INVOICE_REFERENCE_REGEX).
_INVOICE_REFERENCE_RE = re.compile(INVOICE_REFERENCE_REGEX)
# Forma completa de un número de factura (D-096, sustituye en parte a D-095): tras
# normalizar (NFKC, sin distinguir mayúsculas, guiones Unicode -> "-", sin espacios en los
# extremos), "fv", separadores opcionales, año de 4 cifras, separadores opcionales y número
# de 6 o más cifras. Como los separadores son opcionales, "fv" seguido de 10 o más cifras
# también es forma completa ("fv2026000123"). "FV2026-123", "FV12345", "FV-2025-7" o
# "fv 2026 45" pasan. Un asiento manual o una reversión no puede usar la forma completa.
# ``re.ASCII`` para que \d y \s sean solo ASCII, como en la base. La base (accounting
# 0019) aplica la misma regla pero sin NFKC y quitando solo espacios en los extremos: el
# servicio es algo más estricto (p. ej., cifras de ancho completo); no son idénticas.
_INVOICE_LOOKALIKE_RE = re.compile(r"^fv[\s\-_./]*\d{4}[\s\-_./]*\d{6,}$", re.ASCII)
_UNICODE_DASHES = dict.fromkeys(
    (*range(0x2010, 0x2016), 0x2212), "-"
)  # guiones U+2010-U+2015 y signo menos U+2212


def looks_like_invoice_reference(reference: str) -> bool:
    """¿Se parece ``reference`` a un número de factura de venta (reservado)?"""
    text = unicodedata.normalize("NFKC", reference).casefold().translate(_UNICODE_DASHES)
    return bool(_INVOICE_LOOKALIKE_RE.fullmatch(text.strip()))


# Decimales por moneda según ISO 4217.
CURRENCY_DECIMALS = {Currency.XAF: 0, Currency.EUR: 2, Currency.USD: 2}
MAX_AMOUNT = Decimal("1e18") - Decimal("0.01")  # límite de NUMERIC(20, 2)
# Serie de numeración de asientos: una por diario y año (la base lo exige con el mismo
# formato en accounting_entry_number_guard y accounting_sequence_used).
ENTRY_SERIES = "journal_entry:{journal_id}:{year}"
# Serie del número de contabilización: una por empresa, común a todos los diarios y sin
# reinicio (la que hasta la migración 0021 era la del número de registro). Se toma la
# primera: serializa las contabilizaciones de la empresa (foto fija de los informes).
POSTING_SERIES = "entry_posting"
# Serie del número de registro: una por empresa y EJERCICIO, común a todos los diarios
# (P9 del contador, sustituye D-023). La base exige el mismo formato
# (accounting_entry_number_guard y accounting_sequence_used, migración 0021).
REGISTRATION_SERIES = "entry_registration:{fiscal_year_id}"
RATE_DECIMALS = 8
MAX_RATE = Decimal("1e10")  # límite de NUMERIC(18, 8)
DEFERRED_CHECKS = "accounting_entry_balanced, accounting_line_balanced, accounting_sequence_used"
# Periodos que cubren exactamente el ejercicio (constraint trigger diferido, migración 0017).
FISCAL_YEAR_DEFERRED_CHECKS = "accounting_fiscal_year_tiled"
# Restricción única que impide revertir dos veces un asiento (ver models.JournalEntry).
REVERSED_ONCE_CONSTRAINT = "entry_reversed_once"


class AccountingError(DomainError):
    """Violación de una regla contable. El mensaje está pensado para el usuario."""


def _check_text(label: str, value: str) -> None:
    """Sin caracteres de control ni de formato Unicode (Cc, Cf): ver apps.core.text."""
    if has_control_chars(value):
        raise AccountingError(
            f"{label} no puede contener caracteres de control ni invisibles.", code="control_chars"
        )


# --------------------------------------------------------------------------- cuentas


@transaction.atomic
def create_account(
    *,
    code: str,
    name: str,
    user: User,
    allows_posting: bool = True,
    requires_party: bool = False,
) -> Account:
    """Crea una cuenta. El padre es la cuenta existente con el prefijo de código más largo;
    las cuentas existentes que pasan a colgar de la nueva se reasignan. Por defecto admite
    movimientos; con ``allows_posting=False`` es solo de agrupación.

    Bloquea la empresa en modo compartido (FOR SHARE): las altas de cuentas no se esperan
    entre sí, pero sí esperan a una carga de plantilla en curso (que la bloquea FOR NO
    KEY UPDATE), y la carga espera a las altas en curso antes de comprobar que el plan
    está vacío.

    Decisión del usuario: crear una cuenta solo de agrupación (``allows_posting=False``)
    queda reservado a los roles que pueden cambiar ese indicador
    (``SET_ACCOUNT_POSTING_ROLES``, hoy solo el administrador); un contador solo crea
    cuentas que admiten movimientos.
    TODO(función 14): el administrador podrá delegar este permiso en un contador
    concreto; no se programa aquí.

    Igual con ``requires_party=True`` (cuenta que exige tercero, función 5): solo los
    roles de ``SET_ACCOUNT_PARTY_ROLES`` (hoy solo el administrador)."""
    membership = require_company_role(user, permissions.CREATE_ACCOUNT_ROLES)
    if allows_posting is False and membership.role not in permissions.SET_ACCOUNT_POSTING_ROLES:
        raise NotAuthorizedError("Solo un administrador puede crear una cuenta solo de agrupación.")
    if requires_party is True and membership.role not in permissions.SET_ACCOUNT_PARTY_ROLES:
        raise NotAuthorizedError("Solo un administrador puede crear una cuenta que exige tercero.")
    _lock_company_shared(require_current_company_id())
    return _create_account(
        code=code,
        name=name,
        user=user,
        allows_posting=allows_posting,
        requires_party=requires_party,
    )


def _create_account(
    *,
    code: str,
    name: str,
    user: User,
    allows_posting: bool = True,
    requires_party: bool = False,
) -> Account:
    """Alta de una cuenta, sin comprobar el rol (lo hace quien llama)."""
    if not connection.in_atomic_block:
        raise RuntimeError("_create_account() debe llamarse dentro de una transacción.")
    if not isinstance(allows_posting, bool):
        raise AccountingError(
            "El indicador de movimientos debe ser verdadero o falso.",
            code="invalid",
            field="allows_posting",
        )
    if not isinstance(requires_party, bool):
        raise AccountingError(
            "El indicador de tercero debe ser verdadero o falso.",
            code="invalid",
            field="requires_party",
        )
    code = (code or "").strip()
    name = (name or "").strip()
    if not code.isascii() or not code.isdigit():
        raise AccountingError(
            "El código solo puede contener dígitos.", code="invalid", field="code"
        )
    if not name:
        raise AccountingError(
            "El nombre de la cuenta es obligatorio.", code="required", field="name"
        )
    _check_text("El nombre de la cuenta", name)
    if Account.objects.filter(code=code).exists():
        raise AccountingError(f"Ya existe la cuenta {code}.", code="duplicate", field="code")

    parent = _longest_prefix_account(code)
    if parent is not None:
        # Bloqueo exclusivo del padre: espera a que terminen los asientos en curso sobre
        # él (que lo bloquean en modo compartido) y la comprobación de abajo los ve.
        parent = Account.objects.select_for_update().get(pk=parent.pk)
    if parent is not None and JournalEntryLine.objects.filter(account=parent).exists():
        raise AccountingError(
            f"La cuenta {parent.code} ya tiene movimientos: no admite subcuentas.",
            code="parent_has_entries",
            field="code",
        )
    # Decisión del usuario: no se crean subcuentas bajo un padre desactivado. El padre
    # está bloqueado FOR UPDATE: quien lo desactive espera o ya ha confirmado.
    if parent is not None and not parent.is_active:
        raise AccountingError(
            f"La cuenta {parent.code} está desactivada: no admite subcuentas; reactívala antes.",
            code="parent_inactive",
            field="code",
        )

    account = Account.objects.create(
        code=code,
        name=name,
        parent=parent,
        allows_posting=allows_posting,
        requires_party=requires_party,
    )
    # Las cuentas que colgaban del mismo padre y empiezan por el nuevo código pasan a
    # colgar de la nueva (p. ej. se crea 601 cuando ya existían 6011 y 6012).
    adopted = [
        a
        for a in Account.objects.filter(parent=parent, code__startswith=code).exclude(pk=account.pk)
    ]
    for child in adopted:
        child.parent = account
        child.save(update_fields=["parent"])

    audit.record(
        action=AuditAction.CREATE,
        obj=account,
        user=user,
        changes={
            "code": code,
            "name": name,
            "parent": parent.code if parent else None,
            "adopted_children": [a.code for a in adopted],
            "allows_posting": allows_posting,
            "requires_party": requires_party,
        },
    )
    return account


def _longest_prefix_account(code: str) -> Account | None:
    prefixes = [code[:i] for i in range(len(code) - 1, 0, -1)]
    if not prefixes:
        return None
    candidates = {a.code: a for a in Account.objects.filter(code__in=prefixes)}
    return next((candidates[p] for p in prefixes if p in candidates), None)


@transaction.atomic
def rename_account(account: Account, *, name: str, user: User) -> Account:
    """Cambia el nombre de una cuenta (el código es inmutable).

    Decisión del usuario: un contador solo renombra cuentas sin movimientos; con
    movimientos, solo un administrador (el nombre aparece en libros ya emitidos)."""
    membership = require_company_role(user, permissions.RENAME_ACCOUNT_ROLES)
    name = (name or "").strip()
    if not name:
        raise AccountingError(
            "El nombre de la cuenta es obligatorio.", code="required", field="name"
        )
    _check_text("El nombre de la cuenta", name)
    # FOR UPDATE: espera a los asientos en curso sobre la cuenta (FOR SHARE) y después
    # la comprobación de movimientos los ve.
    account = Account.objects.select_for_update().get(pk=account.pk)
    if (
        membership.role not in permissions.RENAME_ACCOUNT_WITH_ENTRIES_ROLES
        and JournalEntryLine.objects.filter(account=account).exists()
    ):
        raise NotAuthorizedError(
            "Solo un administrador puede renombrar una cuenta con movimientos."
        )
    old = account.name
    if old == name:
        return account
    account.name = name
    account.save(update_fields=["name"])
    audit.record(action=AuditAction.UPDATE, obj=account, user=user, changes={"name": [old, name]})
    return account


@transaction.atomic
def set_account_active(account: Account, *, is_active: bool, user: User) -> Account:
    """Activa o desactiva una cuenta. Una cuenta desactivada no admite movimientos nuevos;
    sus movimientos anteriores se conservan. No se desactiva una cuenta con saldo.

    El saldo se comprueba solo aquí, no en la base: es una regla de uso (no deja la
    contabilidad incoherente; la base ya impide movimientos nuevos en cuentas
    desactivadas) y la única vía para desactivar es este servicio. Concurrencia: el
    FOR UPDATE de la cuenta espera a los asientos en curso sobre ella (que la bloquean
    FOR SHARE), y el saldo se calcula después, con sus líneas ya confirmadas; los
    asientos posteriores esperan a que esto termine y ven la cuenta desactivada.

    Jerarquía (decisión del usuario; también la exige la base, trigger
    ``accounting_account_guard``):
    - Una cuenta con subcuentas solo se desactiva si todas sus hijas directas ya están
      desactivadas. Por recursión el subárbol entero queda inactivo y, como una cuenta
      desactivada siempre tiene saldo 0 (D-016), también con saldo 0.
    - Una cuenta solo se reactiva si su padre (si lo tiene) está activo.

    Bloqueos: para reactivar se bloquea primero el padre FOR SHARE y después la cuenta
    FOR UPDATE (mismo orden padre -> hija que el alta de una cuenta al adoptar hijas: sin
    interbloqueos); quien desactive el padre espera, o ya ha confirmado y se ve. Para
    desactivar, el FOR UPDATE de la cuenta espera a las altas y reactivaciones de hijas en
    curso (que la bloquean) y la comprobación de hijas activas las ve después."""
    require_company_role(user, permissions.SET_ACCOUNT_ACTIVE_ROLES)
    if is_active:
        account = _lock_account_and_parent(account)
    else:
        account = Account.objects.select_for_update().get(pk=account.pk)
    if account.is_active == is_active:
        return account
    if is_active and account.parent_id is not None:
        parent = Account.objects.get(pk=account.parent_id)
        if not parent.is_active:
            raise AccountingError(
                f"La cuenta {parent.code} está desactivada: reactívala antes que su "
                f"subcuenta {account.code}.",
                code="parent_inactive",
                field="is_active",
            )
    if not is_active:
        active_children = list(
            Account.objects.filter(parent=account, is_active=True)
            .order_by("code")
            .values_list("code", flat=True)
        )
        if active_children:
            raise AccountingError(
                f"La cuenta {account.code} tiene subcuentas activas "
                f"({', '.join(active_children)}): desactívalas antes.",
                code="active_children",
                field="is_active",
            )
        totals = JournalEntryLine.objects.filter(account=account).aggregate(
            debit=Sum("debit", default=ZERO), credit=Sum("credit", default=ZERO)
        )
        balance = totals["debit"] - totals["credit"]
        if balance != ZERO:
            base = Company.objects.get(pk=account.company_id).base_currency
            raise AccountingError(
                f"La cuenta {account.code} tiene saldo ({format_amount(balance, base)}): "
                "no se puede desactivar hasta saldarla.",
                code="outstanding_balance",
                field="is_active",
            )
    account.is_active = is_active
    account.save(update_fields=["is_active"])
    audit.record(
        action=AuditAction.UPDATE,
        obj=account,
        user=user,
        changes={"is_active": [not is_active, is_active]},
    )
    return account


_LOCK_PARENT_ATTEMPTS = 5


def _lock_account_and_parent(account: Account) -> Account:
    """Bloquea el padre de la cuenta FOR SHARE y después la cuenta FOR UPDATE, y la
    devuelve releída. Si entre la lectura y el bloqueo la cuenta ha cambiado de padre
    (un alta que la adopta), lo reintenta con el padre nuevo."""
    for _ in range(_LOCK_PARENT_ATTEMPTS):
        parent_id = Account.objects.values_list("parent_id", flat=True).get(pk=account.pk)
        if parent_id is not None:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id FROM accounting_account WHERE id = %s FOR SHARE", [parent_id]
                )
        locked = Account.objects.select_for_update().get(pk=account.pk)
        if locked.parent_id == parent_id:
            return locked
    raise AccountingError(
        f"La cuenta {account.code} está cambiando de cuenta padre; inténtalo de nuevo.",
        code="account_changed",
    )


@transaction.atomic
def set_account_allows_posting(account: Account, *, allows_posting: bool, user: User) -> Account:
    """Marca una cuenta como de movimiento (``True``) o solo de agrupación (``False``).

    Decisión del usuario: solo un administrador. Hacia ``True``, solo si la cuenta no
    tiene subcuentas; hacia ``False``, solo si la cuenta no tiene movimientos (ambas
    reglas las exige también la base, trigger ``accounting_account_guard``). Así una
    reversión nunca encuentra una cuenta que no admite movimientos: las cuentas de un
    asiento ya tienen movimientos.

    Relación con las subcuentas: una cuenta solo de agrupación no tiene movimientos, así
    que siempre admite subcuentas; la regla "con movimientos no admite subcuentas" no
    cambia. Una cuenta con subcuentas no puede pasar a ``True`` (también lo exige la
    base); el FOR UPDATE espera a las altas de subcuentas en curso, que bloquean el padre.

    Concurrencia: FOR UPDATE espera a los asientos en curso sobre la cuenta (FOR SHARE) y
    la comprobación de movimientos ve después sus líneas confirmadas."""
    require_company_role(user, permissions.SET_ACCOUNT_POSTING_ROLES)
    if not isinstance(allows_posting, bool):
        raise AccountingError(
            "El indicador de movimientos debe ser verdadero o falso.",
            code="invalid",
            field="allows_posting",
        )
    account = Account.objects.select_for_update().get(pk=account.pk)
    if account.allows_posting == allows_posting:
        return account
    if not allows_posting and JournalEntryLine.objects.filter(account=account).exists():
        raise AccountingError(
            f"La cuenta {account.code} tiene movimientos: no puede pasar a ser solo de agrupación.",
            code="has_entries",
            field="allows_posting",
        )
    if allows_posting and Account.objects.filter(parent=account).exists():
        raise AccountingError(
            f"La cuenta {account.code} tiene subcuentas: debe seguir siendo solo de agrupación.",
            code="has_children",
            field="allows_posting",
        )
    account.allows_posting = allows_posting
    account.save(update_fields=["allows_posting"])
    audit.record(
        action=AuditAction.UPDATE,
        obj=account,
        user=user,
        changes={"allows_posting": [not allows_posting, allows_posting]},
    )
    return account


@transaction.atomic
def set_account_requires_party(account: Account, *, requires_party: bool, user: User) -> Account:
    """Marca si las líneas de la cuenta llevan tercero (``True``: todas lo llevan,
    cuenta colectiva de clientes, proveedores...; ``False``: ninguna lo lleva).

    Decisión del usuario (función 5): solo un administrador. El indicador solo cambia si
    las líneas existentes ya cumplen el valor nuevo: hacia ``True``, ninguna línea sin
    tercero; hacia ``False``, ninguna línea con tercero (también en la base, trigger
    ``accounting_account_guard``). Así una reversión, que copia las líneas, siempre
    cumple la regla vigente.

    Concurrencia (como ``set_account_allows_posting``): FOR UPDATE espera a los asientos
    en curso sobre la cuenta (FOR SHARE) y la comprobación ve después sus líneas
    confirmadas; los asientos posteriores esperan y ven el indicador nuevo."""
    require_company_role(user, permissions.SET_ACCOUNT_PARTY_ROLES)
    if not isinstance(requires_party, bool):
        raise AccountingError(
            "El indicador de tercero debe ser verdadero o falso.",
            code="invalid",
            field="requires_party",
        )
    if not isinstance(account, Account) or account.company_id != require_current_company_id():
        raise AccountingError("La cuenta no existe en esta empresa.", code="account_not_found")
    account = Account.objects.select_for_update().get(pk=account.pk)
    if account.requires_party == requires_party:
        return account
    lines = JournalEntryLine.objects.filter(account=account)
    if requires_party and lines.filter(party__isnull=True).exists():
        raise AccountingError(
            f"La cuenta {account.code} ya tiene movimientos sin tercero: no puede pasar a "
            "exigirlo. Marca las cuentas antes del primer asiento; para esta, crea una cuenta "
            "hermana que exija tercero y traspasa el saldo por tercero con un asiento.",
            code="has_entries",
            field="requires_party",
        )
    if not requires_party and lines.filter(party__isnull=False).exists():
        raise AccountingError(
            f"La cuenta {account.code} tiene movimientos con tercero: debe seguir exigiéndolo.",
            code="has_entries",
            field="requires_party",
        )
    account.requires_party = requires_party
    account.save(update_fields=["requires_party"])
    audit.record(
        action=AuditAction.UPDATE,
        obj=account,
        user=user,
        changes={"requires_party": [not requires_party, requires_party]},
    )
    return account


# --------------------------------------------------------------------------- plantillas

CHART_TEMPLATE_SOURCES = ("api", "command", "service")


@dataclass(frozen=True)
class SkippedBranch:
    """Cuentas de la plantilla que no se añaden porque colgarían de una cuenta de la
    empresa que no puede tener subcuentas."""

    code: str
    name: str
    reason: str  # "entries" (tiene movimientos), "inactive" o "posting" (admite movimientos)
    omitted: tuple[str, ...]


@dataclass(frozen=True)
class ChartTemplatePlan:
    """Qué cambiaría al completar el plan de la empresa con la plantilla."""

    missing: tuple[chart_templates.TemplateAccount, ...]  # en orden de carga
    skipped: tuple[SkippedBranch, ...]
    # Cuentas de la empresa que pasarían a colgar de una nueva: (cuenta, código del padre).
    moved: tuple[tuple[Account, str], ...]

    @property
    def omitted_count(self) -> int:
        return sum(len(branch.omitted) for branch in self.skipped)


def _company_chart(*, lock: bool = False) -> dict[str, Account]:
    """Cuentas de la empresa activa por código. Con ``lock``, bloqueadas FOR UPDATE en
    orden de código (padre antes que hija, como el resto de servicios de cuentas)."""
    accounts = Account.objects.order_by("code")
    return {a.code: a for a in (accounts.select_for_update() if lock else accounts)}


def _prefix_in(code: str, codes) -> str | None:
    """Prefijo propio más largo de ``code`` que está en ``codes`` (su cuenta padre)."""
    return next((code[:i] for i in range(len(code) - 1, 0, -1) if code[:i] in codes), None)


def _chart_plan(
    chart: chart_templates.ChartTemplate, existing: dict[str, Account]
) -> ChartTemplatePlan:
    """Cuentas de la plantilla que faltan y las que no caben.

    Una cuenta de la empresa no recibe subcuentas si está desactivada, si tiene
    movimientos (lo exige también la base) o si admite movimientos y no tiene subcuentas:
    en ese caso la empresa la usa, o la va a usar, para contabilizar y convertirla en
    cuenta de agrupación sin avisar la dejaría inservible en sus facturas y ajustes."""
    parents = {a.parent_id for a in existing.values() if a.parent_id is not None}
    lines = JournalEntryLine.objects.filter(account=OuterRef("pk"))
    with_entries = set(
        Account.objects.order_by().filter(Exists(lines)).values_list("pk", flat=True)
        if existing
        else ()
    )

    def blocked(account: Account) -> str | None:
        if account.pk in with_entries:
            return "entries"
        if not account.is_active:
            return "inactive"
        if account.allows_posting and account.pk not in parents:
            return "posting"
        return None

    reasons = {code: reason for code, a in existing.items() if (reason := blocked(a))}
    codes = set(existing)
    missing: list[chart_templates.TemplateAccount] = []
    omitted: dict[str, list[str]] = {}
    for item in chart.in_load_order():
        if item.code in existing:
            continue
        parent = _prefix_in(item.code, codes)
        if parent in reasons:
            omitted.setdefault(parent, []).append(item.code)
            continue
        codes.add(item.code)
        missing.append(item)
    added = {item.code for item in missing}
    return ChartTemplatePlan(
        missing=tuple(missing),
        moved=tuple(
            (existing[code], parent)
            for code in sorted(existing)
            if (parent := _prefix_in(code, codes)) in added
        ),
        skipped=tuple(
            SkippedBranch(
                code=code,
                name=existing[code].name,
                reason=reasons[code],
                omitted=tuple(sorted(omitted[code])),
            )
            for code in sorted(omitted)
        ),
    )


def _add_template_accounts(
    plan: ChartTemplatePlan, *, existing: dict[str, Account], language: str
) -> list[Account]:
    """Crea las cuentas de ``plan``, recoloca las de ``plan.moved`` y devuelve las creadas.

    Se insertan por número de cifras, un INSERT por nivel: los padres ya existen y el
    trigger ``accounting_account_guard`` comprueba cada una. Admiten movimientos las que
    quedan sin subcuentas, contando también las que ya tenía la empresa."""
    company_id = require_current_company_id()
    accounts = dict(existing)
    codes = set(existing) | {item.code for item in plan.missing}
    parent_of = {code: _prefix_in(code, codes) for code in codes}
    groups = set(parent_of.values())
    created: list[Account] = []
    for length in sorted({len(item.code) for item in plan.missing}):
        level = [
            # bulk_create no pasa por TenantModel.save: la empresa se pone aquí.
            Account(
                company_id=company_id,
                code=item.code,
                name=item.names[language],
                parent=accounts.get(parent_of[item.code]),
                allows_posting=item.code not in groups,
                requires_party=item.requires_party and item.code not in groups,
            )
            for item in plan.missing
            if len(item.code) == length
        ]
        created += Account.objects.bulk_create(level)
        accounts.update((a.code, a) for a in level)
    # Como en _create_account: las cuentas de la empresa que empiezan por el código de una
    # nueva pasan a colgar de ella (p. ej. 52111 cuelga de 52 y se añaden 521 y 5211).
    for account, parent_code in plan.moved:
        account.parent = accounts[parent_code]
        account.save(update_fields=["parent"])
    return created


def _template_for(language: str, template: str) -> chart_templates.ChartTemplate:
    chart = chart_templates.load(template)
    if language not in chart.languages:
        raise AccountingError(
            f"La plantilla {chart.template} no está disponible en el idioma {language!r}. "
            f"Idiomas disponibles: {', '.join(chart.languages)}.",
            code="template_unavailable",
        )
    return chart


def _audit_template(
    *,
    company: Company,
    user: User,
    chart: chart_templates.ChartTemplate,
    language: str,
    mode: str,
    plan: ChartTemplatePlan,
    created: list[Account],
    old_parents: dict[str, str | None],
    source: str,
    os_user: str | None,
) -> None:
    """Un solo registro con todos los códigos: uno por cuenta serían más de mil filas con
    la misma persona, fecha y origen. Los nombres salen de la plantilla y su versión."""
    audit.record(
        action=AuditAction.LOAD_TEMPLATE,
        obj=company,
        user=user,
        changes={
            "template": chart.template,
            "version": chart.version,
            "status": chart.status,
            "language": language,
            "mode": mode,
            "accounts_created": len(created),
            "codes": [a.code for a in created],
            "grouping_codes": [a.code for a in created if not a.allows_posting],
            "party_codes": [a.code for a in created if a.requires_party],
            # Cuentas de la empresa que cambian de padre: {código: [antes, ahora]}.
            "adopted_children": {
                account.code: [old_parents[account.code], parent] for account, parent in plan.moved
            },
            "omitted": {b.code: list(b.omitted) for b in plan.skipped},
            "source": source,
            "os_user": os_user,
        },
    )


@transaction.atomic
def load_chart_template(
    *,
    user: User,
    language: str = "es",
    template: str = chart_templates.DEFAULT_TEMPLATE,
    source: str = "service",
    os_user: str | None = None,
) -> list[Account]:
    """Carga una plantilla de plan de cuentas en la empresa activa, que no debe tener
    ninguna cuenta (decisión del usuario: carga a petición del administrador).

    Todo en una transacción y con un registro de auditoría que lleva la plantilla, su
    versión, el idioma y todos los códigos. Las cuentas sin subcuentas en la plantilla
    admiten movimientos; las demás solo agrupan. Para una empresa que ya tiene cuentas
    está ``complete_chart_template``.

    ``source`` dice desde dónde se cargó ("api", "command" o "service" para llamadas
    directas) y ``os_user``, el usuario del sistema operativo que ejecutó el comando.

    Concurrencia: bloquea la empresa FOR NO KEY UPDATE, que espera a las altas de
    cuentas en curso (FOR SHARE) y a otra carga; después comprueba que no hay cuentas.
    No contabiliza, así que no choca con la regla de bloqueos de la cabecera."""
    require_company_role(user, permissions.LOAD_CHART_TEMPLATE_ROLES)
    if source not in CHART_TEMPLATE_SOURCES:
        raise ValueError(f"Origen de la carga no válido: {source!r}.")
    chart = _template_for(language, template)
    company = Company.objects.select_for_update(no_key=True).get(pk=require_current_company_id())
    if Account.objects.exists():
        raise AccountingError(
            "La empresa ya tiene cuentas: la plantilla solo se carga en un plan de cuentas vacío.",
            code="chart_not_empty",
        )
    plan = _chart_plan(chart, {})
    created = _add_template_accounts(plan, existing={}, language=language)
    _audit_template(
        company=company, user=user, chart=chart, language=language, mode="load", plan=plan,
        created=created, old_parents={}, source=source, os_user=os_user,
    )  # fmt: skip
    return created


def preview_chart_template(
    *, user: User, language: str = "es", template: str = chart_templates.DEFAULT_TEMPLATE
) -> ChartTemplatePlan:
    """Qué añadiría ``complete_chart_template``, sin cambiar nada."""
    require_company_role(user, permissions.LOAD_CHART_TEMPLATE_ROLES)
    return _chart_plan(_template_for(language, template), _company_chart())


@transaction.atomic
def complete_chart_template(
    *,
    user: User,
    language: str = "es",
    template: str = chart_templates.DEFAULT_TEMPLATE,
    source: str = "service",
) -> tuple[list[Account], ChartTemplatePlan]:
    """Añade a la empresa activa las cuentas de la plantilla que le faltan.

    No cambia el nombre, el estado ni los indicadores de las cuentas que ya existen; solo
    su cuenta padre, si una nueva queda en medio. Omite las que no caben
    (``_chart_plan``) y las devuelve en el plan.

    Concurrencia: como la carga, bloquea la empresa FOR NO KEY UPDATE (espera a las altas
    y a los asientos en curso, que la bloquean FOR SHARE, y los siguientes esperan) y
    después las cuentas FOR UPDATE, para que nadie las desactive o cambie sus indicadores
    entre el cálculo y las altas."""
    require_company_role(user, permissions.LOAD_CHART_TEMPLATE_ROLES)
    if source not in CHART_TEMPLATE_SOURCES:
        raise ValueError(f"Origen de la carga no válido: {source!r}.")
    chart = _template_for(language, template)
    company = Company.objects.select_for_update(no_key=True).get(pk=require_current_company_id())
    existing = _company_chart(lock=True)
    plan = _chart_plan(chart, existing)
    if not plan.missing:
        raise AccountingError(
            "No hay cuentas oficiales que añadir: el plan de la empresa ya está completo.",
            code="chart_complete",
        )
    codes_by_id = {a.pk: a.code for a in existing.values()}
    old_parents = {a.code: codes_by_id.get(a.parent_id) for a in existing.values()}
    created = _add_template_accounts(plan, existing=existing, language=language)
    _audit_template(
        company=company, user=user, chart=chart, language=language, mode="complete", plan=plan,
        created=created, old_parents=old_parents, source=source, os_user=None,
    )  # fmt: skip
    return created, plan


# --------------------------------------------------------------------------- diarios

JOURNAL_NAME_MAX_LENGTH = Journal._meta.get_field("name").max_length


def _clean_journal_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise AccountingError("El nombre del diario es obligatorio.", code="required", field="name")
    if len(name) > JOURNAL_NAME_MAX_LENGTH:
        raise AccountingError(
            f"El nombre del diario admite como máximo {JOURNAL_NAME_MAX_LENGTH} caracteres.",
            code="max_length",
            field="name",
        )
    _check_text("El nombre del diario", name)
    return name


@transaction.atomic
def create_journal(*, code: str, name: str, user: User) -> Journal:
    """Crea un diario con su propia serie de numeración. El código no cambia después."""
    require_company_role(user, permissions.MANAGE_JOURNAL_ROLES)
    code = (code or "").strip()
    # ASCII antes de pasar a mayúsculas: "ß".upper() == "SS", "ı".upper() == "I"... darían
    # un código distinto del escrito (como create_account con los dígitos).
    if code.isascii():
        code = code.upper()
    if not code.isascii() or not re.fullmatch(JOURNAL_CODE_REGEX, code):
        raise AccountingError(
            "El código del diario tiene de 2 a 5 letras mayúsculas o dígitos y empieza por letra.",
            code="invalid",
            field="code",
        )
    name = _clean_journal_name(name)
    if Journal.objects.filter(code=code).exists():
        raise AccountingError(f"Ya existe el diario {code}.", code="duplicate", field="code")
    return _create_journal(code=code, name=name, user=user)


def _create_journal(*, code: str, name: str, user: User | None) -> Journal:
    journal = Journal.objects.create(code=code, name=name)
    audit.record(
        action=AuditAction.CREATE, obj=journal, user=user, changes={"code": code, "name": name}
    )
    return journal


def _create_default_journal(company: Company) -> Journal:
    """Diario "OD" (Operaciones diversas) de una empresa recién creada.

    Privada: solo la llama la señal de creación de empresas (``apps.accounting.signals``),
    dentro de una transacción. Es un proceso del sistema, sin usuario ni comprobación de
    rol (como la auditoría de ``create_company``). Es una convención, no una norma: no se
    siembran más diarios.
    """
    if not connection.in_atomic_block:
        raise RuntimeError("_create_default_journal() debe llamarse dentro de una transacción.")
    with company_context(company):
        return _create_journal(code=DEFAULT_JOURNAL_CODE, name=DEFAULT_JOURNAL_NAME, user=None)


@transaction.atomic
def rename_journal(journal: Journal, *, name: str, user: User) -> Journal:
    """Cambia el nombre de un diario (el código es inmutable)."""
    require_company_role(user, permissions.MANAGE_JOURNAL_ROLES)
    name = _clean_journal_name(name)
    # FOR NO KEY UPDATE: no cambia la clave, así que no bloquea las comprobaciones de
    # claves foráneas (FOR KEY SHARE); sí espera a los asientos en curso (FOR SHARE).
    journal = Journal.objects.select_for_update(no_key=True).get(pk=journal.pk)
    old = journal.name
    if old == name:
        return journal
    journal.name = name
    journal.save(update_fields=["name"])
    audit.record(action=AuditAction.UPDATE, obj=journal, user=user, changes={"name": [old, name]})
    return journal


@transaction.atomic
def set_journal_active(journal: Journal, *, is_active: bool, user: User) -> Journal:
    """Activa o desactiva un diario. En un diario desactivado no se contabiliza, salvo
    las reversiones de sus asientos (van siempre al diario del original).

    FOR NO KEY UPDATE: espera a los asientos en curso en el diario (que lo bloquean FOR
    SHARE); los posteriores esperan a que esto termine y ven el diario ya desactivado."""
    require_company_role(user, permissions.MANAGE_JOURNAL_ROLES)
    journal = Journal.objects.select_for_update(no_key=True).get(pk=journal.pk)
    if journal.is_active == is_active:
        return journal
    journal.is_active = is_active
    journal.save(update_fields=["is_active"])
    audit.record(
        action=AuditAction.UPDATE,
        obj=journal,
        user=user,
        changes={"is_active": [not is_active, is_active]},
    )
    return journal


def _lock_journal_for_entry(journal: Journal) -> Journal:
    """Bloquea el diario en modo compartido y lo relee (como las cuentas): los asientos
    del mismo diario no se esperan entre sí, pero desactivarlo (FOR NO KEY UPDATE) sí."""
    if not isinstance(journal, Journal) or journal.company_id != require_current_company_id():
        raise AccountingError(
            "El diario no existe en esta empresa.", code="not_found", field="journal"
        )
    with connection.cursor() as cursor:
        cursor.execute("SELECT id FROM accounting_journal WHERE id = %s FOR SHARE", [journal.pk])
    fresh = Journal.objects.filter(pk=journal.pk).first()
    if fresh is None:
        raise AccountingError(
            "El diario no existe en esta empresa.", code="not_found", field="journal"
        )
    return fresh


# --------------------------------------------------------------------------- fechas


def today() -> datetime.date:
    """Fecha de hoy en la zona de la aplicación (``settings.TIME_ZONE``, Africa/Malabo),
    según el reloj de Postgres al inicio de la transacción: la misma que usa el trigger
    ``accounting_entry_guard``."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT (now() AT TIME ZONE %s)::date", [settings.TIME_ZONE])
        return cursor.fetchone()[0]


def _check_entry_date(date) -> datetime.date:
    """La fecha del asiento es una fecha (no datetime) y no es posterior a hoy. Devuelve
    hoy (también lo comprueba el trigger ``accounting_entry_guard``)."""
    if not isinstance(date, datetime.date) or isinstance(date, datetime.datetime):
        raise AccountingError(
            "La fecha del asiento no es válida.", code="invalid_date", field="date"
        )
    current = today()
    if date > current:
        raise AccountingError(
            f"La fecha del asiento ({date.isoformat()}) no puede ser posterior a hoy "
            f"({current.isoformat()}).",
            code="future_date",
            field="date",
        )
    return current


# --------------------------------------------------------------------------- ejercicios

# Límite de creación (decisión técnica, no norma): un ejercicio puede empezar como mucho
# en el año siguiente al actual (Africa/Malabo). Permite preparar el año próximo y migrar
# historia, pero no crear por error ejercicios lejanos que nadie usará.
MAX_YEARS_AHEAD = 1


DateRange = tuple[datetime.date, datetime.date]


def _period_bounds(start: datetime.date, end: datetime.date) -> list[DateRange]:
    """Periodos mensuales de ``start`` a ``end``: el primero puede ser parcial (de
    ``start`` a fin de mes); los demás, meses completos. La base exige esta misma forma
    (``accounting_period_insert_guard``)."""
    bounds = []
    current = start
    while current <= end:
        if current.month == 12:
            next_month = datetime.date(current.year + 1, 1, 1)
        else:
            next_month = datetime.date(current.year, current.month + 1, 1)
        period_end = min(next_month - datetime.timedelta(days=1), end)
        bounds.append((current, period_end))
        current = period_end + datetime.timedelta(days=1)
    return bounds


def _is_plain_date(value) -> bool:
    return isinstance(value, datetime.date) and not isinstance(value, datetime.datetime)


FISCAL_YEAR_SOURCES = ("api", "command", "service")


@transaction.atomic
def create_fiscal_year(
    *,
    start_date: datetime.date,
    user: User,
    end_date: datetime.date | None = None,
    source: str = "service",
    os_user: str | None = None,
) -> FiscalYear:
    """Crea un ejercicio de la empresa activa con sus periodos mensuales, todos abiertos.

    Reglas (decisión del usuario; AUDCIF art. 7, POR VERIFICAR):
    - Primer ejercicio: empieza en cualquier fecha y termina el 31-dic de ese año. Si
      empieza en el segundo semestre (julio a diciembre), ``end_date`` puede ser el
      31-dic del año siguiente (ejercicio largo, opcional, POR VERIFICAR: hasta 18
      periodos).
    - Siguientes: ``start_date`` = fin del último + 1 día (siempre un 1 de enero) y
      terminan el 31-dic; ``end_date``, si se indica, debe ser ese.
    - Se pueden crear ejercicios pasados (p. ej. para migrar historia), pero no anteriores
      al primero ni que empiecen después del año siguiente al actual (``MAX_YEARS_AHEAD``).
    - El primer ejercicio empieza como tarde en la fecha del asiento más antiguo de la
      empresa, si ya tiene asientos (anteriores a la migración 0017).
    - La base exige lo mismo (``accounting_fiscal_year_guard``), además de que ``user``
      sea administrador activo de la empresa.

    Idempotencia: no admite ``Idempotency-Key`` ni le hace falta. Repetir la misma
    petición se rechaza sin efectos por la regla de contigüidad (el ejercicio ya existe y
    el siguiente debe empezar después).

    ``source`` ("api", "command" o "service") y ``os_user`` (usuario del sistema operativo
    del comando ``create_fiscal_year``) van a la auditoría, como en la carga de la
    plantilla del plan de cuentas.

    Concurrencia: bloquea la empresa FOR NO KEY UPDATE (como el trigger
    ``accounting_fiscal_year_guard``): dos altas simultáneas se serializan y la segunda
    ve el ejercicio de la primera. Espera también a los asientos en curso (que bloquean la
    empresa FOR SHARE); no contabiliza, así que no choca con la regla de bloqueos."""
    require_company_role(user, permissions.MANAGE_FISCAL_YEAR_ROLES)
    if source not in FISCAL_YEAR_SOURCES:
        raise ValueError(f"Origen no válido: {source!r}.")
    if not _is_plain_date(start_date):
        raise AccountingError(
            "La fecha de inicio del ejercicio no es válida.",
            code="invalid_date",
            field="start_date",
        )
    if end_date is not None and not _is_plain_date(end_date):
        raise AccountingError(
            "La fecha de fin del ejercicio no es válida.", code="invalid_date", field="end_date"
        )
    # Antes que nada: así ningún cálculo de fechas llega a desbordar (año 9999).
    current = today()
    if start_date.year > current.year + MAX_YEARS_AHEAD:
        raise AccountingError(
            f"No se puede crear un ejercicio que empiece después del "
            f"{datetime.date(current.year + MAX_YEARS_AHEAD, 12, 31).isoformat()} "
            "(como mucho, el del año siguiente al actual).",
            code="invalid_range",
            field="start_date",
        )
    Company.objects.select_for_update(no_key=True).get(pk=require_current_company_id())
    last = FiscalYear.objects.order_by("-end_date").first()
    year_end = datetime.date(start_date.year, 12, 31)
    if last is None:
        oldest = JournalEntry.objects.order_by("date").values_list("date", flat=True).first()
        if oldest is not None and start_date > oldest:
            raise AccountingError(
                f"El primer ejercicio debe empezar como tarde el {oldest.isoformat()}, fecha "
                "del asiento más antiguo de la empresa: todos los asientos deben quedar "
                "dentro de un ejercicio.",
                code="invalid_start",
                field="start_date",
            )
        allowed = [year_end]
        if start_date.month >= 7:
            allowed.append(datetime.date(start_date.year + 1, 12, 31))
        if end_date is None:
            end_date = year_end
        elif end_date not in allowed:
            if start_date.month >= 7:
                raise AccountingError(
                    f"El primer ejercicio empieza el {start_date.isoformat()} (segundo "
                    f"semestre): debe terminar el {allowed[0].isoformat()} o el "
                    f"{allowed[1].isoformat()}.",
                    code="invalid_end",
                    field="end_date",
                )
            raise AccountingError(
                f"El primer ejercicio empieza el {start_date.isoformat()} (primer semestre): "
                f"debe terminar el {year_end.isoformat()}.",
                code="invalid_end",
                field="end_date",
            )
    else:
        expected = last.end_date + datetime.timedelta(days=1)
        first = FiscalYear.objects.order_by("start_date").first()
        if start_date < first.start_date:
            raise AccountingError(
                "No se puede crear un ejercicio anterior al primero de la empresa, que "
                f"empieza el {first.start_date.isoformat()}.",
                code="before_first_year",
                field="start_date",
            )
        if start_date != expected:
            raise AccountingError(
                f"El siguiente ejercicio debe empezar el {expected.isoformat()}, día siguiente "
                f"al fin del último ({last.end_date.isoformat()}): sin huecos ni solapes.",
                code="year_gap",
                field="start_date",
            )
        if end_date is None:
            end_date = year_end
        elif end_date != year_end:
            raise AccountingError(
                f"Solo el primer ejercicio puede durar más de un año: este debe terminar el "
                f"{year_end.isoformat()}.",
                code="invalid_duration",
                field="end_date",
            )

    fiscal_year = FiscalYear.objects.create(
        start_date=start_date, end_date=end_date, created_by=user
    )
    bounds = _period_bounds(start_date, end_date)
    # Uno a uno y en orden: el trigger de la base exige que cada periodo siga al anterior.
    for period_start, period_end in bounds:
        AccountingPeriod.objects.create(
            fiscal_year=fiscal_year, start_date=period_start, end_date=period_end
        )
    with connection.cursor() as cursor:
        cursor.execute(f"SET CONSTRAINTS {FISCAL_YEAR_DEFERRED_CHECKS} IMMEDIATE")
        cursor.execute(f"SET CONSTRAINTS {FISCAL_YEAR_DEFERRED_CHECKS} DEFERRED")
    audit.record(
        action=AuditAction.CREATE,
        obj=fiscal_year,
        user=user,
        changes={
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "first": last is None,
            "periods": len(bounds),
            "source": source,
            "os_user": os_user,
        },
    )
    return fiscal_year


_STATUS_LABELS = {
    PeriodStatus.OPEN: "abierto",
    PeriodStatus.LOCKED: "bloqueado",
    PeriodStatus.CLOSED: "cerrado",
}


def _period_text(start: datetime.date, end: datetime.date) -> str:
    return f"del {start.isoformat()} al {end.isoformat()}"


@transaction.atomic
def change_period_status(period: AccountingPeriod, *, status: str, user: User) -> AccountingPeriod:
    """Bloquea (``locked``), desbloquea (``open``) o cierra (``closed``) un periodo.

    Decisión del usuario: solo el administrador; queda en la auditoría con el estado
    anterior y el nuevo. Bloquear y desbloquear, en cualquier orden. Cerrar (clôture
    informatique, AUDCIF art. 22, POR VERIFICAR) es definitivo y solo si el periodo ya
    terminó (fin anterior a hoy en Africa/Malabo) y todos los periodos anteriores de la
    empresa están cerrados. Si el periodo ya tiene el estado pedido no
    se hace nada (como activar un diario activo). La base exige las mismas transiciones
    (``accounting_period_guard``).

    Concurrencia: FOR NO KEY UPDATE del periodo, que espera a los asientos en curso en él
    (lo bloquean FOR SHARE); los asientos posteriores esperan a este cambio y ven después
    el estado nuevo. No bloquea nada más (ver el orden de bloqueos en la cabecera)."""
    require_company_role(user, permissions.CHANGE_PERIOD_STATUS_ROLES)
    if status not in PeriodStatus.values:
        raise AccountingError(
            f"Estado de periodo no válido: {status!r}.", code="invalid", field="status"
        )
    company_id = require_current_company_id()
    if not isinstance(period, AccountingPeriod) or period.company_id != company_id:
        raise AccountingError("El periodo no existe en esta empresa.", code="period_not_found")
    period = AccountingPeriod.objects.select_for_update(no_key=True).get(pk=period.pk)
    old = period.status
    text = _period_text(period.start_date, period.end_date)
    if old == status:
        return period
    if old == PeriodStatus.CLOSED:
        raise AccountingError(
            f"El periodo {text} está cerrado: el cierre es definitivo.",
            code="already_closed",
            field="status",
        )
    if status == PeriodStatus.CLOSED:
        # Decisión del usuario: solo se cierra un periodo ya terminado (fin anterior a hoy
        # en Africa/Malabo, fecha de Postgres como el trigger accounting_period_guard).
        # Bloquear sí se puede en cualquier momento.
        current = today()
        if period.end_date >= current:
            raise AccountingError(
                f"No se puede cerrar el periodo {text}: aún no ha terminado (hoy es "
                f"{current.isoformat()}). El cierre es definitivo; mientras tanto se puede "
                "bloquear.",
                code="period_not_ended",
                field="status",
            )
        pending = (
            AccountingPeriod.objects.filter(start_date__lt=period.start_date)
            .exclude(status=PeriodStatus.CLOSED)
            .order_by("start_date")
            .first()
        )
        if pending is not None:
            raise AccountingError(
                f"No se puede cerrar el periodo {text}: antes hay que cerrar el periodo "
                f"{_period_text(pending.start_date, pending.end_date)} y todos los anteriores "
                "(los cierres van en orden cronológico).",
                code="prior_period_open",
                field="status",
            )
    AccountingPeriod.objects.filter(pk=period.pk).update(
        status=status, status_changed_by=user, status_changed_at=Now()
    )
    period.refresh_from_db()
    audit.record(
        action=AuditAction.UPDATE,
        obj=period,
        user=user,
        changes={
            "status": [old, status],
            "start_date": period.start_date.isoformat(),
            "end_date": period.end_date.isoformat(),
        },
    )
    return period


def lock_period(period: AccountingPeriod, *, user: User) -> AccountingPeriod:
    return change_period_status(period, status=PeriodStatus.LOCKED, user=user)


def unlock_period(period: AccountingPeriod, *, user: User) -> AccountingPeriod:
    return change_period_status(period, status=PeriodStatus.OPEN, user=user)


def close_period(period: AccountingPeriod, *, user: User) -> AccountingPeriod:
    return change_period_status(period, status=PeriodStatus.CLOSED, user=user)


def _validate_late_operation(
    operation_date: datetime.date, posting_date: datetime.date, fiscal_year_id: int
) -> None:
    """El destino ya está bloqueado FOR SHARE. Todos los meses anteriores del
    intervalo deben estar cerrados de forma irreversible, sin saltar un bloqueo."""
    _check_entry_date(operation_date)
    periods = AccountingPeriod.objects.filter(fiscal_year_id=fiscal_year_id)
    if (
        operation_date >= posting_date
        or not periods.filter(start_date=posting_date).exists()
        or not periods.filter(
            start_date__lte=operation_date, end_date__gte=operation_date, status=PeriodStatus.CLOSED
        ).exists()
        or periods.filter(end_date__gte=operation_date, start_date__lt=posting_date)
        .exclude(status=PeriodStatus.CLOSED)
        .exists()
    ):
        raise AccountingError(
            "Comprueba las fechas. La operación debe pertenecer a un periodo cerrado y "
            "contabilizarse el primer día abierto del mismo ejercicio, sin saltar bloqueos.",
            code="invalid_late_operation",
            field="date",
        )


def _lock_open_period(date: datetime.date) -> int:
    """Exige que ``date`` caiga en un periodo abierto de la empresa activa y lo bloquea
    FOR SHARE (como el trigger ``accounting_entry_fiscal_period``): los asientos de un
    mismo periodo no se esperan entre sí, pero bloquearlo o cerrarlo (FOR NO KEY UPDATE)
    sí, y el estado que se lee aquí es el confirmado. Devuelve el id del ejercicio."""
    company_id = require_current_company_id()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT status, start_date, end_date, fiscal_year_id "
            "FROM accounting_accountingperiod "
            "WHERE company_id = %s AND start_date <= %s "
            "ORDER BY start_date DESC LIMIT 1 FOR SHARE",
            [company_id, date],
        )
        row = cursor.fetchone()
    if row is None or row[2] < date:
        raise AccountingError(
            f"No se puede contabilizar con fecha {date.isoformat()}: ningún ejercicio "
            "contable de la empresa cubre esa fecha. Un administrador debe crear el "
            "ejercicio antes.",
            code="missing_fiscal_year",
            field="date",
        )
    status, start, end, fiscal_year_id = row
    if status == PeriodStatus.LOCKED:
        raise AccountingError(
            f"No se puede contabilizar con fecha {date.isoformat()}: el periodo "
            f"{_period_text(start, end)} está bloqueado. Un administrador puede desbloquearlo.",
            code="period_locked",
            field="date",
        )
    if status != PeriodStatus.OPEN:
        raise AccountingError(
            f"No se puede contabilizar con fecha {date.isoformat()}: el periodo "
            f"{_period_text(start, end)} está cerrado y el cierre es definitivo.",
            code="period_closed",
            field="date",
        )
    return fiscal_year_id


# --------------------------------------------------------------------------- numeración


def _next_number(key: str) -> int:
    """Siguiente número de la serie, sin huecos.

    Un único INSERT ... ON CONFLICT DO UPDATE incrementa el contador y deja la fila
    bloqueada hasta el final de la transacción: las transacciones concurrentes esperan,
    y si la transacción se deshace, el número vuelve a quedar libre.
    """
    if not connection.in_atomic_block:
        raise RuntimeError("_next_number() debe llamarse dentro de la transacción del documento.")
    company_id = require_current_company_id()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO accounting_sequence (company_id, key, last_value) VALUES (%s, %s, 1)
            ON CONFLICT (company_id, key)
            DO UPDATE SET last_value = accounting_sequence.last_value + 1
            RETURNING last_value
            """,
            [company_id, key],
        )
        return cursor.fetchone()[0]


# --------------------------------------------------------------------------- asientos


@dataclass(frozen=True)
class LineInput:
    account: Account
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    description: str = ""
    currency: str | None = None
    amount_currency: Decimal | None = None
    exchange_rate: Decimal | None = None
    # Tercero (función 5): obligatorio si la cuenta lo exige (requires_party), prohibido
    # si no.
    party: Party | None = None
    original_line_no: int | None = None


def create_entry(
    *,
    journal: Journal,
    date: datetime.date,
    description: str,
    document_reference: str,
    lines: list[LineInput],
    user: User,
    document_date: datetime.date | None = None,
    operation_date: datetime.date | None = None,
) -> JournalEntry:
    """Crea y contabiliza un asiento en ``journal``. Es inmutable desde ese momento.
    Las reversiones se crean solo con ``reverse_entry``. El justificante no puede
    parecerse a un número de factura de venta (``looks_like_invoice_reference``, decisión
    del usuario): esos asientos solo los crea la emisión de la factura."""
    require_company_role(user, permissions.POST_ENTRY_ROLES)
    return _post_entry(
        operation_date=operation_date,
        journal=journal,
        date=date,
        description=description,
        document_reference=document_reference,
        document_date=document_date,
        lines=lines,
        user=user,
    )


def post_invoice_entry(
    *,
    journal: Journal,
    date: datetime.date,
    description: str,
    document_reference: str,
    lines: list[LineInput],
    user: User,
    document_date: datetime.date | None = None,
) -> JournalEntry:
    """Asiento de una factura de venta: como ``create_entry``, pero el justificante ES el
    número de la factura (``FV-AAAA-NNNNNN``). Solo lo llama la emisión
    (``apps.invoicing.services.issue_invoice``), en su transacción. La base exige que, al
    confirmar, una factura emitida con ese número apunte a este asiento
    (``accounting_invoice_reference_reserved``): llamarlo desde otro sitio falla."""
    require_company_role(user, permissions.POST_ENTRY_ROLES)
    if not isinstance(document_reference, str) or not _INVOICE_REFERENCE_RE.fullmatch(
        document_reference
    ):
        raise AccountingError(
            "El asiento de una factura lleva como justificante su número.",
            code="too_many_lines",
            field="lines",
        )
    return _post_entry(
        journal=journal,
        date=date,
        description=description,
        document_reference=document_reference,
        document_date=document_date,
        lines=lines,
        user=user,
        invoice_reference=True,
    )


def post_purchase_invoice_entry(
    *,
    journal: Journal,
    date: datetime.date,
    description: str,
    document_reference: str,
    lines: list[LineInput],
    user: User,
    document_date: datetime.date | None = None,
    operation_date: datetime.date | None = None,
) -> JournalEntry:
    """Asiento de una factura de compra (función 6b): como ``create_entry``, pero el
    justificante es el número que puso el PROVEEDOR, que puede tener la forma reservada a
    las facturas de venta (D-096): no se aplica ``looks_like_invoice_reference``. Solo lo
    llama el registro (``apps.invoicing.purchase_services.register_purchase_invoice``), en
    su transacción. La base solo acepta esa forma si, al confirmar, una factura de compra
    registrada con ese número del proveedor apunta a este asiento
    (``accounting_invoice_reference_reserved``, migración 0020)."""
    require_company_role(user, permissions.POST_ENTRY_ROLES)
    return _post_entry(
        operation_date=operation_date,
        journal=journal,
        date=date,
        description=description,
        document_reference=document_reference,
        document_date=document_date,
        lines=lines,
        user=user,
        invoice_reference=True,
    )


@transaction.atomic
def _post_entry(
    *,
    date: datetime.date,
    description: str,
    lines: list[LineInput] | None,
    user: User,
    journal: Journal | None = None,
    document_reference: str | None = None,
    document_date: datetime.date | None = None,
    operation_date: datetime.date | None = None,
    reversal_of: JournalEntry | None = None,
    allocations: dict[int, Decimal] | None = None,
    invoice_reference: bool = False,
) -> JournalEntry:
    """Contabiliza un asiento. Si es una reversión (``reversal_of``), las líneas y el
    diario no se aceptan del llamante: se toman del original (las líneas, como storno:
    mismas cuentas y columnas con los importes en negativo, ``_storno_lines``). El
    justificante es siempre el del llamante: la reversión lleva el suyo (decisión del
    usuario)."""
    if (reversal_of is None) == (lines is None):
        raise TypeError("_post_entry: indica las líneas o reversal_of, no ambos.")
    if reversal_of is not None and journal is not None:
        raise TypeError("_post_entry: una reversión va al diario del original.")
    company = _lock_company_for_entry(require_current_company_id())
    # Fecha válida y no futura antes del periodo: "posterior a hoy" tiene prioridad sobre
    # "ningún ejercicio cubre la fecha" (_validate_header lo vuelve a comprobar).
    _check_entry_date(date)
    fiscal_year_id = _lock_open_period(date)
    if operation_date is not None:
        _validate_late_operation(operation_date, date, fiscal_year_id)
    is_partial = False
    if reversal_of is not None:
        journal = reversal_of.journal
        lines, is_partial = _correction_lines(reversal_of, allocations)
    journal = _lock_journal_for_entry(journal)
    description = (description or "").strip()
    if isinstance(document_reference, str):
        document_reference = document_reference.strip()
    lines = _lock_and_refresh_accounts(lines)
    lines = _lock_and_refresh_parties(lines)
    _validate_header(
        journal,
        date,
        document_reference,
        document_date,
        is_reversal=reversal_of is not None,
        invoice_reference=invoice_reference,
    )
    _validate_entry(company, date, description, lines, is_reversal=reversal_of is not None)
    if reversal_of is not None:
        _check_deactivated_accounts_end_at_zero(company, lines)
        _check_deactivated_parties_end_at_zero(company, lines)

    year = date.year
    # Primero la serie única de la empresa, después la del ejercicio y por último la del
    # diario: mismo orden en todas las transacciones (ver la cabecera del módulo).
    posting_number = _next_number(POSTING_SERIES)
    registration_number = _next_number(REGISTRATION_SERIES.format(fiscal_year_id=fiscal_year_id))
    entry = JournalEntry.objects.create(
        operation_date=operation_date,
        journal=journal,
        fiscal_year_id=fiscal_year_id,
        registration_number=registration_number,
        posting_number=posting_number,
        year=year,
        sequence_number=_next_number(ENTRY_SERIES.format(journal_id=journal.pk, year=year)),
        date=date,
        description=description,
        document_reference=document_reference,
        document_date=document_date,
        # El asiento queda cerrado: la base solo admite las líneas 1..line_count.
        line_count=len(lines),
        reversal_of=reversal_of,
        is_partial=is_partial,
        created_by=user,
    )
    JournalEntryLine.objects.bulk_create(
        JournalEntryLine(
            company_id=company.pk,
            entry=entry,
            line_no=i,
            original_line_no=line.original_line_no if reversal_of else None,
            account=line.account,
            debit=line.debit,
            credit=line.credit,
            description=(line.description or "").strip(),
            currency=line.currency,
            amount_currency=line.amount_currency,
            exchange_rate=line.exchange_rate,
            party=line.party,
            # Copia de "el asiento es una reversión": la CHECK del signo de la línea no
            # ve el asiento (la base exige que coincida, accounting_line_guard).
            is_storno=reversal_of is not None,
        )
        for i, line in enumerate(lines, start=1)
    )
    _run_deferred_checks_now()

    audit.record(
        action=AuditAction.REVERSE if reversal_of else AuditAction.CREATE,
        obj=entry,
        user=user,
        changes={
            "number": entry.number,
            "registration_number": registration_number,
            "fiscal_year": fiscal_year_id,
            "posting_number": posting_number,
            "journal": journal.code,
            "date": date.isoformat(),
            **({"operation_date": operation_date.isoformat()} if operation_date else {}),
            "description": description,
            "document_reference": document_reference,
            "document_date": document_date.isoformat() if document_date else None,
            "reversal_of": reversal_of.number if reversal_of else None,
            "lines": [_audit_line(line) for line in lines],
        },
    )
    return entry


def _audit_line(line: LineInput) -> dict:
    """Línea tal como se contabiliza, también en moneda extranjera (creación y reversión)."""
    return {
        **({"original_line_no": line.original_line_no} if line.original_line_no else {}),
        "account": line.account.code,
        "debit": str(line.debit),
        "credit": str(line.credit),
        "currency": line.currency,
        "amount_currency": None if line.amount_currency is None else str(line.amount_currency),
        "exchange_rate": None if line.exchange_rate is None else str(line.exchange_rate),
        "party": _audit_party(line.party),
    }


def _audit_party(party: Party | None) -> dict | None:
    """Tercero de una línea en la auditoría: id, código y razón social en ese momento."""
    if party is None:
        return None
    return {"id": party.pk, "code": party.code, "name": party.name}


def _validate_header(
    journal: Journal,
    date: datetime.date,
    document_reference: str,
    document_date: datetime.date | None,
    *,
    is_reversal: bool,
    invoice_reference: bool = False,
) -> None:
    """Diario, fechas y justificante (también en la BD: trigger accounting_entry_guard,
    CHECK entry_document_reference y accounting_invoice_reference_reserved)."""
    # Las reversiones van al diario del original aunque se haya desactivado (como las
    # cuentas, decisión del usuario D-003): anular un error no es una operación nueva.
    if not journal.is_active and not is_reversal:
        raise AccountingError(
            f"El diario {journal.code} está desactivado.", code="inactive_journal", field="journal"
        )
    current = _check_entry_date(date)
    if not isinstance(document_reference, str) or not document_reference:
        raise AccountingError(
            "La referencia del justificante es obligatoria.",
            code="required",
            field="document_reference",
        )
    if len(document_reference) > DOCUMENT_REFERENCE_MAX_LENGTH:
        raise AccountingError(
            "La referencia del justificante admite como máximo "
            f"{DOCUMENT_REFERENCE_MAX_LENGTH} caracteres.",
            code="max_length",
            field="document_reference",
        )
    _check_text("La referencia del justificante", document_reference)
    # Reservado a los asientos migrados (0011): un asiento nuevo debe tener justificante.
    if document_reference == LEGACY_DOCUMENT_REFERENCE:
        raise AccountingError(
            "Esa referencia de justificante está reservada a los asientos migrados: "
            "indica el justificante real.",
            code="reserved_reference",
            field="document_reference",
        )
    # Reservado a las facturas de venta (D-096), también en reversiones y en sus variantes
    # de forma completa (mayúsculas, separadores, guiones Unicode).
    if not invoice_reference and looks_like_invoice_reference(document_reference):
        raise AccountingError(
            f"El justificante {document_reference} se parece a un número de factura de "
            "venta (FV-AAAA-NNNNNN), forma reservada a los asientos que genera la emisión "
            "de facturas: usa otra referencia. Si es la factura de un tercero, añade un "
            "prefijo (p. ej. «PROV FV…»).",
            code="reserved_invoice_reference",
            field="document_reference",
        )
    if document_date is not None:
        if not isinstance(document_date, datetime.date) or isinstance(
            document_date, datetime.datetime
        ):
            raise AccountingError(
                "La fecha del justificante no es válida.",
                code="invalid_date",
                field="document_date",
            )
        if document_date > current:
            raise AccountingError(
                f"La fecha del justificante ({document_date.isoformat()}) no puede ser "
                f"posterior a hoy ({current.isoformat()}).",
                code="after_entry",
                field="document_date",
            )


@transaction.atomic
def reverse_entry(
    entry: JournalEntry,
    *,
    date: datetime.date,
    user: User,
    document_reference: str,
    document_date: datetime.date | None = None,
    description: str = "",
    allocations: dict[int, Decimal] | None = None,
    previous_corrections: int = 0,
) -> JournalEntry:
    """Corrige un asiento con un storno (ver ``_storno_lines``), en el mismo diario. La
    reversión lleva su propio justificante (decisión del usuario): obligatorio y con las
    mismas reglas que el de un asiento. Ningún valor por defecto: la interfaz podrá
    proponer "Corrección de {número}"."""
    require_company_role(user, permissions.REVERSE_ENTRY_ROLES)
    # Serializar correcciones sin conceder UPDATE sobre asientos inmutables.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [entry.pk])
    entry = JournalEntry.objects.select_related("journal", "fiscal_year").get(pk=entry.pk)
    if entry.reversal_of_id is not None:
        raise AccountingError(
            f"El asiento {entry.number} ya es una reversión; no se puede revertir.",
            code="is_reversal",
        )
    corrections = JournalEntry.objects.filter(reversal_of=entry)
    if corrections.filter(is_partial=False).exists():
        raise AccountingError(
            f"El asiento {entry.number} ya está revertido.", code="already_reversed"
        )
    if corrections.count() != previous_corrections:
        raise AccountingError(
            "El saldo ha cambiado. Recarga el asiento antes de corregirlo.",
            code="stale_correction",
        )
    # Función 6a: el asiento de una factura emitida no se revierte; la factura se corrige
    # con un abono (función 6c). También lo impide la base (invoicing_entry_reversal_guard).
    # Que la rectificación deba ser siempre un documento: POR VERIFICAR (FA15).
    from apps.invoicing.models import Invoice

    invoice_number = (
        Invoice.objects.filter(journal_entry=entry).values_list("number", flat=True).first()
    )
    if invoice_number is not None:
        raise AccountingError(
            f"El asiento {entry.number} es el de la factura {invoice_number}: no se revierte. "
            "Una factura emitida se corrige con un abono.",
            code="sales_invoice_entry",
        )
    # Función 6b: tampoco el de una factura de compra registrada (se corregirá con la 6c,
    # como D-082). También lo impide la base (invoicing_purchase_entry_reversal_guard).
    from apps.invoicing.models import PurchaseInvoice

    purchase_number = (
        PurchaseInvoice.objects.filter(journal_entry=entry).values_list("number", flat=True).first()
    )
    if purchase_number is not None:
        raise AccountingError(
            f"El asiento {entry.number} es el de la factura de compra {purchase_number}: no se "
            "revierte. Una factura de compra registrada se corregirá con un documento "
            "rectificativo (función 6c).",
            code="purchase_invoice_entry",
        )
    if date < entry.date:
        raise AccountingError(
            "La reversión no puede tener fecha anterior al asiento original.",
            code="before_original",
            field="date",
        )
    # Decisión del usuario (17-12-2026), provisional hasta la segunda consulta al contador
    # (1.6): no se hace storno en otro ejercicio. Restaría en el ejercicio actual gastos o
    # ingresos del anterior; los errores de ejercicios anteriores van contra la 12 (A10).
    # POR VERIFICAR.
    if date > entry.fiscal_year.end_date:
        raise AccountingError(
            f"El asiento {entry.number} es del ejercicio que terminó el "
            f"{entry.fiscal_year.end_date:%d/%m/%Y}: no se puede corregir con un storno en "
            "otro ejercicio. Registra un asiento de corrección contra la cuenta 12 "
            "(errores de ejercicios anteriores).",
            code="other_fiscal_year",
            field="date",
        )

    description = (description or "").strip() or f"Reversión del asiento {entry.number}"
    try:
        return _post_entry(
            date=date,
            description=description,
            lines=None,
            user=user,
            document_reference=document_reference,
            document_date=document_date,
            reversal_of=entry,
            allocations=allocations,
        )
    except IntegrityError as exc:
        # Solo la restricción de "una sola reversión definitiva" significa "ya está revertido";
        # cualquier otro error de integridad se propaga tal cual.
        if _constraint_name(exc) == REVERSED_ONCE_CONSTRAINT:
            raise AccountingError(
                f"El asiento {entry.number} ya está revertido.", code="already_reversed"
            ) from exc
        raise


def _check_deactivated_accounts_end_at_zero(company: Company, lines: list[LineInput]) -> None:
    """Una reversión no puede dejar saldo en una cuenta desactivada (decisión del
    usuario, opción b): la exención de cuenta activa solo vale si la cuenta queda a cero.

    Se llama con las cuentas ya bloqueadas FOR SHARE y releídas: activar o desactivar
    (FOR UPDATE) no puede cambiar entre la lectura y la contabilización. Concurrencia
    entre reversiones: una cuenta solo se desactiva con saldo cero y solo se aceptan
    reversiones que la dejan a cero, así que cada reversión aceptada tiene efecto neto
    cero en ella y dos reversiones simultáneas no pueden sumar un saldo.
    Solo en el servicio: es una regla de uso, como la de desactivar con saldo; la base
    sigue exigiendo que las cuentas desactivadas sean las del asiento revertido.
    """
    effect: dict[int, Decimal] = {}
    accounts: dict[int, Account] = {}
    for line in lines:
        if not line.account.is_active:
            accounts[line.account.pk] = line.account
            effect[line.account.pk] = effect.get(line.account.pk, ZERO) + line.debit - line.credit
    if not accounts:
        return
    current = {
        row["account_id"]: row["debit"] - row["credit"]
        for row in JournalEntryLine.objects.filter(account_id__in=accounts)
        .values("account_id")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    }
    for pk in sorted(accounts, key=lambda pk: accounts[pk].code):
        final = current.get(pk, ZERO) + effect[pk]
        if final != ZERO:
            raise AccountingError(
                f"La reversión dejaría la cuenta {accounts[pk].code} desactivada con saldo "
                f"{format_amount(final, company.base_currency)}; "
                "un administrador debe reactivarla antes.",
                code="inactive_account_balance",
            )


def _check_deactivated_parties_end_at_zero(company: Company, lines: list[LineInput]) -> None:
    """Una reversión no puede dejar saldo a un tercero desactivado en ninguna cuenta: un
    tercero solo se desactiva con saldo cero en todas (D-062), y la exención de tercero
    activo de las reversiones solo vale si lo deja a cero. Mismo razonamiento que
    ``_check_deactivated_accounts_end_at_zero``: se llama con los terceros ya bloqueados
    FOR SHARE y releídos, cada reversión aceptada tiene efecto neto cero y dos
    reversiones simultáneas no pueden sumar un saldo. Solo en el servicio, como la regla
    de desactivar con saldo."""
    effect: dict[tuple[int, int], Decimal] = {}
    parties: dict[int, Party] = {}
    codes: dict[int, str] = {}
    for line in lines:
        party = line.party
        if isinstance(party, Party) and not party.is_active:
            parties[party.pk] = party
            codes[line.account.pk] = line.account.code
            key = (party.pk, line.account.pk)
            effect[key] = effect.get(key, ZERO) + line.debit - line.credit
    if not parties:
        return
    current = {
        (row["party_id"], row["account_id"]): row["debit"] - row["credit"]
        for row in JournalEntryLine.objects.filter(party_id__in=parties, account_id__in=codes)
        .values("party_id", "account_id")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    }
    for party_id, account_id in sorted(effect, key=lambda k: (k[0], codes[k[1]])):
        final = current.get((party_id, account_id), ZERO) + effect[(party_id, account_id)]
        if final != ZERO:
            raise AccountingError(
                f"La reversión dejaría al tercero {parties[party_id]}, desactivado, con saldo "
                f"{format_amount(final, company.base_currency)} en la cuenta "
                f"{codes[account_id]}; reactívalo antes.",
                code="inactive_party_balance",
            )


def format_amount(amount: Decimal, currency: str) -> str:
    """Importe con los decimales de la moneda (ISO 4217): XAF 1000, EUR 12.50."""
    return str(amount.quantize(Decimal(1).scaleb(-CURRENCY_DECIMALS[currency])))


# --------------------------------------------------------------------------- storno
#
# CORRECCIÓN DE ASIENTOS (decisión del usuario del 16-12-2026, siguiendo al contador
# local: «exclusivamente mediante storno en negativo», AUDCIF art. 20 según él; sustituye
# la inversión de Debe y Haber). Criterios de la segunda consulta
# (docs/respuestas-contador/cruce-consulta-2.md):
#   1.1 Forma: mismas cuentas, en la MISMA columna, con todos los importes en negativo
#       (también ``amount_currency``; el tipo de cambio no cambia de signo).
#   1.2 D-229: corrección por línea o anulación del saldo pendiente.
#   1.3 Fecha: la de la corrección (la elige el usuario, no anterior al original).
#   1.4 Sumas: los negativos restan en su columna (Debe 100 y Debe −100 suman 0). Los
#       informes suman las columnas tal cual, así que los movimientos son netos.
#   1.5 Facturas: sus asientos no se revierten (D-082); la nota de crédito (6c) queda
#       pendiente de implementación.
# Dónde cambiar cada criterio: la forma, aquí (``_storno_lines``) y en la base
# (``accounting_check_entry`` V5 y las CHECK de la línea, migración 0021); el parcial y la
# fecha, en ``reverse_entry``; las sumas no necesitan código.
# Las reversiones anteriores a la 0021 (columnas intercambiadas, importes positivos,
# ``is_storno = False``) siguen siendo válidas como histórico; se distinguen por su forma.


def _correction_lines(
    entry: JournalEntry, allocations: dict[int, Decimal] | None
) -> tuple[list[LineInput], bool]:
    lines = _storno_lines(entry)
    used = {
        row["original_line_no"]: row["d"] + row["c"]
        for row in JournalEntryLine.objects.filter(entry__reversal_of=entry, entry__is_partial=True)
        .values("original_line_no")
        .annotate(d=Sum("debit"), c=Sum("credit"))
    }
    if allocations is None and not used:
        return lines, False
    if any(line.currency for line in lines):
        raise AccountingError(
            "Solo se admite storno parcial en moneda base.", code="foreign_storno"
        )
    remaining = {
        i: -line.debit - line.credit + used.get(i, ZERO) for i, line in enumerate(lines, 1)
    }
    available = {i: n for i, n in remaining.items() if n > ZERO}
    selected = available if allocations is None else allocations
    if (
        not isinstance(selected, dict)
        or len(selected) < 2
        or any(
            type(i) is not int
            or i not in available
            or not isinstance(n, Decimal)
            or not n.is_finite()
            or not ZERO < n <= available[i]
            for i, n in selected.items()
        )
    ):
        raise AccountingError(
            "Selecciona líneas con importes positivos que no superen el saldo pendiente.",
            code="invalid_storno",
        )
    result = [
        replace(
            lines[i - 1],
            original_line_no=i,
            debit=-amount if lines[i - 1].debit else ZERO,
            credit=-amount if lines[i - 1].credit else ZERO,
        )
        for i, amount in sorted(selected.items())
    ]
    return result, selected != available


def _storno_lines(entry: JournalEntry) -> list[LineInput]:
    """Líneas del storno: las del original, en el mismo orden y en la misma columna, con
    el Debe, el Haber y el importe en moneda en negativo, y el mismo tercero. La base
    exige exactamente esta forma (migración 0021)."""
    return [
        LineInput(
            account=line.account,
            # ZERO - x y no -x: el cero queda "0.00" y no "-0.00" (auditoría).
            debit=ZERO - line.debit,
            credit=ZERO - line.credit,
            description=line.description,
            currency=line.currency,
            amount_currency=None if line.amount_currency is None else ZERO - line.amount_currency,
            exchange_rate=line.exchange_rate,
            party=line.party,
        )
        for line in entry.lines.select_related("account", "party").order_by("line_no")
    ]


def _constraint_name(exc: IntegrityError) -> str | None:
    """Nombre de la restricción violada según el diagnóstico de psycopg (o None)."""
    diag = getattr(exc.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None)


def _lock_company_for_entry(company_id: int) -> Company:
    """Bloquea la empresa en modo compartido y la relee.

    FOR SHARE: los asientos de una misma empresa no se esperan entre sí, pero un cambio
    de moneda base (UPDATE) espera a que terminen, y después su trigger los ve.
    """
    _lock_company_shared(company_id)
    return Company.objects.get(pk=company_id)


def _lock_company_shared(company_id: int) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT id FROM core_company WHERE id = %s FOR SHARE", [company_id])


@transaction.atomic
def change_base_currency(*, currency: str, user: User) -> Company:
    """Cambia la moneda base de la empresa activa. Solo si aún no tiene asientos ni
    facturas: sus importes están en la moneda base y cambiarla los reinterpretaría.
    También lo impide Postgres (trigger accounting_company_currency_guard).

    Bloquea la empresa en exclusiva: no llamar en una transacción que contabiliza
    (ver la regla de bloqueos en la cabecera del módulo)."""
    require_company_role(user, permissions.CHANGE_BASE_CURRENCY_ROLES)
    company = Company.objects.select_for_update().get(pk=require_current_company_id())
    if currency not in CURRENCY_DECIMALS:
        raise AccountingError(
            f"Moneda {currency} no admitida.", code="unsupported_currency", field="base_currency"
        )
    old = company.base_currency
    if old == currency:
        return company
    if JournalEntry.objects.exists():
        raise AccountingError(
            "La empresa ya tiene asientos: no se puede cambiar su moneda base.",
            code="has_entries",
            field="base_currency",
        )
    # Función 6a: tampoco con facturas (también borradores, que llevan la moneda base).
    # Import diferido: la facturación depende de la contabilidad, no al revés. También lo
    # impide la base (trigger invoicing_company_currency_guard).
    from apps.invoicing.models import CompanyFiscalProfile, Invoice

    if Invoice.objects.exists():
        raise AccountingError(
            "La empresa ya tiene facturas: no se puede cambiar su moneda base.",
            code="has_invoices",
            field="base_currency",
        )
    # Función 6b: ni con facturas de compra (también borradores). También en la base
    # (trigger invoicing_purchase_company_currency_guard).
    from apps.invoicing.models import PurchaseInvoice

    if PurchaseInvoice.objects.exists():
        raise AccountingError(
            "La empresa ya tiene facturas de compra: no se puede cambiar su moneda base.",
            code="has_purchases",
            field="base_currency",
        )
    # El capital social de los datos fiscales está en la moneda base: debe caber en los
    # decimales de la nueva (p. ej. 1000.50 EUR no pasa a XAF). También en la base.
    capital = (
        CompanyFiscalProfile.objects.filter(share_capital__isnull=False)
        .values_list("share_capital", flat=True)
        .first()
    )
    places = Decimal(1).scaleb(-CURRENCY_DECIMALS[currency])
    if capital is not None and capital != capital.quantize(places, rounding=ROUND_DOWN):
        raise AccountingError(
            f"El capital social de los datos fiscales ({capital:f}) tiene decimales que la "
            f"moneda {currency} no admite: corrígelo antes de cambiar la moneda base.",
            code="capital_precision",
            field="base_currency",
        )
    company.base_currency = currency
    company.save(update_fields=["base_currency"])
    audit.record(
        action=AuditAction.UPDATE,
        obj=company,
        user=user,
        changes={"base_currency": [old, currency]},
    )
    return company


def _lock_and_refresh_accounts(lines: list[LineInput]) -> list[LineInput]:
    """Bloquea en modo compartido las cuentas del asiento y relee su estado.

    FOR SHARE: varios asientos sobre la misma cuenta no se esperan entre sí, pero sí
    esperan a quien esté creando una subcuenta o desactivándola (FOR UPDATE), y
    después se valida con el estado ya confirmado. Orden por id: sin interbloqueos.
    """
    ids = sorted({line.account.pk for line in lines if isinstance(line.account, Account)})
    if not ids:
        return lines
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM accounting_account WHERE id = ANY(%s) ORDER BY id FOR SHARE", [ids]
        )
    fresh = Account.objects.in_bulk(ids)
    return [
        replace(line, account=fresh.get(line.account.pk, line.account))
        if isinstance(line.account, Account)
        else line
        for line in lines
    ]


def _lock_and_refresh_parties(lines: list[LineInput]) -> list[LineInput]:
    """Bloquea en modo compartido los terceros del asiento y relee su estado, DESPUÉS de
    las cuentas (mismo orden que el trigger accounting_line_guard).

    FOR SHARE: varios asientos con el mismo tercero no se esperan entre sí, pero sí
    esperan a quien lo esté desactivando o editando (FOR NO KEY UPDATE, ver
    ``apps.parties.services``), y después se valida con el estado ya confirmado. Orden por
    id: sin interbloqueos. Solo la empresa activa (filtro explícito además de la RLS):
    un tercero de otra empresa no se bloquea ni se encuentra.
    """
    ids = sorted({line.party.pk for line in lines if isinstance(line.party, Party)})
    if not ids:
        return lines
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM parties_party WHERE id = ANY(%s) AND company_id = %s "
            "ORDER BY id FOR SHARE",
            [ids, require_current_company_id()],
        )
    fresh = Party.objects.in_bulk(ids)
    return [
        replace(line, party=fresh.get(line.party.pk, line.party))
        if isinstance(line.party, Party)
        else line
        for line in lines
    ]


def _run_deferred_checks_now() -> None:
    """Ejecuta ya los triggers diferidos de partida doble (y vuelve a diferirlos), para
    que un error aparezca aquí y no al confirmar la transacción."""
    with connection.cursor() as cursor:
        cursor.execute(f"SET CONSTRAINTS {DEFERRED_CHECKS} IMMEDIATE")
        cursor.execute(f"SET CONSTRAINTS {DEFERRED_CHECKS} DEFERRED")


def _validate_entry(
    company: Company,
    date: datetime.date,
    description: str,
    lines: list[LineInput],
    *,
    is_reversal: bool = False,
) -> None:
    if not isinstance(date, datetime.date) or isinstance(date, datetime.datetime):
        raise AccountingError(
            "La fecha del asiento no es válida.", code="invalid_date", field="date"
        )
    if not description:
        raise AccountingError(
            "El concepto del asiento es obligatorio.", code="required", field="description"
        )
    _check_text("El concepto del asiento", description)
    if len(lines) < 2:
        raise AccountingError(
            "Un asiento necesita al menos dos líneas.", code="too_few_lines", field="lines"
        )
    if len(lines) > MAX_ENTRY_LINES:
        raise AccountingError(
            f"Un asiento admite como máximo {MAX_ENTRY_LINES} líneas.",
            code="too_many_lines",
            field="lines",
        )

    base = company.base_currency
    # Cuentas con subcuentas, en una sola consulta (antes, una por línea). Las cuentas
    # ya están bloqueadas FOR SHARE (_lock_and_refresh_accounts): nadie puede crearles
    # una subcuenta hasta que termine esta transacción.
    account_ids = {line.account.pk for line in lines if isinstance(line.account, Account)}
    with_children = set(
        Account.objects.filter(parent_id__in=account_ids).values_list("parent_id", flat=True)
    )
    total_debit = total_credit = ZERO
    for n, line in enumerate(lines, start=1):
        _validate_line(n, line, base, with_children, is_reversal=is_reversal)
        total_debit += line.debit
        total_credit += line.credit
    if total_debit != total_credit:
        raise AccountingError(
            f"El asiento no cuadra: Debe {total_debit} y Haber {total_credit}.",
            code="unbalanced_entry",
            field="lines",
        )


def _validate_line(
    n: int, line: LineInput, base: str, with_children: set[int], *, is_reversal: bool = False
) -> None:
    account = line.account
    if not isinstance(account, Account) or account.company_id != require_current_company_id():
        raise AccountingError(
            f"Línea {n}: la cuenta no existe en esta empresa.",
            code="not_found",
            field=f"lines.{n - 1}.account",
        )
    # Las reversiones están exentas (decisión del usuario, opción a): anular un asiento
    # ya registrado no es una operación nueva. Sus cuentas son las del original, que
    # reverse_entry copia; la base exige además que estén en el asiento revertido.
    if not account.is_active and not is_reversal:
        raise AccountingError(
            f"Línea {n}: la cuenta {account.code} está desactivada.",
            code="inactive_account",
            field=f"lines.{n - 1}.account",
        )
    if account.pk in with_children:
        raise AccountingError(
            f"Línea {n}: la cuenta {account.code} tiene subcuentas; usa una subcuenta.",
            code="has_children",
            field=f"lines.{n - 1}.account",
        )
    # Sin excepción para reversiones (no hace falta: una cuenta con movimientos no puede
    # dejar de admitirlos). También en la base (accounting_line_guard, migración 0013).
    if not account.allows_posting:
        raise AccountingError(
            f"Línea {n}: la cuenta {account.code} es solo de agrupación y no admite "
            "movimientos; usa una subcuenta.",
            code="not_postable",
            field=f"lines.{n - 1}.account",
        )
    _validate_line_party(n, line, is_reversal=is_reversal)
    # Las líneas de una reversión copian las del original: no se vuelven a juzgar (un
    # asiento anterior a esta regla no debe quedar irreversible).
    if not is_reversal and isinstance(line.description, str):
        _check_text(f"Línea {n}: el concepto", line.description)

    # Signo (storno, migración 0021): positivo en los asientos normales; en una
    # corrección, negativo y en la misma columna que el original (_storno_lines).
    for label, amount in (("Debe", line.debit), ("Haber", line.credit)):
        _validate_amount(n, label, amount, base, storno=is_reversal)
    if is_reversal:
        if (line.debit < 0) == (line.credit < 0):
            raise AccountingError(
                f"Línea {n}: una corrección (storno) lleva un importe negativo en el Debe o "
                "en el Haber, no en ambos.",
                code="invalid_sides",
                field=f"lines.{n - 1}",
            )
    elif (line.debit > 0) == (line.credit > 0):
        raise AccountingError(
            f"Línea {n}: indica un importe en el Debe o en el Haber, no ambos.",
            code="invalid_sides",
            field=f"lines.{n - 1}",
        )

    foreign = (line.currency, line.amount_currency, line.exchange_rate)
    if any(v is not None for v in foreign):
        if any(v is None for v in foreign):
            raise AccountingError(
                f"Línea {n}: moneda, importe en moneda y tipo de cambio van juntos.",
                code="missing_exchange_data",
                field=f"lines.{n - 1}",
            )
        if line.currency not in CURRENCY_DECIMALS:
            raise AccountingError(
                f"Línea {n}: moneda {line.currency} no admitida.",
                code="unsupported_currency",
                field=f"lines.{n - 1}.currency",
            )
        if line.currency == base:
            raise AccountingError(
                f"Línea {n}: la moneda extranjera no puede ser la moneda base.",
                code="base_currency",
                field=f"lines.{n - 1}.currency",
            )
        _validate_amount(
            n, "Importe en moneda", line.amount_currency, line.currency, storno=is_reversal
        )
        if is_reversal and line.amount_currency >= 0:
            raise AccountingError(
                f"Línea {n}: en una corrección (storno), el importe en moneda debe ser negativo.",
                code="negative_required",
                field=f"lines.{n - 1}.amount_currency",
            )
        if not is_reversal and line.amount_currency <= 0:
            raise AccountingError(
                f"Línea {n}: el importe en moneda debe ser positivo.",
                code="positive_required",
                field=f"lines.{n - 1}.amount_currency",
            )
        rate = line.exchange_rate
        if not isinstance(rate, Decimal) or not rate.is_finite() or rate <= 0:
            raise AccountingError(
                f"Línea {n}: el tipo de cambio debe ser un decimal positivo.",
                code="positive_required",
                field=f"lines.{n - 1}.exchange_rate",
            )
        if rate != rate.quantize(Decimal(1).scaleb(-RATE_DECIMALS)) or rate >= MAX_RATE:
            raise AccountingError(
                f"Línea {n}: el tipo de cambio admite como máximo {RATE_DECIMALS} decimales "
                f"y debe ser menor que {MAX_RATE}.",
                code="precision",
                field=f"lines.{n - 1}.exchange_rate",
            )
        # La coherencia importe x tipo = importe en moneda base y su redondeo: POR VERIFICAR.


def _validate_line_party(n: int, line: LineInput, *, is_reversal: bool) -> None:
    """Tercero de la línea (función 5, decisión del usuario; también en la base,
    ``accounting_line_guard``): obligatorio si la cuenta lo exige y prohibido si no; de
    la empresa activa y activo. Las reversiones están exentas de "activo", como con las
    cuentas: el tercero es el del asiento original (``_storno_lines``)."""
    account, party = line.account, line.party
    if party is not None and (
        not isinstance(party, Party) or party.company_id != require_current_company_id()
    ):
        raise AccountingError(
            f"Línea {n}: el tercero no existe en esta empresa.",
            code="not_found",
            field=f"lines.{n - 1}.party",
        )
    if account.requires_party and party is None:
        raise AccountingError(
            f"Línea {n}: la cuenta {account.code} exige un tercero (cliente, proveedor...).",
            code="required",
            field=f"lines.{n - 1}.party",
        )
    if not account.requires_party and party is not None:
        raise AccountingError(
            f"Línea {n}: la cuenta {account.code} no admite tercero.",
            code="not_allowed",
            field=f"lines.{n - 1}.party",
        )
    if party is not None and not party.is_active and not is_reversal:
        raise AccountingError(
            f"Línea {n}: el tercero {party} está desactivado.",
            code="inactive_party",
            field=f"lines.{n - 1}.party",
        )


def _validate_amount(n: int, label: str, amount, currency: str, *, storno: bool = False) -> None:
    """Importe de una línea. ``storno``: la línea es de una corrección y el importe no
    puede ser positivo; si no, no puede ser negativo (los negativos solo los genera
    ``reverse_entry``)."""
    # Nunca float (regla 1): solo Decimal.
    if not isinstance(amount, Decimal) or not amount.is_finite():
        raise AccountingError(
            f"Línea {n}: {label} debe ser un importe decimal.",
            code="invalid_amount",
            field=f"lines.{n - 1}",
        )
    if storno and amount > 0:
        raise AccountingError(
            f"Línea {n}: en una corrección (storno), {label} no puede ser positivo.",
            code="positive",
            field=f"lines.{n - 1}",
        )
    if not storno and amount < 0:
        raise AccountingError(
            f"Línea {n}: {label} no puede ser negativo. Los importes negativos solo los "
            "genera la corrección (storno) de un asiento: usa «Revertir» en el asiento que "
            "quieras corregir.",
            code="negative",
            field=f"lines.{n - 1}",
        )
    if abs(amount) > MAX_AMOUNT:
        raise AccountingError(
            f"Línea {n}: {label} supera el importe máximo admitido.",
            code="amount_limit",
            field=f"lines.{n - 1}",
        )
    decimals = CURRENCY_DECIMALS[currency]
    if amount != amount.quantize(Decimal(1).scaleb(-decimals)):
        raise AccountingError(
            f"Línea {n}: {label} admite como máximo {decimals} decimales en {currency}.",
            code="precision",
            field=f"lines.{n - 1}",
        )
