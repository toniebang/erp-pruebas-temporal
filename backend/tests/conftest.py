import sys
import uuid

import pytest
from django.conf import settings
from django.db import connection, transaction
from django.db.models.signals import post_save, pre_save
from rest_framework.test import APIClient

from apps.core.models import AuditAction, AuditLog, Company, Membership, Role, User
from apps.core.subdomains import subdomain_from_host
from apps.core.tenancy import company_context

PASSWORD = "Contraseña-segura-123"

# Nombre de la base REAL, leído al importar este conftest (antes de crear la base de
# pruebas: al crearla, Django sustituye NAME en el mismo diccionario de settings).
_REAL_DB_NAME = settings.DATABASES["default"]["NAME"]

_pytest_config = None


def pytest_configure(config):
    global _pytest_config
    _pytest_config = config


def _xdist_input(key):
    # workerinput solo existe en los procesos de xdist; no se hereda, a diferencia de las
    # variables PYTEST_XDIST_* (un pytest lanzado desde una prueba las vería).
    workerinput = getattr(_pytest_config, "workerinput", None)
    return workerinput[key] if workerinput else None


def xdist_worker_id() -> str | None:
    """Identificador del proceso de pytest-xdist (``gw0``, ``gw1``…) o None si la sesión
    no es paralela (``-n 0`` o sin xdist)."""
    return _xdist_input("workerid")


def expected_test_db_name(settings_dict) -> str:
    """Nombre exacto de la base de pruebas que pytest-django crea: TEST.NAME si está
    configurado (pytest-django le añade ahí el sufijo de xdist, p. ej. ``_gw0``) o, si
    no, el prefijo de Django ``test_`` + el nombre real."""
    from django.db.backends.base.creation import TEST_DATABASE_PREFIX

    return settings_dict.get("TEST", {}).get("NAME") or TEST_DATABASE_PREFIX + _REAL_DB_NAME


def _report_from_worker(message: str) -> None:
    """xdist no reenvía el motivo de ``pytest.exit`` de un proceso (el controlador solo
    informa de un error interno): se escribe en la salida de errores del proceso, sin la
    captura de pytest, que sí llega a la consola."""
    capture = _pytest_config.pluginmanager.getplugin("capturemanager")
    with capture.global_and_fixture_disabled():
        print(f"[{xdist_worker_id()}] {message}", file=sys.stderr, flush=True)


def check_test_database(settings_dict, worker=None) -> None:
    """Detiene la sesión si la conexión no apunta exactamente a la base de pruebas.

    En paralelo (pytest-xdist) cada proceso tiene su base, ``test_<real>_<worker>``: se
    exige además ese sufijo, para que dos procesos nunca compartan (ni borren) la misma
    base. ``worker`` por defecto es el del proceso actual."""
    worker = xdist_worker_id() if worker is None else worker
    name = settings_dict["NAME"]
    if name == _REAL_DB_NAME or not name.startswith("test_"):
        pytest.exit(
            f"La base de pruebas no se ha creado (conexión a {name!r}). "
            "Incluye en la ejecución alguna prueba marcada con django_db.",
            returncode=1,
        )
    expected = expected_test_db_name(settings_dict)
    if name != expected:
        pytest.exit(
            f"La conexión apunta a {name!r} y la base de pruebas esperada es {expected!r}.",
            returncode=1,
        )
    if worker and not name.endswith(f"_{worker}"):
        pytest.exit(
            f"La base de pruebas {name!r} no es la del proceso {worker!r} de pytest-xdist.",
            returncode=1,
        )


@pytest.hookimpl(tryfirst=True)  # antes de que -m deseleccione
def pytest_collection_modifyitems(config, items):
    """Marca ``slow`` automática (ver pyproject.toml) para las pruebas de propiedades
    (hypothesis) y las de migraciones con base desechable (fixture ``scratch``: crean y
    migran una base entera). Las demás pruebas lentas llevan ``@pytest.mark.slow``.
    ``pytest`` las ejecuta todas; ``pytest -m "not slow"`` las salta. En paralelo, además,
    pone primero las ``exclusive``."""
    slow = pytest.mark.slow
    for item in items:
        function = getattr(item, "function", None)
        if getattr(function, "is_hypothesis_test", False) or "scratch" in getattr(
            item, "fixturenames", ()
        ):
            item.add_marker(slow)
    if xdist_worker_id():
        # En paralelo, las exclusive al principio de la colección (ver "pruebas exclusivas"
        # más abajo) y, entre ellas, primero las slow. Orden estable e igual en todos los
        # procesos (xdist lo exige). En serie no se cambia el orden.
        def rank(item):
            if item.get_closest_marker("exclusive") is None:
                return 2
            return 0 if item.get_closest_marker("slow") is not None else 1

        items.sort(key=rank)


# ----------------------------------------------------- pruebas exclusivas (en paralelo)

# Con pytest-xdist los procesos compiten por la CPU con Postgres: las pruebas que dependen
# del tiempo (marca ``exclusive``: medir tiempos, varias transacciones esperando a la vez
# dentro de DB_LOCK_TIMEOUT) fallarían por la carga de las demás, no por el código.
#
# Cada proceso espera antes de preparar las fixtures y conserva el cerrojo hasta
# después de su limpieza. Si lo suelta entre setup, call y teardown, una prueba
# exclusiva puede dejar a los demás con transacciones abiertas e inactivas durante
# más de 60 s y PostgreSQL cierra esas conexiones. No se cambian los timeouts.
# Los casos normales comparten el cerrojo. Los exclusivos lo toman en solitario.
# Se agrupan al inicio (pytest_collection_modifyitems) para reducir las esperas.
# Los cerrojos consultivos son por base de datos y cada proceso tiene la suya: se toma en
# la base de mantenimiento ``postgres`` (la que usa Django para crear y borrar las bases
# de pruebas), con una conexión propia del rol dueño que no toca ninguna tabla. La clave
# incluye el identificador de la ejecución de xdist: dos sesiones distintas (p. ej. el
# pytest hijo de tests/test_database_setup.py) no se esperan entre sí, lo que podría
# interbloquearlas. En serie (-n 0) no hace falta y no se abre.
_GATE_SERVER = {
    key: settings.DATABASES["default"].get(key) for key in ("HOST", "PORT")
}  # el dueño: DATABASES["default"] es la URL del dueño en config/settings/test.py
_gate_connection = None


def gate_key() -> str:
    """Texto de la clave del cerrojo (``hashtext``) de esta ejecución de xdist."""
    return f"pytest-exclusive:{_REAL_DB_NAME}:{_xdist_input('testrunuid')}"


def _gate():
    global _gate_connection
    if _gate_connection is None:
        import psycopg

        _gate_connection = psycopg.connect(
            dbname="postgres",
            host=_GATE_SERVER["HOST"] or None,
            port=_GATE_SERVER["PORT"] or None,
            user=settings.TEST_OWNER_DB_CREDENTIALS["USER"],
            password=settings.TEST_OWNER_DB_CREDENTIALS["PASSWORD"],
            autocommit=True,
            application_name=f"pytest-gate-{xdist_worker_id()}",
        )
    return _gate_connection


def _gate_sql(function):
    _gate().execute(f"SELECT {function}(hashtext(%s))", [gate_key()])


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item, nextitem):
    if not xdist_worker_id():
        return (yield)
    exclusive = item.get_closest_marker("exclusive") is not None
    _gate_sql("pg_advisory_lock" if exclusive else "pg_advisory_lock_shared")
    try:
        return (yield)
    finally:
        _gate_sql("pg_advisory_unlock" if exclusive else "pg_advisory_unlock_shared")


def pytest_unconfigure(config):
    if _gate_connection is not None:
        _gate_connection.close()


@pytest.fixture(scope="session")
def django_db_setup(django_db_setup, django_db_blocker):
    """La base de pruebas se crea y migra con el rol dueño; las pruebas se ejecutan con
    el rol de la aplicación, con los mismos permisos que en producción."""
    from django.db import connections

    conn = connections["default"]
    # pytest-django solo crea la base de pruebas si alguna prueba de la sesión lleva la
    # marca django_db. Sin ella (p. ej. ejecutando solo un módulo de concurrencia) las
    # pruebas usarían la base real: fallar en vez de escribir en ella. Se exige el
    # nombre exacto, no solo el prefijo: una base "test_otra" tampoco vale.
    try:
        check_test_database(conn.settings_dict)
    except pytest.exit.Exception as stop:
        if xdist_worker_id():
            _report_from_worker(str(stop.msg))
        raise
    with django_db_blocker.unblock():
        conn.close()
    conn.settings_dict.update(settings.TEST_APP_DB_CREDENTIALS)
    yield
    with django_db_blocker.unblock():
        conn.close()
    conn.settings_dict.update(settings.TEST_OWNER_DB_CREDENTIALS)  # para borrar la base


@pytest.fixture(autouse=True)
def _db_access_requires_test_database(request):
    """Toda prueba que desbloquee la base sin la marca django_db (p. ej. las de
    concurrencia, que piden django_db_blocker) fuerza antes la creación de la base de
    pruebas y la comprobación de su nombre. Sin esto, ejecutada sola, escribiría en la
    base real de DATABASE_URL."""
    if "django_db_blocker" in request.fixturenames:
        request.getfixturevalue("django_db_setup")


@pytest.fixture
def make_user(db):
    def _make(email, password=PASSWORD, **extra):
        return User.objects.create_user(email, password, **extra)

    return _make


@pytest.fixture
def company_a(db):
    return Company.all_objects.create(name="Empresa A", subdomain="empresa-a")


@pytest.fixture
def company_b(db):
    return Company.all_objects.create(name="Empresa B", subdomain="empresa-b")


# ------------------------------------------------------- subdominio por cliente (D-111)

# La empresa activa sale del Host: <subdominio>.<TENANT_BASE_DOMAIN> (en pruebas,
# erp.test; config/settings/test.py). Sin Host, el cliente de pruebas usa "testserver",
# que no resuelve ninguna empresa (como el dominio raíz).
ROOT_HOST = "testserver"
# Hosts de las fixtures company_a y company_b (subdominios fijos).
HOST_A = f"empresa-a.{settings.TENANT_BASE_DOMAIN}"
HOST_B = f"empresa-b.{settings.TENANT_BASE_DOMAIN}"
ORIGIN_A = f"http://{HOST_A}"


# Alta de una empresa por SQL directo (pruebas de migraciones y de RLS), con el subdominio
# derivado "empresa-<id>", el mismo que da la migración core 0010 a las existentes (así
# deshacerla sigue siendo seguro). Parámetro: el nombre. Devuelve el id.
INSERT_COMPANY_SQL = (
    "WITH n AS (SELECT nextval(pg_get_serial_sequence('core_company', 'id')) AS id) "
    "INSERT INTO core_company (id, name, subdomain, tax_id, base_currency, is_active, "
    "created_at) SELECT n.id, %s, 'empresa-' || n.id, '', 'XAF', true, now() FROM n "
    "RETURNING id"
)


def company_host(company) -> str:
    """Host de la empresa: ``<subdominio>.<TENANT_BASE_DOMAIN>``."""
    return f"{company.subdomain}.{settings.TENANT_BASE_DOMAIN}"


def company_origin(company, scheme="http") -> str:
    """Origen propio de la empresa (el del cliente de pruebas, http)."""
    return f"{scheme}://{company_host(company)}"


def _test_subdomain(sender, instance, raw=False, **kwargs):
    # Toda empresa creada en las pruebas sin subdominio recibe uno único (el subdominio
    # es obligatorio). Las fixtures company_a/company_b llevan el suyo, fijo.
    if not raw and not instance.subdomain:
        instance.subdomain = f"t-{uuid.uuid4().hex[:16]}"


# Subdominio -> empresa de las empresas creadas con el ORM en esta sesión: el cliente de
# pruebas resuelve el Host sin consultar la base (no altera los recuentos de consultas
# de las pruebas). La última empresa creada con un subdominio es la vigente: cada prueba
# crea las suyas (company_a, company_b...) y las anteriores se deshicieron.
_test_companies: dict[str, Company] = {}


def _remember_test_company(sender, instance, raw=False, **kwargs):
    if not raw and instance.subdomain:
        _test_companies[instance.subdomain] = instance


@pytest.fixture(scope="session", autouse=True)
def _test_subdomain_signal():
    pre_save.connect(_test_subdomain, sender=Company, dispatch_uid="test_subdomain")
    post_save.connect(_remember_test_company, sender=Company, dispatch_uid="test_companies")
    yield
    pre_save.disconnect(sender=Company, dispatch_uid="test_subdomain")
    post_save.disconnect(sender=Company, dispatch_uid="test_companies")


# Marca del cliente de client_for: se sustituye en cada petición por un access del usuario
# con el claim de empresa (cid) de la empresa del Host de ESA petición.
AUTO_BEARER = "Bearer <access de la empresa del Host>"


def access_token_for(user, company, password_hash=None) -> str:
    """Access de ``user`` ligado a ``company`` (claim cid), como el que emite el login.
    ``password_hash``: el hash de la contraseña con el que se emite (por defecto, el
    actual); cambiar la contraseña después lo invalida, como a un token real."""
    from rest_framework_simplejwt.settings import api_settings
    from rest_framework_simplejwt.tokens import AccessToken
    from rest_framework_simplejwt.utils import get_md5_hash_password

    from apps.core.authentication import COMPANY_CLAIM

    token = AccessToken.for_user(user)
    if password_hash is not None:
        token[api_settings.REVOKE_TOKEN_CLAIM] = get_md5_hash_password(password_hash)
    if company is not None:
        token[COMPANY_CLAIM] = company.pk
    return str(token)


class TenantAPIClient(APIClient):
    """Cliente de pruebas de ``client_for``: con ``HTTP_AUTHORIZATION=AUTO_BEARER`` (en
    ``credentials`` o en la petición) envía un access del usuario ligado a la empresa
    del Host de cada petición, como si hubiera iniciado sesión en esa dirección. Las
    pruebas solo cambian el Host (``HTTP_HOST=company_host(empresa)``), igual que antes
    cambiaban la cabecera X-Company. Un Host sin empresa recibe un access sin claim de
    empresa (401). El hash de la contraseña es el de la creación del cliente: un cambio
    de contraseña posterior invalida sus tokens, como antes."""

    def __init__(self, user=None, **defaults):
        super().__init__(**defaults)
        self._user = user
        self._password_hash = getattr(user, "password", None)

    def request(self, **kwargs):
        kwargs.update(self._credentials)
        if self._user is not None and kwargs.get("HTTP_AUTHORIZATION") == AUTO_BEARER:
            host = kwargs.get("HTTP_HOST") or self.defaults.get("HTTP_HOST") or ROOT_HOST
            company = None
            subdomain = subdomain_from_host(host)
            if subdomain is not None:
                company = _test_companies.get(subdomain)
                if company is None:
                    company = Company.all_objects.filter(subdomain=subdomain).first()
            token = access_token_for(self._user, company, self._password_hash)
            kwargs["HTTP_AUTHORIZATION"] = f"Bearer {token}"
        # APIClient.request solo añade las credenciales (ya añadidas aquí).
        return super(APIClient, self).request(**kwargs)


@pytest.fixture
def admin_a(make_user, company_a):
    user = make_user("admin.a@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.ADMIN)
    return user


@pytest.fixture
def second_admin_a(make_user, company_a):
    """Otro administrador de la empresa A: quien prepara una nómina no la aprueba (D-252)."""
    user = make_user("admin2.a@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.ADMIN)
    return user


@pytest.fixture
def admin_b(make_user, company_b):
    user = make_user("admin.b@example.com")
    Membership.objects.create(user=user, company=company_b, role=Role.ADMIN)
    return user


@pytest.fixture
def audit_rows(company_a, company_b):
    """Un registro de auditoría en cada empresa."""
    with company_context(company_a):
        row_a = AuditLog.objects.create(
            action=AuditAction.CREATE, object_type="test.A", object_id="1"
        )
    with company_context(company_b):
        row_b = AuditLog.objects.create(
            action=AuditAction.CREATE, object_type="test.B", object_id="2"
        )
    return row_a, row_b


def enable_two_factor(user, company) -> str:
    """Activa la verificación en dos pasos sin pasar por la API. Devuelve el secreto."""
    from apps.core import two_factor
    from apps.core.models import Membership, TwoFactor

    secret = two_factor.new_secret()
    TwoFactor.objects.create(
        membership=Membership.objects.get(user=user, company=company),
        secret=two_factor.encrypt(secret),
        confirmed_at=two_factor.timezone.now(),
    )
    return secret


@pytest.fixture
def any_code(monkeypatch):
    """Todo código vale, incluso sin la verificación en dos pasos activada: para pruebas de
    nóminas que no tratan de ella (las suyas, en ``test_payroll_two_factor.py``)."""
    from apps.core import two_factor

    monkeypatch.setattr(two_factor, "require_code", lambda member, code, *, user: (None, None))


@pytest.fixture
def client_for():
    """Cliente autenticado como ``user``. Con ``company`` (empresa o Host), además, su
    Host por defecto es el de esa empresa; sin ella, cada petición debe llevar
    ``HTTP_HOST`` (si no, va al dominio raíz y los endpoints con sesión dan 401)."""

    def _client(user, company=None):
        host = company if isinstance(company, str) or company is None else company_host(company)
        defaults = {"HTTP_HOST": host} if host is not None else {}
        client = TenantAPIClient(user, **defaults)
        client.credentials(HTTP_AUTHORIZATION=AUTO_BEARER)
        return client

    return _client


# --------------------------------------------------------------------------- ejercicios

# Desde la función 4a solo se contabiliza dentro de un periodo abierto. Para que las
# pruebas anteriores sigan teniendo sentido sin tocarlas una a una, toda empresa creada
# en las pruebas recibe ejercicios del 1 de enero de TEST_FIRST_FISCAL_YEAR al 31 de
# diciembre del año actual (Africa/Malabo), con todos sus periodos abiertos. Se insertan
# por SQL directo (sin auditoría ni servicio: es preparación de datos; las reglas las
# siguen exigiendo los triggers). Las pruebas que necesitan empresas sin ejercicios (las
# de la función 4a) llevan la marca ``no_fiscal_years``; las que contabilizan antes de
# TEST_FIRST_FISCAL_YEAR, ``test_fiscal_years(first_year=...)``.
# 2019 es la fecha más antigua que usan las pruebas anteriores a la 4a. Cada año de más
# cuesta 13 inserciones con triggers por empresa creada (con 1999 la suite tardaba 2 min
# más).
TEST_FIRST_FISCAL_YEAR = 2019
TEST_FISCAL_YEAR_USER = "ejercicios-de-prueba@example.com"

_fiscal_years_enabled = True
_first_fiscal_year = TEST_FIRST_FISCAL_YEAR


def give_test_fiscal_years(company, *, first_year=None) -> None:
    """Ejercicios contiguos de ``first_year`` al año actual, con periodos mensuales
    abiertos, para ``company`` (que no debe tener ejercicios)."""
    first_year = _first_fiscal_year if first_year is None else first_year
    user, _ = User.objects.get_or_create(email=TEST_FISCAL_YEAR_USER)
    with transaction.atomic(), company_context(company), connection.cursor() as cursor:
        # La base exige que quien crea un ejercicio sea administrador activo de la
        # empresa (accounting_is_company_admin): el usuario de preparación lo es solo
        # durante la inserción; después se borra su membresía, para que no dé acceso a
        # nada ni aparezca en las pruebas. Es preparación de datos de prueba: la
        # garantía de la base no tiene ninguna excepción.
        membership, _ = Membership.objects.update_or_create(
            user=user, company=company, defaults={"role": Role.ADMIN, "is_active": True}
        )
        cursor.execute(
            "INSERT INTO accounting_fiscalyear "
            "(company_id, start_date, end_date, created_at, created_by_id) "
            "SELECT %s, make_date(y, 1, 1), make_date(y, 12, 31), now(), %s "
            "FROM generate_series(%s, extract(year FROM now() AT TIME ZONE %s)::int) AS y "
            "ORDER BY y",
            [company.pk, user.pk, first_year, settings.TIME_ZONE],
        )
        cursor.execute(
            "INSERT INTO accounting_accountingperiod "
            "(company_id, fiscal_year_id, start_date, end_date, status) "
            "SELECT %s, fy.id, m::date, (m + interval '1 month')::date - 1, 'open' "
            "FROM accounting_fiscalyear fy, "
            "     generate_series(fy.start_date::timestamp, fy.end_date::timestamp, "
            "                     interval '1 month') AS m "
            "WHERE fy.company_id = %s ORDER BY m",
            [company.pk, company.pk],
        )
        Membership.objects.filter(pk=membership.pk).delete()


def _fiscal_years_for_new_company(sender, instance, created, raw=False, **kwargs):
    # Una empresa desactivada no puede tener ejercicios nuevos (ni contabilizar).
    if created and not raw and _fiscal_years_enabled and instance.is_active:
        give_test_fiscal_years(instance)


@pytest.fixture(scope="session", autouse=True)
def _test_fiscal_years_signal():
    """Sesión: también lo ven los fixtures de módulo (p. ej. las pruebas de concurrencia),
    que se crean antes que los fixtures de función."""
    post_save.connect(_fiscal_years_for_new_company, sender=Company, dispatch_uid="test_fy")
    yield
    post_save.disconnect(sender=Company, dispatch_uid="test_fy")


@pytest.fixture(autouse=True)
def _fiscal_years_markers(request):
    global _fiscal_years_enabled, _first_fiscal_year
    disabled = request.node.get_closest_marker("no_fiscal_years") is not None
    custom = request.node.get_closest_marker("test_fiscal_years")
    if not disabled and custom is None:
        yield
        return
    _fiscal_years_enabled = not disabled
    if custom is not None:
        _first_fiscal_year = custom.kwargs["first_year"]
    try:
        yield
    finally:
        _fiscal_years_enabled = True
        _first_fiscal_year = TEST_FIRST_FISCAL_YEAR


@pytest.fixture
def untaxed(monkeypatch):
    """Nóminas con el impuesto a cero, para probar pagos o préstamos con importes redondos."""
    scale = {"law": "prueba", "brackets": [["0", "0"]]}
    monkeypatch.setattr("apps.payroll.monthly.applicable_scale", lambda month: scale)
