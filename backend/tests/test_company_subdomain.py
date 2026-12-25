"""Subdominio de empresa (D-111): formato y reservados (servicio y BD), inmutabilidad
para el rol de la aplicación, resolución del Host, comandos y admin."""

import copy
import io
import uuid

import pytest
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.db import DataError, IntegrityError, connection, connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.test import RequestFactory

from apps.core import subdomains
from apps.core.models import AuditLog, Company, Membership, Role, User
from apps.core.subdomains import (
    RESERVED_SUBDOMAINS,
    company_for_request,
    subdomain_error,
    subdomain_from_host,
    validate_subdomain,
)
from apps.core.tenancy import company_context

VALID = ["abc", "empresa-a", "a1b", "123", "a-b-c", "x" * 40, "malabo-sa-2026"]
INVALID = [
    "",
    "ab",  # 2 caracteres
    "x" * 41,
    "-abc",
    "abc-",
    "a--b",
    "xn--abc",
    "Empresa",
    "EMPRESA-A",
    "empresa_a",
    "empresa.a",
    "empresa a",
    " abc",
    "abc\n",
    "ñandu",
    "ａbc",  # ancho completo
    "abc​",
    None,
    123,
]


# ------------------------------------------------------------------- servicio (Python)


@pytest.mark.parametrize("value", VALID)
def test_valid_subdomains(value):
    assert subdomain_error(value) is None
    validate_subdomain(value)


@pytest.mark.parametrize("value", INVALID)
def test_invalid_subdomains(value):
    assert subdomain_error(value) == subdomains.FORMAT_MESSAGE
    with pytest.raises(ValidationError):
        validate_subdomain(value)


@pytest.mark.parametrize("value", RESERVED_SUBDOMAINS)
def test_reserved_subdomains_are_rejected(value):
    assert subdomain_error(value) in (subdomains.RESERVED_MESSAGE, subdomains.FORMAT_MESSAGE)
    assert subdomain_error(value) == (
        subdomains.RESERVED_MESSAGE if len(value) >= 3 else subdomains.FORMAT_MESSAGE
    )


def test_reserved_list_contains_the_required_names():
    required = {
        "www", "api", "app", "admin", "mail", "smtp", "static", "media", "assets", "cdn",
        "status", "help", "support", "docs", "blog", "login", "auth", "demo", "test",
        "staging", "dev",
    }  # fmt: skip
    review = {
        "soporte", "ayuda", "aide", "facturacion", "cuenta", "compte", "sso", "id", "oauth",
        "account", "billing", "pay", "portal", "secure", "webmail", "autodiscover",
        "autoconfig", "ns1", "ns2", "mx", "ftp", "ohadaerp",
    }  # fmt: skip
    assert required | review <= set(RESERVED_SUBDOMAINS)
    # Los de menos de 3 caracteres ya los impide el formato; el resto tiene formato válido.
    short = {name for name in RESERVED_SUBDOMAINS if len(name) < 3}
    assert short == {"ci", "id", "mx", "ns"}
    for name in set(RESERVED_SUBDOMAINS) - short:
        assert subdomain_error(name) == subdomains.RESERVED_MESSAGE, name


def test_non_ascii_host_is_rejected_before_lowercasing():
    assert subdomain_from_host("EMPRESA-\u212a.erp.test", "erp.test") is None
    assert subdomain_from_host("empresa-a.erp.test\u0307", "erp.test") is None


# ------------------------------------------------------------------ resolución del Host


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("empresa-a.erp.test", "empresa-a"),
        ("EMPRESA-A.ERP.TEST", "empresa-a"),
        ("empresa-a.erp.test:8000", "empresa-a"),
        ("Empresa-A.erp.test:443", "empresa-a"),
        ("erp.test", None),
        ("erp.test:80", None),
        ("a.b.erp.test", None),
        ("empresa-a.erp.test.", None),
        ("empresa-a.erp.test.:80", None),
        (".erp.test", None),
        ("xerp.test", None),
        ("empresa-a.erp.testx", None),
        ("empresa-a.otro.test", None),
        ("www.erp.test", None),
        ("xn--abc.erp.test", None),
        ("ab.erp.test", None),
        ("-ab.erp.test", None),
        ("testserver", None),
        ("127.0.0.1", None),
        ("[::1]:8000", None),
        ("", None),
    ],
)
def test_subdomain_from_host(host, expected):
    assert subdomain_from_host(host, "erp.test") == expected


def test_without_base_domain_nothing_resolves():
    assert subdomain_from_host("empresa-a.erp.test", "") is None


@pytest.mark.django_db
def test_company_for_request_resolves_and_caches(company_a, django_assert_num_queries):
    request = RequestFactory().get("/", HTTP_HOST="Empresa-A.erp.test:8000")
    with django_assert_num_queries(1):
        assert company_for_request(request) == company_a
        assert company_for_request(request) == company_a
    root = RequestFactory().get("/", HTTP_HOST="erp.test")
    with django_assert_num_queries(0):
        assert company_for_request(root) is None


# ---------------------------------------------------------------------- base de datos


def _insert(name, subdomain):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO core_company (name, subdomain, tax_id, base_currency, is_active, "
            "created_at) VALUES (%s, %s, '', 'XAF', true, now()) RETURNING id",
            [name, subdomain],
        )
        return cursor.fetchone()[0]


@pytest.mark.django_db
@pytest.mark.parametrize("value", [v for v in INVALID if isinstance(v, str) and len(v) <= 40])
def test_database_rejects_invalid_format(value):
    with pytest.raises(IntegrityError) as excinfo:
        _insert("Formato", value)
    assert excinfo.value.__cause__.diag.constraint_name == "company_subdomain_format"


@pytest.mark.django_db
def test_database_rejects_too_long_subdomain():
    with pytest.raises(DataError):
        _insert("Larga", "x" * 41)


@pytest.mark.django_db
@pytest.mark.parametrize("value", [v for v in RESERVED_SUBDOMAINS if len(v) >= 3])
def test_database_rejects_reserved_names(value):
    with pytest.raises(IntegrityError) as excinfo:
        _insert("Reservado", value)
    assert excinfo.value.__cause__.diag.constraint_name == "company_subdomain_not_reserved"


@pytest.mark.django_db
def test_database_requires_a_unique_subdomain(company_a):
    with pytest.raises(IntegrityError):
        _insert("Duplicada", "empresa-a")
    with pytest.raises(IntegrityError):
        _insert("Sin subdominio", None)
    assert _insert("Válida", "valida-1")


@pytest.mark.django_db
def test_subdomain_is_immutable_for_the_app_role_by_sql(company_a):
    """SQL directo con el rol de la aplicación y la empresa activa (la RLS lo permitiría):
    el trigger lo rechaza (23514)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_user")
        assert cursor.fetchone()[0] == settings.DB_APP_ROLE
    with (
        pytest.raises(IntegrityError) as excinfo,
        company_context(company_a),
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "UPDATE core_company SET subdomain = 'otro-nombre' WHERE id = %s", [company_a.pk]
        )
    assert excinfo.value.__cause__.sqlstate == "23514"
    company_a.refresh_from_db()
    assert company_a.subdomain == "empresa-a"


@pytest.mark.django_db
def test_other_company_fields_can_still_be_saved(company_a):
    """Guardar la empresa con el mismo subdominio (save() escribe todas las columnas)
    sigue funcionando; el trigger solo mira cambios."""
    with company_context(company_a):
        company_a.name = "Empresa A renombrada"
        company_a.save()
    company_a.refresh_from_db()
    assert (company_a.name, company_a.subdomain) == ("Empresa A renombrada", "empresa-a")


@pytest.mark.django_db
def test_model_validation_uses_the_service_rule():
    company = Company(name="X", subdomain="WWW")
    with pytest.raises(ValidationError) as excinfo:
        company.full_clean()
    assert "subdomain" in excinfo.value.message_dict


# ------------------------------------------------------------------- create_company


@pytest.mark.django_db
def test_create_company_requires_subdomain(make_user):
    make_user("jefa@example.com")
    with pytest.raises(CommandError):
        call_command("create_company", "Sin dirección", "--admin-email", "jefa@example.com")
    assert not Company.all_objects.filter(name="Sin dirección").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("value", ["www", "admin", "Malabo", "ma", "a--b", "-malabo"])
def test_create_company_rejects_invalid_or_reserved_subdomain(make_user, value):
    make_user("jefa@example.com")
    with pytest.raises(CommandError):
        call_command(
            "create_company", "Mala", "--admin-email", "jefa@example.com", "--subdomain", value
        )
    assert not Company.all_objects.filter(name="Mala").exists()


@pytest.mark.django_db
def test_create_company_rejects_a_subdomain_in_use(make_user, company_a):
    make_user("jefa@example.com")
    with pytest.raises(CommandError, match="en uso"):
        call_command(
            "create_company", "Copia", "--admin-email", "jefa@example.com",
            "--subdomain", "empresa-a",
        )  # fmt: skip
    assert not Company.all_objects.filter(name="Copia").exists()


@pytest.mark.django_db
def test_create_company_stores_and_audits_the_subdomain(make_user):
    make_user("jefa@example.com")
    call_command(
        "create_company", "Malabo SA", "--admin-email", "jefa@example.com",
        "--subdomain", "malabo-sa", stdout=io.StringIO(),
    )  # fmt: skip
    company = Company.all_objects.get(name="Malabo SA")
    assert company.subdomain == "malabo-sa"
    with company_context(company):
        log = AuditLog.objects.get(object_type="core.Company")
    assert log.changes["subdomain"] == "malabo-sa"


# ---------------------------------------------------------- change_company_subdomain

# El comando usa la conexión del rol dueño, que no ve la transacción de la prueba: los
# datos se confirman (nombres únicos, sin borrar: la base de pruebas se destruye al final),
# como en las pruebas de concurrencia.

OWNER_ALIAS = "subdomain_owner"


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture
def owner_alias(django_db_setup, django_db_blocker):
    from tests.conftest import _REAL_DB_NAME

    settings_dict = {
        **copy.deepcopy(connections["default"].settings_dict),
        **settings.TEST_OWNER_DB_CREDENTIALS,
    }
    assert settings_dict["NAME"].startswith("test_") and settings_dict["NAME"] != _REAL_DB_NAME
    conn = DatabaseWrapper(settings_dict, alias=OWNER_ALIAS)
    with django_db_blocker.unblock():
        connections[OWNER_ALIAS] = conn
        try:
            yield OWNER_ALIAS
        finally:
            conn.close()
            del connections[OWNER_ALIAS]


@pytest.fixture
def committed_company(django_db_blocker, owner_alias):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        assert connection.get_autocommit(), "Los datos deben confirmarse."
        company = Company.all_objects.create(name=f"Dirección {tag}", subdomain=f"dir-{tag}")
        user = User.objects.create_user(f"dir-{tag}@example.com", "x")
        Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        yield company


def _audit_rows(company):
    with transaction.atomic(), company_context(company):
        return list(
            AuditLog.objects.filter(object_type="core.Company", action="update").values_list(
                "changes", "user_id"
            )
        )


OPERATOR = "soporte@proveedor.example"


def _owner_role():
    return settings.TEST_OWNER_DB_CREDENTIALS["USER"]


def _change(company_id, value, database, *extra):
    call_command(
        "change_company_subdomain", "--company", str(company_id), "--subdomain", value,
        "--operator", OPERATOR, "--database", database, *extra, stdout=io.StringIO(),
    )  # fmt: skip


def test_change_subdomain_command_updates_and_audits_once(
    committed_company, owner_alias, django_db_blocker
):
    """Un único registro por cambio, escrito por el trigger de la base: operador y
    source=command; nada del usuario del sistema operativo."""
    new = f"nuevo-{uuid.uuid4().hex[:8]}"
    old = committed_company.subdomain
    with django_db_blocker.unblock():
        _change(committed_company.pk, new, owner_alias)
        committed_company.refresh_from_db()
        assert committed_company.subdomain == new
        rows = _audit_rows(committed_company)
    expected = {
        "subdomain": {"old": old, "new": new},
        "source": "command",
        "operator": OPERATOR,
        "db_role": _owner_role(),
    }
    assert rows == [(expected, None)]
    assert "os_user" not in str(rows)


def test_change_subdomain_command_normalizes_the_operator(
    committed_company, owner_alias, django_db_blocker
):
    with django_db_blocker.unblock():
        call_command(
            "change_company_subdomain", "--company", str(committed_company.pk),
            "--subdomain", f"op-{uuid.uuid4().hex[:8]}",
            "--operator", " Soporte@Proveedor.Example ",
            "--database", owner_alias, stdout=io.StringIO(),
        )  # fmt: skip
        ((changes, _),) = _audit_rows(committed_company)
    assert changes["operator"] == OPERATOR


@pytest.mark.parametrize("operator", ["", "soporte", "soporte@", "@proveedor.example", "a b@c.d"])
def test_change_subdomain_command_requires_a_valid_operator_email(
    committed_company, owner_alias, django_db_blocker, operator
):
    with django_db_blocker.unblock():
        with pytest.raises(CommandError, match="--operator"):
            call_command(
                "change_company_subdomain", "--company", str(committed_company.pk),
                "--subdomain", f"x-{uuid.uuid4().hex[:8]}", "--operator", operator,
                "--database", owner_alias,
            )  # fmt: skip
        committed_company.refresh_from_db()
        assert committed_company.subdomain.startswith("dir-")
        assert _audit_rows(committed_company) == []


def test_change_subdomain_command_without_operator_fails(committed_company):
    with pytest.raises(CommandError, match="--operator"):
        call_command(
            "change_company_subdomain", "--company", str(committed_company.pk),
            "--subdomain", "cualquiera",
        )  # fmt: skip


def test_direct_sql_change_by_the_owner_is_audited_once(
    committed_company, owner_alias, django_db_blocker
):
    """Un cambio por otra vía con el rol dueño (como psql) también queda auditado, con
    source=sql y sin operador."""
    new = f"psql-{uuid.uuid4().hex[:8]}"
    old = committed_company.subdomain
    with django_db_blocker.unblock():
        with transaction.atomic(using=owner_alias), connections[owner_alias].cursor() as cur:
            cur.execute(
                "SELECT set_config('app.company_id', %s, true)", [str(committed_company.pk)]
            )
            cur.execute(
                "UPDATE core_company SET subdomain = %s WHERE id = %s", [new, committed_company.pk]
            )
            # Mismo valor o cambio de otra columna: sin registro.
            cur.execute(
                "UPDATE core_company SET subdomain = %s, name = name WHERE id = %s",
                [new, committed_company.pk],
            )
        rows = _audit_rows(committed_company)
    assert rows == [
        (
            {
                "subdomain": {"old": old, "new": new},
                "source": "sql",
                "operator": None,
                "db_role": _owner_role(),
            },
            None,
        )
    ]


@pytest.mark.parametrize("value", ["www", "Malo", "a--b", "ab", "soporte"])
def test_change_subdomain_command_rejects_invalid_values(
    committed_company, owner_alias, django_db_blocker, value
):
    with django_db_blocker.unblock():
        with pytest.raises(CommandError):
            _change(committed_company.pk, value, owner_alias)
        committed_company.refresh_from_db()
        assert committed_company.subdomain.startswith("dir-")
        assert _audit_rows(committed_company) == []


def test_change_subdomain_command_rejects_a_subdomain_in_use(
    committed_company, owner_alias, django_db_blocker
):
    tag = uuid.uuid4().hex[:8]
    with django_db_blocker.unblock():
        other = Company.all_objects.create(name=f"Otra {tag}", subdomain=f"otra-{tag}")
        with pytest.raises(CommandError, match="en uso"):
            _change(committed_company.pk, other.subdomain, owner_alias)
        assert _audit_rows(committed_company) == []


def test_concurrent_change_subdomain_to_the_same_value(owner_alias, django_db_blocker, monkeypatch):
    """Dos cambios simultáneos al mismo subdominio (dos empresas): uno gana y el otro
    recibe CommandError "ya está en uso" (no un IntegrityError sin tratar)."""
    import threading

    from .accounting.test_concurrency import _in_thread, _join

    tag = uuid.uuid4().hex[:8]
    target = f"carrera-{tag}"
    with django_db_blocker.unblock():
        companies = [
            Company.all_objects.create(name=f"Carrera {tag} {i}", subdomain=f"c{i}-{tag}")
            for i in range(2)
        ]
        barrier = threading.Barrier(2, timeout=10)
        queryset_cls = type(Company.all_objects.using(owner_alias).all())
        real_exists = queryset_cls.exists

        def exists(self):
            result = real_exists(self)
            barrier.wait()  # las dos ya pasaron la comprobación de "en uso"
            return result

        monkeypatch.setattr(queryset_cls, "exists", exists)

        owner_settings = copy.deepcopy(connections[owner_alias].settings_dict)

        def run(company):
            # Conexión del dueño propia de cada hilo (las conexiones de Django son locales
            # a cada hilo).
            alias = f"{owner_alias}_{company.pk}"
            connections[alias] = DatabaseWrapper(copy.deepcopy(owner_settings), alias=alias)
            try:
                _change(company.pk, target, alias)
            finally:
                connections[alias].close()
                del connections[alias]

        t1, o1 = _in_thread(lambda: run(companies[0]))
        t2, o2 = _in_thread(lambda: run(companies[1]))
        _join(t1, t2)
        monkeypatch.undo()
        assert Company.all_objects.filter(subdomain=target).count() == 1
    errors = [o.get("error") for o in (o1, o2)]
    assert sum(e is None for e in errors) == 1, errors
    failed = next(e for e in errors if e is not None)
    assert isinstance(failed, CommandError), repr(failed)
    assert "en uso" in str(failed)


def test_change_subdomain_command_with_the_app_role_is_refused(
    committed_company, django_db_blocker
):
    """Con la conexión de la aplicación (erp_app) el trigger lo impide: nada cambia y no
    queda auditoría (misma transacción)."""
    with django_db_blocker.unblock():
        with pytest.raises(IntegrityError):
            _change(committed_company.pk, f"app-{uuid.uuid4().hex[:8]}", "default")
        committed_company.refresh_from_db()
        assert committed_company.subdomain.startswith("dir-")
        assert _audit_rows(committed_company) == []


def test_change_subdomain_command_without_owner_connection_fails(committed_company):
    with pytest.raises(CommandError, match="DATABASE_OWNER_URL"):
        _change(committed_company.pk, "cualquiera", "no-existe")


def test_change_subdomain_command_unknown_company(owner_alias, django_db_blocker):
    with django_db_blocker.unblock(), pytest.raises(CommandError, match="No existe"):
        _change(999999999, "cualquiera", owner_alias)


# ----------------------------------------------------------------------------- admin


@pytest.mark.django_db
def test_admin_subdomain_is_read_only_for_existing_companies(company_a):
    from django.contrib import admin

    model_admin = admin.site._registry[Company]
    request = RequestFactory().get("/")
    assert "subdomain" in model_admin.get_readonly_fields(request, company_a)
    assert "subdomain" not in model_admin.get_readonly_fields(request, None)
