"""Pruebas adversariales de la función 2b-2a (diarios, fechas y justificante).

Complementan test_journals.py, test_dates_documents.py y test_api_journals.py con
casos límite que intentan saltarse las garantías:

- SQL directo: espacios Unicode en el justificante, longitudes 100/101 con caracteres
  multibyte, códigos de diario con caracteres no ASCII o saltos de línea, series con
  el id del diario relleno de ceros, reversiones con un justificante "casi igual" y
  zona horaria de la sesión distinta de Africa/Malabo.
- Servicio: códigos de diario no ASCII que al pasar a mayúsculas se vuelven ASCII.
- API: validación del diario y del justificante, colisión de códigos en minúsculas,
  filtros de la lista.
- Propiedades (hypothesis): numeración sin huecos por diario y año con altas,
  rechazos, transacciones deshechas y reversiones mezcladas al azar.
"""

import datetime
from collections import defaultdict

import pytest
from django.db import transaction
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.accounting import services
from apps.accounting.models import Journal, JournalEntry, Sequence, format_entry_number
from apps.accounting.services import AccountingError
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import (
    CHECK_VIOLATION,
    DAY,
    FK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    db_accepts,
    db_rejects,
    malabo_today,
    od_journal,
    raw_entry,
    raw_line,
    reverse_entry,
    simple_entry,
    sql,
)

pytestmark = pytest.mark.django_db

BASE = "/api/accounting"
ONE_DAY = datetime.timedelta(days=1)
STRING_TOO_LONG = "22001"

# Espacios Unicode que str.strip() de Python elimina (el servicio y DRF los quitan).
UNICODE_SPACES = {
    "nbsp": " ",
    "em_space": " ",
    "narrow_nbsp": " ",
    "ideographic": "　",
    "line_separator": " ",
    "mixed": "  \t　 ",
}


@pytest.fixture
def ctx_a(company_a, ledger_a, admin_a):
    with company_context(company_a):
        yield ledger_a


def _raw(company, user, ledger, **entry_kwargs):
    def run():
        entry_id = raw_entry(company.pk, user.pk, **entry_kwargs)
        raw_line(company.pk, entry_id, 1, ledger["601"].pk, debit="100")
        raw_line(company.pk, entry_id, 2, ledger["571"].pk, credit="100")
        return entry_id

    return run


def _raw_reversal(company, user, ledger, original, **entry_kwargs):
    """Storno por SQL directo de un asiento 601/571 de 1000 (misma columna, en negativo,
    migración 0021)."""

    def run():
        entry_id = raw_entry(company.pk, user.pk, reversal_of_id=original.pk, **entry_kwargs)
        raw_line(company.pk, entry_id, 1, ledger["601"].pk, debit="-1000")
        raw_line(company.pk, entry_id, 2, ledger["571"].pk, credit="-1000")
        return entry_id

    return run


def _insert_journal(company_id, code):
    sql(
        "INSERT INTO accounting_journal (company_id, code, name, is_active, created_at) "
        "VALUES (%s, %s, 'SQL directo', true, now())",
        [company_id, code],
    )


# ===================================================== justificante: SQL directo


@pytest.mark.parametrize("reference", UNICODE_SPACES.values(), ids=UNICODE_SPACES.keys())
def test_database_rejects_document_reference_made_only_of_unicode_spaces(
    company_a, ctx_a, admin_a, reference
):
    """La CHECK entry_document_reference debe ser igual de estricta que el servicio,
    que descarta cualquier espacio Unicode (str.strip)."""
    run = _raw(company_a, admin_a, ctx_a, document_reference=reference)
    assert db_rejects(run) == CHECK_VIOLATION


def test_database_accepts_document_reference_of_100_multibyte_characters(company_a, ctx_a, admin_a):
    """El límite es de 100 caracteres, no de 100 bytes (ñ, €, emoji: 2 a 4 bytes)."""
    reference = "ñ€😀" * 33 + "ß"
    assert len(reference) == 100
    entry_id = db_accepts(_raw(company_a, admin_a, ctx_a, document_reference=reference))
    assert JournalEntry.objects.get(pk=entry_id).document_reference == reference


def test_database_rejects_document_reference_of_101_characters(company_a, ctx_a, admin_a):
    run = _raw(company_a, admin_a, ctx_a, document_reference="€" * 101)
    assert db_rejects(run) == STRING_TOO_LONG


# ===================================================== justificante: servicio


@pytest.mark.parametrize("reference", UNICODE_SPACES.values(), ids=UNICODE_SPACES.keys())
def test_service_rejects_document_reference_made_only_of_unicode_spaces(ctx_a, admin_a, reference):
    with pytest.raises(AccountingError, match="justificante es obligatoria"):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"], document_reference=reference)
    assert JournalEntry.objects.count() == 0
    assert not Sequence.objects.exists()


def test_service_counts_document_reference_length_in_characters(ctx_a, admin_a):
    ok = simple_entry(admin_a, ctx_a["601"], ctx_a["571"], document_reference="€" * 100)
    assert ok.document_reference == "€" * 100
    with pytest.raises(AccountingError, match="100 caracteres"):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"], document_reference="😀" * 101)


def test_service_length_limit_applies_after_trimming(ctx_a, admin_a):
    """100 caracteres útiles rodeados de espacios: se recortan y se aceptan."""
    entry = simple_entry(
        admin_a, ctx_a["601"], ctx_a["571"], document_reference="  " + "x" * 100 + "　"
    )
    assert entry.document_reference == "x" * 100


# ===================================================== reversión: SQL directo


@pytest.fixture
def documented_original(ctx_a, admin_a):
    """Asiento con referencia y fecha de justificante."""
    return simple_entry(
        admin_a, ctx_a["601"], ctx_a["571"], document_reference="FAC-1", document_date=DAY
    )


@pytest.mark.parametrize(
    "document",
    [
        {"document_reference": "FAC-1 "},  # espacio final
        {"document_reference": "fac-1"},  # mayúsculas/minúsculas
        {"document_reference": "NC-2026-0001"},  # justificante distinto
        {"document_reference": "FAC-1", "document_date": "2026-02-28"},  # otra fecha
        {"document_reference": "FAC-1", "document_date": None},  # sin fecha
    ],
    ids=["trailing_space", "case", "other", "other_date", "no_date"],
)
def test_database_accepts_reversal_with_its_own_document(
    documented_original, company_a, ctx_a, admin_a, document
):
    """Decisión del usuario (sustituye a la herencia): la reversión lleva su propio
    justificante; la base ya no lo compara con el del original."""
    db_accepts(_raw_reversal(company_a, admin_a, ctx_a, documented_original, **document))


def test_database_still_rejects_reversal_with_blank_document(
    documented_original, company_a, ctx_a, admin_a
):
    run = _raw_reversal(company_a, admin_a, ctx_a, documented_original, document_reference=" ")
    assert db_rejects(run) == CHECK_VIOLATION


def test_database_rejects_reversal_of_an_entry_of_another_company(
    company_a, company_b, ledger_b, admin_b, ctx_a, admin_a
):
    with company_context(company_b):
        foreign = simple_entry(admin_b, ledger_b["601"], ledger_b["571"])
    run = _raw_reversal(company_a, admin_a, ctx_a, foreign, document_reference="X")
    assert db_rejects(run) == FK_VIOLATION


# ===================================================== numeración: SQL directo


def test_database_ignores_a_series_with_zero_padded_journal_id(company_a, ctx_a, admin_a):
    """``journal_entry:0{id}:2026`` cumple el formato pero no es la serie del diario:
    un número sacado de ella no vale para un asiento."""
    od = od_journal()

    def run():
        number = services._next_number(f"journal_entry:0{od.pk}:2026")
        entry_id = raw_entry(company_a.pk, admin_a.pk, number=number, journal_id=od.pk)
        raw_line(company_a.pk, entry_id, 1, ctx_a["601"].pk, debit="1")
        raw_line(company_a.pk, entry_id, 2, ctx_a["571"].pk, credit="1")

    assert db_rejects(run) == CHECK_VIOLATION


def test_database_rejects_a_series_pointing_to_a_journal_of_another_company(
    company_b, ctx_a, admin_a
):
    """Una serie con el id de un diario ajeno nunca tiene asiento: hueco al confirmar."""
    with company_context(company_b):
        foreign = od_journal().pk
    run = lambda: services._next_number(f"journal_entry:{foreign}:2026")  # noqa: E731
    assert db_rejects(run) == CHECK_VIOLATION


def test_database_rejects_changing_the_id_of_a_journal_with_entries(ctx_a, admin_a):
    """El id forma parte de la clave de la serie: no puede cambiar. La aplicación solo
    tiene UPDATE de name e is_active (y el trigger lo impide a cualquier rol)."""
    simple_entry(admin_a, ctx_a["601"], ctx_a["571"])
    od = od_journal()
    run = lambda: sql("UPDATE accounting_journal SET id = id + 100000")  # noqa: E731
    assert db_rejects(run) == INSUFFICIENT_PRIVILEGE
    assert Journal.objects.get().pk == od.pk


@pytest.mark.parametrize(
    "code", ["ÁB", "Od", "ΟΔ", "VE\n", "KA", "Vİ"], ids=repr
)  # Kelvin, I con punto
def test_database_rejects_journal_codes_with_non_ascii_or_control_characters(
    company_a, ctx_a, code
):
    assert db_rejects(lambda: _insert_journal(company_a.pk, code)) == CHECK_VIOLATION


# ===================================================== "hoy": zona horaria de la sesión


@pytest.mark.parametrize("session_tz", ["Pacific/Kiritimati", "Pacific/Pago_Pago", "UTC"])
def test_today_does_not_depend_on_the_session_time_zone(ctx_a, session_tz):
    expected = services.today()
    sql(f"SET LOCAL TIME ZONE '{session_tz}'")
    assert services.today() == expected


def test_database_rejects_tomorrow_in_malabo_even_if_it_is_today_in_the_session_zone(
    company_a, ctx_a, admin_a
):
    """UTC+14: la sesión puede estar ya en "mañana"; manda Africa/Malabo."""
    sql("SET LOCAL TIME ZONE 'Pacific/Kiritimati'")
    tomorrow = malabo_today() + ONE_DAY
    run = _raw(company_a, admin_a, ctx_a, year=tomorrow.year, date=tomorrow.isoformat())
    assert db_rejects(run) == CHECK_VIOLATION


def test_database_accepts_today_in_malabo_even_if_it_is_tomorrow_for_the_session(
    company_a, ctx_a, admin_a
):
    """UTC-11: la sesión puede estar aún en "ayer"; manda Africa/Malabo."""
    sql("SET LOCAL TIME ZONE 'Pacific/Pago_Pago'")
    today = malabo_today()
    db_accepts(_raw(company_a, admin_a, ctx_a, year=today.year, date=today.isoformat()))


def test_service_rejects_future_date_whatever_the_session_time_zone(ctx_a, admin_a):
    sql("SET LOCAL TIME ZONE 'Pacific/Kiritimati'")
    with pytest.raises(AccountingError, match="posterior a hoy"):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"], date=malabo_today() + ONE_DAY)


# ===================================================== códigos de diario: servicio


@pytest.mark.parametrize(
    "code",
    [
        "ß",  # "ß".upper() == "SS"
        "ſı",  # s larga + i sin punto: upper() == "SI"
        "ﬀ",  # ligadura ff: upper() == "FF"
        "ııı",  # upper() == "III"
    ],
    ids=["sharp_s", "long_s_dotless_i", "ff_ligature", "dotless_i"],
)
def test_service_rejects_non_ascii_journal_codes_that_uppercase_to_ascii(ctx_a, admin_a, code):
    with pytest.raises(AccountingError, match="2 a 5"):
        services.create_journal(code=code, name="X", user=admin_a)
    assert Journal.objects.count() == 1


@pytest.mark.parametrize("code", ["od", "Od", " oD ", "OD\t"])
def test_service_rejects_lowercase_codes_that_collide_with_an_existing_journal(
    ctx_a, admin_a, code
):
    with pytest.raises(AccountingError, match="Ya existe el diario OD"):
        services.create_journal(code=code, name="X", user=admin_a)
    assert Journal.objects.count() == 1


def test_inactive_journal_still_blocks_its_code(ctx_a, admin_a):
    sales = services.create_journal(code="VEN", name="Ventas", user=admin_a)
    services.set_journal_active(sales, is_active=False, user=admin_a)
    with pytest.raises(AccountingError, match="Ya existe el diario VEN"):
        services.create_journal(code="ven", name="Ventas 2", user=admin_a)


def test_deactivating_one_journal_does_not_affect_the_others(ctx_a, admin_a):
    sales = services.create_journal(code="VEN", name="Ventas", user=admin_a)
    services.set_journal_active(od_journal(), is_active=False, user=admin_a)
    entry = simple_entry(admin_a, ctx_a["571"], ctx_a["701"], journal=sales)
    assert entry.number == "VEN-2026-000001"


@pytest.mark.no_fiscal_years
def test_reversal_in_deactivated_journal_in_a_new_year_opens_that_year_series(ctx_a, admin_a):
    """Ejercicio de 18 meses (2025-07 a 2026-12): el storno del 1 de enero está en el
    mismo ejercicio que el original (regla other_fiscal_year) pero en otro año natural,
    y abre la serie de ese año del diario desactivado."""
    services.create_fiscal_year(
        start_date=datetime.date(2025, 7, 1), end_date=datetime.date(2026, 12, 31), user=admin_a
    )
    sales = services.create_journal(code="VEN", name="Ventas", user=admin_a)
    original = simple_entry(
        admin_a, ctx_a["571"], ctx_a["701"], journal=sales, date=datetime.date(2025, 12, 31)
    )
    services.set_journal_active(sales, is_active=False, user=admin_a)
    reversal = reverse_entry(original, date=datetime.date(2026, 1, 1), user=admin_a)
    assert (original.number, reversal.number) == ("VEN-2025-000001", "VEN-2026-000001")
    assert reversal.fiscal_year_id == original.fiscal_year_id
    assert (original.registration_number, reversal.registration_number) == (1, 2)
    with pytest.raises(AccountingError, match="desactivado"):
        simple_entry(admin_a, ctx_a["571"], ctx_a["701"], journal=sales)


# ===================================================== API


@pytest.fixture
def api(admin_a, company_a, client_for):
    client = client_for(admin_a)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company_a),
    )
    return client


def _body(ledger, journal_id, **extra):
    return {
        "journal": journal_id,
        "date": "2026-03-02",
        "description": "Venta al contado",
        "document_reference": "FV-1",
        "lines": [
            {"account": ledger["571"].pk, "debit": "500"},
            {"account": ledger["701"].pk, "credit": "500"},
        ],
        **extra,
    }


def _entries(company):
    with company_context(company):
        return JournalEntry.objects.count()


def _od_id(company):
    with company_context(company):
        return od_journal().pk


_MISSING = object()


@pytest.mark.parametrize(
    "journal",
    [_MISSING, None, "", "abc", 0, -1, 2**63, 1.5, True, [1], {"id": 1}],
    ids=["absent", "null", "empty", "text", "zero", "negative", "over_bigint", "float",
         "bool", "list", "object"],
)  # fmt: skip
def test_api_entry_rejects_invalid_journal_values(api, company_a, ledger_a, journal):
    body = _body(ledger_a, _od_id(company_a))
    if journal is _MISSING:
        del body["journal"]
    else:
        body["journal"] = journal
    response = api.post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 400, response.content
    assert "journal" in response.json()
    assert _entries(company_a) == 0


@pytest.mark.parametrize(
    "reference",
    [_MISSING, None, "", "   ", " 　", "x" * 101, "€" * 101],
    ids=["absent", "null", "empty", "spaces", "unicode_spaces", "101_ascii", "101_multibyte"],
)
def test_api_entry_rejects_invalid_document_reference(api, company_a, ledger_a, reference):
    body = _body(ledger_a, _od_id(company_a))
    if reference is _MISSING:
        del body["document_reference"]
    else:
        body["document_reference"] = reference
    response = api.post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 400, response.content
    assert "document_reference" in response.json()
    assert _entries(company_a) == 0


@pytest.mark.parametrize("reference", ["x" * 100, "€" * 100, " " + "y" * 100 + " "])
def test_api_entry_accepts_document_reference_of_100_characters(
    api, company_a, ledger_a, reference
):
    body = _body(ledger_a, _od_id(company_a), document_reference=reference)
    response = api.post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 201, response.content
    assert response.json()["document_reference"] == reference.strip()


@pytest.mark.parametrize(
    "document_date", ["2026-02-30", "01/03/2026", "2026-03-01T00:00:00", 20260301, "mañana"]
)
def test_api_entry_rejects_malformed_document_date(api, company_a, ledger_a, document_date):
    body = _body(ledger_a, _od_id(company_a), document_date=document_date)
    response = api.post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 400, response.content
    assert "document_date" in response.json()
    assert _entries(company_a) == 0


def test_api_rejects_future_date_even_with_valid_document(api, company_a, ledger_a):
    with company_context(company_a):
        tomorrow = (malabo_today() + ONE_DAY).isoformat()
        today = malabo_today().isoformat()
    body = _body(ledger_a, _od_id(company_a), date=tomorrow, document_date=today)
    response = api.post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 400
    assert "no puede ser posterior a hoy" in response.json()["detail"]
    with company_context(company_a):
        assert not Sequence.objects.exists()


@pytest.mark.parametrize("code", ["od", "Od", " oD "])
def test_api_lowercase_journal_code_collides_with_existing(api, company_a, code):
    response = api.post(f"{BASE}/journals/", {"code": code, "name": "X"}, format="json")
    assert response.status_code == 400
    assert response.json() == {
        "detail": "Ya existe el diario OD.",
        "code": "duplicate",
        "field": "code",
    }
    with company_context(company_a):
        assert Journal.objects.count() == 1


@pytest.mark.parametrize(
    "code", ["ÓD", "ßß", "ΟΔ", "V N", "VE-1", "1VEN", "V", "VENTA1", 12, None, ""]
)
def test_api_rejects_invalid_journal_codes(api, company_a, code):
    response = api.post(f"{BASE}/journals/", {"code": code, "name": "X"}, format="json")
    assert response.status_code == 400, response.content
    assert "code" in response.json()
    with company_context(company_a):
        assert Journal.objects.count() == 1


def test_api_same_journal_code_in_two_companies_is_independent(
    api, company_a, company_b, admin_b, client_for
):
    """Crear VEN en A no impide crearlo en B, ni revela que existe en A."""
    response = api.post(f"{BASE}/journals/", {"code": "VEN", "name": "A"}, format="json")
    assert response.status_code == 201
    client_b = client_for(admin_b)
    client_b.credentials(
        HTTP_AUTHORIZATION=client_b._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company_b),
    )
    response = client_b.post(f"{BASE}/journals/", {"code": "ven", "name": "B"}, format="json")
    assert response.status_code == 201
    assert [j["code"] for j in client_b.get(f"{BASE}/journals/").json()["results"]] == [
        "OD",
        "VEN",
    ]


def test_api_cannot_create_entry_in_foreign_journal_by_header_switch(
    api, company_a, company_b, ledger_a, admin_a
):
    """El admin de A, sin membresía en B, no puede contabilizar con el Host de B."""
    api.credentials(
        HTTP_AUTHORIZATION=api._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company_b),
    )
    response = api.post(f"{BASE}/entries/", _body(ledger_a, _od_id(company_b)), format="json")
    assert response.status_code in (403, 404)
    assert _entries(company_b) == 0


def test_api_list_filters_by_journal_and_dates_together(api, company_a, ledger_a, admin_a):
    with company_context(company_a):
        sales = services.create_journal(code="VEN", name="Ventas", user=admin_a)
        simple_entry(admin_a, ledger_a["571"], ledger_a["701"], journal=sales, date=DAY)
        later = simple_entry(
            admin_a,
            ledger_a["571"],
            ledger_a["701"],
            journal=sales,
            date=datetime.date(2026, 4, 1),
        )
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"], date=datetime.date(2026, 4, 1))
    data = api.get(f"{BASE}/entries/?journal={sales.pk}&date_from=2026-03-15").json()
    assert [e["number"] for e in data["results"]] == [later.number]


def test_api_list_filter_by_deactivated_journal_still_lists_its_entries(
    api, company_a, ledger_a, admin_a
):
    with company_context(company_a):
        sales = services.create_journal(code="VEN", name="Ventas", user=admin_a)
        entry = simple_entry(admin_a, ledger_a["571"], ledger_a["701"], journal=sales)
        services.set_journal_active(sales, is_active=False, user=admin_a)
    data = api.get(f"{BASE}/entries/?journal={sales.pk}").json()
    assert [e["id"] for e in data["results"]] == [entry.pk]


def test_api_list_orders_by_year_then_journal_code_then_number(api, company_a, ledger_a, admin_a):
    with company_context(company_a):
        ban = services.create_journal(code="BAN", name="Banco", user=admin_a)
        for journal, date in [
            (None, datetime.date(2026, 1, 5)),
            (ban, datetime.date(2026, 1, 6)),
            (None, datetime.date(2025, 6, 1)),
            (ban, datetime.date(2026, 1, 7)),
        ]:
            extra = {"journal": journal} if journal else {}
            simple_entry(admin_a, ledger_a["601"], ledger_a["571"], date=date, **extra)
    numbers = [e["number"] for e in api.get(f"{BASE}/entries/").json()["results"]]
    assert numbers == ["OD-2025-000001", "BAN-2026-000001", "BAN-2026-000002", "OD-2026-000001"]


# ===================================================== propiedades: numeración


PROPERTY_SETTINGS = settings(
    max_examples=40,
    deadline=None,
    database=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
YEARS = [2024, 2025, 2026]
JOURNAL_CODES = ["OD", "VEN", "COM"]

operation = st.tuples(
    st.sampled_from(["post", "rejected", "rolled_back", "reverse"]),
    st.integers(min_value=0, max_value=len(JOURNAL_CODES) - 1),
    st.sampled_from(YEARS),
)


class _Rollback(Exception):
    pass


@PROPERTY_SETTINGS
@given(ops=st.lists(operation, min_size=1, max_size=25))
def test_numbering_is_gapless_per_journal_and_year_under_any_operation_mix(
    company_a, ledger_a, admin_a, ops
):
    """Para cualquier mezcla de asientos aceptados, rechazados por el servicio,
    deshechos tras numerarse y reversiones (que van al diario del original y a la serie
    del año de su fecha): cada serie (diario, año) es exactamente 1..n, su secuencia
    vale n, los números visibles son únicos y todo cuadra con lo esperado."""
    try:
        with transaction.atomic(), company_context(company_a):
            journals = [od_journal()] + [
                services.create_journal(code=code, name=code, user=admin_a)
                for code in JOURNAL_CODES[1:]
            ]
            expected: dict[tuple[int, int], int] = defaultdict(int)
            open_entries: list[JournalEntry] = []

            def post(journal, year):
                return simple_entry(
                    admin_a,
                    ledger_a["601"],
                    ledger_a["571"],
                    journal=journal,
                    date=datetime.date(year, 3, 1),
                )

            for kind, j, year in ops:
                journal = journals[j]
                if kind == "post":
                    entry = post(journal, year)
                    expected[(journal.pk, year)] += 1
                    assert entry.sequence_number == expected[(journal.pk, year)]
                    open_entries.append(entry)
                elif kind == "rejected":
                    with pytest.raises(AccountingError):
                        post(journal, 2099)  # fecha futura
                elif kind == "rolled_back":
                    with pytest.raises(_Rollback), transaction.atomic():
                        post(journal, year)
                        raise _Rollback
                else:  # reverse: el primer asiento pendiente con año <= year
                    target = next((e for e in open_entries if e.year <= year), None)
                    if target is None:
                        continue
                    if target.year < year:
                        # Storno en otro ejercicio (regla del 17-12-2026, POR VERIFICAR):
                        # rechazado sin consumir ningún número; el asiento sigue pendiente.
                        with pytest.raises(AccountingError) as excinfo:
                            reverse_entry(target, date=datetime.date(year, 3, 1), user=admin_a)
                        assert excinfo.value.code == "other_fiscal_year"
                        continue
                    open_entries.remove(target)
                    reversal = reverse_entry(target, date=datetime.date(year, 3, 1), user=admin_a)
                    assert reversal.journal_id == target.journal_id
                    expected[(target.journal_id, year)] += 1
                    assert reversal.sequence_number == expected[(target.journal_id, year)]

            stored: dict[tuple[int, int], list[int]] = defaultdict(list)
            for e in JournalEntry.objects.order_by("sequence_number"):
                stored[(e.journal_id, e.year)].append(e.sequence_number)
            assert {k: v for k, v in expected.items() if v} == {
                k: len(v) for k, v in stored.items()
            }
            for numbers in stored.values():
                assert numbers == list(range(1, len(numbers) + 1))

            sequences = {s.key: s.last_value for s in Sequence.objects.all()}
            total = sum(len(v) for v in stored.values())
            by_year: dict[int, list[int]] = defaultdict(list)
            for fiscal_year_id, number in JournalEntry.objects.order_by("id").values_list(
                "fiscal_year_id", "registration_number"
            ):
                by_year[fiscal_year_id].append(number)
            assert sequences == {
                services.ENTRY_SERIES.format(journal_id=jid, year=year): n
                for (jid, year), n in stored.items()
                for n in [len(n)]
            } | {
                services.REGISTRATION_SERIES.format(fiscal_year_id=fy): len(numbers)
                for fy, numbers in by_year.items()
            } | ({services.POSTING_SERIES: total} if total else {})
            # Número de registro: 1..n por ejercicio, en el orden de creación (0021); el
            # de contabilización, 1..total.
            for numbers in by_year.values():
                assert numbers == list(range(1, len(numbers) + 1))
            postings = list(
                JournalEntry.objects.order_by("id").values_list("posting_number", flat=True)
            )
            assert postings == list(range(1, total + 1))

            codes = {j.pk: j.code for j in journals}
            visible = [
                format_entry_number(codes[jid], year, n)
                for (jid, year), numbers in stored.items()
                for n in numbers
            ]
            assert len(visible) == len(set(visible))
            raise _Rollback
    except _Rollback:
        pass
