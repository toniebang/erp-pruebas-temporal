"""Jerarquía y activación de cuentas (decisiones del usuario, función 2b-2b).

- Una cuenta con subcuentas solo se desactiva si todas sus hijas directas ya están
  desactivadas (por recursión, el subárbol entero queda inactivo y con saldo 0, D-016).
- No se crean subcuentas bajo un padre desactivado.
- Una cuenta solo se reactiva si su padre (si lo tiene) está activo.
- Una cuenta con subcuentas no puede pasar a admitir movimientos (``allows_posting``).
- Crear una cuenta solo de agrupación queda reservado al administrador.

Cada regla se prueba en el servicio, en la base (trigger ``accounting_account_guard``,
migración 0014) y, donde hay API, en la API. Las pruebas de concurrencia confirman datos
en la base de pruebas (empresas nuevas con nombre aleatorio; no se borran, como en
``test_concurrency.py``).
"""

import threading
import uuid

import pytest
from django.db import connection, transaction

from apps.accounting import services
from apps.accounting.models import Account
from apps.accounting.services import AccountingError
from apps.core.exceptions import NotAuthorizedError
from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import CHECK_VIOLATION, db_accepts, db_rejects, raw_account, sql
from .test_concurrency import TIMEOUT, _in_thread, _join, _sessions_waiting_on_lock, _wait_until

BASE = "/api/accounting/accounts"


def _client(client_for, user, company):
    client = client_for(user)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company),
    )
    return client


@pytest.fixture
def tree(company_a, admin_a):
    """8 (agrupación) -> 81 (agrupación) -> 811 (movimiento); 82 hija de 8."""
    with company_context(company_a):
        eight = services.create_account(code="8", name="Ocho", user=admin_a, allows_posting=False)
        e81 = services.create_account(
            code="81", name="Ochenta y uno", user=admin_a, allows_posting=False
        )
        e811 = services.create_account(code="811", name="Ochocientos once", user=admin_a)
        e82 = services.create_account(code="82", name="Ochenta y dos", user=admin_a)
    return {"8": eight, "81": e81, "811": e811, "82": e82}


def _deactivate(account, user):
    return services.set_account_active(account, is_active=False, user=user)


def _activate(account, user):
    return services.set_account_active(account, is_active=True, user=user)


def _active(pk):
    return Account.objects.get(pk=pk).is_active


# --------------------------------------------------------------------- servicio


@pytest.mark.django_db
def test_parent_with_active_children_cannot_be_deactivated(company_a, admin_a, tree):
    with company_context(company_a):
        with pytest.raises(AccountingError, match=r"subcuentas activas \(81, 82\)"):
            _deactivate(tree["8"], admin_a)
        assert _active(tree["8"].pk)


@pytest.mark.django_db
def test_subtree_is_deactivated_bottom_up(company_a, admin_a, tree):
    with company_context(company_a):
        with pytest.raises(AccountingError, match="subcuentas activas"):
            _deactivate(tree["81"], admin_a)
        for code in ("811", "81", "82", "8"):
            _deactivate(tree[code], admin_a)
        assert not Account.objects.filter(code__startswith="8", is_active=True).exists()


@pytest.mark.django_db
def test_parent_with_only_inactive_children_can_be_deactivated(company_a, admin_a, tree):
    with company_context(company_a):
        _deactivate(tree["82"], admin_a)
        _deactivate(tree["811"], admin_a)
        _deactivate(tree["81"], admin_a)
        assert not _deactivate(tree["8"], admin_a).is_active


@pytest.mark.django_db
def test_no_subaccount_under_an_inactive_parent(company_a, admin_a, tree):
    with company_context(company_a):
        _deactivate(tree["82"], admin_a)
        with pytest.raises(AccountingError, match="82 está desactivada: no admite subcuentas"):
            services.create_account(code="821", name="Hija", user=admin_a)
        assert not Account.objects.filter(code="821").exists()
        _activate(tree["82"], admin_a)
        assert services.create_account(code="821", name="Hija", user=admin_a).parent_id == (
            tree["82"].pk
        )


@pytest.mark.django_db
def test_reactivation_requires_an_active_parent(company_a, admin_a, tree):
    with company_context(company_a):
        for code in ("811", "81", "82", "8"):
            _deactivate(tree[code], admin_a)
        with pytest.raises(AccountingError, match="La cuenta 81 está desactivada: reactívala"):
            _activate(tree["811"], admin_a)
        assert not _active(tree["811"].pk)
        # Top-down sí: la raíz no tiene padre.
        for code in ("8", "81", "811"):
            assert _activate(tree[code], admin_a).is_active
        assert not _active(tree["82"].pk)


@pytest.mark.django_db
def test_reactivation_follows_an_adoption(company_a, admin_a, tree):
    """La cuenta se relee tras bloquear: si un alta la ha adoptado, manda el padre nuevo
    aunque el objeto que recibe el servicio tenga el padre antiguo."""
    with company_context(company_a):
        e831 = services.create_account(code="831", name="Hija", user=admin_a)
        _deactivate(e831, admin_a)
        stale = Account.objects.get(pk=e831.pk)
        assert stale.parent_id == tree["8"].pk
        e83 = services.create_account(code="83", name="Adoptante", user=admin_a)
        assert Account.objects.get(pk=e831.pk).parent_id == e83.pk
        _deactivate(e83, admin_a)
        with pytest.raises(AccountingError, match="La cuenta 83 está desactivada"):
            _activate(stale, admin_a)
        _activate(e83, admin_a)
        assert _activate(stale, admin_a).is_active


@pytest.mark.django_db
def test_account_with_children_cannot_allow_posting(company_a, admin_a, tree):
    with company_context(company_a):
        with pytest.raises(AccountingError, match="81 tiene subcuentas"):
            services.set_account_allows_posting(tree["81"], allows_posting=True, user=admin_a)
        assert Account.objects.get(pk=tree["81"].pk).allows_posting is False
        # Sin subcuentas sí.
        e84 = services.create_account(code="84", name="X", user=admin_a, allows_posting=False)
        assert services.set_account_allows_posting(
            e84, allows_posting=True, user=admin_a
        ).allows_posting


@pytest.mark.django_db
def test_accountant_cannot_create_a_grouping_account(company_a, user_with_role):
    accountant = user_with_role(Role.ACCOUNTANT)
    with company_context(company_a):
        with pytest.raises(NotAuthorizedError, match="Solo un administrador"):
            services.create_account(
                code="7", name="Ingresos", user=accountant, allows_posting=False
            )
        assert not Account.objects.filter(code="7").exists()
        assert services.create_account(code="7", name="Ingresos", user=accountant).allows_posting


@pytest.mark.django_db
def test_template_hierarchy_rules(company_a, admin_a):
    """Con la plantilla cargada, una clase no se desactiva de una vez; una hoja sí, y una
    cuenta de la plantilla con subcuentas no pasa a admitir movimientos."""
    with company_context(company_a):
        services.load_chart_template(user=admin_a)
        one = Account.objects.get(code="1")
        with pytest.raises(AccountingError, match="subcuentas activas"):
            _deactivate(one, admin_a)
        with pytest.raises(AccountingError, match="tiene subcuentas"):
            services.set_account_allows_posting(one, allows_posting=True, user=admin_a)
        parents = Account.objects.exclude(parent=None).values("parent_id")
        leaf = Account.objects.exclude(pk__in=parents).order_by("code").first()
        assert not _deactivate(leaf, admin_a).is_active
        assert _activate(leaf, admin_a).is_active


# --------------------------------------------------------------------- base de datos


_COLUMNS = ("is_active", "allows_posting", "parent_id", "name")


def _set(column, value, pk):
    assert column in _COLUMNS
    statement = "UPDATE accounting_account SET " + column + " = %s WHERE id = %s"  # noqa: S608
    return lambda: sql(statement, [value, pk])


@pytest.mark.django_db
def test_database_rejects_deactivating_a_parent_with_active_children(company_a, admin_a, tree):
    with company_context(company_a):
        assert db_rejects(_set("is_active", False, tree["81"].pk)) == CHECK_VIOLATION
        db_accepts(_set("is_active", False, tree["811"].pk))
        db_accepts(_set("is_active", False, tree["81"].pk))


@pytest.mark.django_db
def test_database_rejects_subaccounts_under_an_inactive_parent(company_a, admin_a, tree):
    with company_context(company_a):
        sql("UPDATE accounting_account SET is_active = false WHERE id = %s", [tree["82"].pk])
        insert = lambda: raw_account(company_a.pk, "821", tree["82"].pk)  # noqa: E731
        assert db_rejects(insert) == CHECK_VIOLATION
        # Tampoco colgando una cuenta existente de él.
        orphan = raw_account(company_a.pk, "829")
        assert db_rejects(_set("parent_id", tree["82"].pk, orphan)) == CHECK_VIOLATION
        sql("UPDATE accounting_account SET is_active = true WHERE id = %s", [tree["82"].pk])
        db_accepts(insert)


@pytest.mark.django_db
def test_database_rejects_reactivation_under_an_inactive_parent(company_a, admin_a, tree):
    with company_context(company_a):
        sql("UPDATE accounting_account SET is_active = false WHERE id = %s", [tree["811"].pk])
        sql("UPDATE accounting_account SET is_active = false WHERE id = %s", [tree["81"].pk])
        assert db_rejects(_set("is_active", True, tree["811"].pk)) == CHECK_VIOLATION
        db_accepts(_set("is_active", True, tree["81"].pk))
        db_accepts(_set("is_active", True, tree["811"].pk))


@pytest.mark.django_db
def test_database_rejects_allowing_posting_on_an_account_with_children(company_a, admin_a, tree):
    with company_context(company_a):
        assert db_rejects(_set("allows_posting", True, tree["81"].pk)) == CHECK_VIOLATION
        db_accepts(_set("allows_posting", False, tree["811"].pk))
        db_accepts(_set("allows_posting", True, tree["811"].pk))


@pytest.mark.django_db
def test_database_other_updates_of_inactive_accounts_still_work(company_a, admin_a, tree):
    """Renombrar una cuenta desactivada bajo un padre desactivado no es reactivarla."""
    with company_context(company_a):
        for code in ("811", "81"):
            sql("UPDATE accounting_account SET is_active = false WHERE id = %s", [tree[code].pk])
        db_accepts(_set("name", "Otro nombre", tree["811"].pk))


# --------------------------------------------------------------------- API


@pytest.mark.django_db
def test_api_deactivate_parent_with_active_children_is_400(company_a, admin_a, tree, client_for):
    response = _client(client_for, admin_a, company_a).post(f"{BASE}/{tree['8'].pk}/deactivate/")
    assert response.status_code == 400
    assert "subcuentas activas" in response.json()["detail"]


@pytest.mark.django_db
def test_api_create_under_inactive_parent_is_400(company_a, admin_a, tree, client_for):
    client = _client(client_for, admin_a, company_a)
    assert client.post(f"{BASE}/{tree['82'].pk}/deactivate/").status_code == 200
    response = client.post(f"{BASE}/", {"code": "821", "name": "Hija"}, format="json")
    assert response.status_code == 400
    assert "desactivada" in response.json()["detail"]


@pytest.mark.django_db
def test_api_activate_under_inactive_parent_is_400(company_a, admin_a, tree, client_for):
    client = _client(client_for, admin_a, company_a)
    for code in ("811", "81"):
        assert client.post(f"{BASE}/{tree[code].pk}/deactivate/").status_code == 200
    response = client.post(f"{BASE}/{tree['811'].pk}/activate/")
    assert response.status_code == 400
    assert "reactívala" in response.json()["detail"]


@pytest.mark.django_db
def test_api_allow_posting_with_children_is_400(company_a, admin_a, tree, client_for):
    response = _client(client_for, admin_a, company_a).post(
        f"{BASE}/{tree['81'].pk}/allow-posting/"
    )
    assert response.status_code == 400
    assert "subcuentas" in response.json()["detail"]


@pytest.mark.django_db
def test_api_accountant_creating_a_grouping_account_is_403(company_a, user_with_role, client_for):
    client = _client(client_for, user_with_role(Role.ACCOUNTANT), company_a)
    response = client.post(
        f"{BASE}/", {"code": "7", "name": "Ingresos", "allows_posting": False}, format="json"
    )
    assert response.status_code == 403
    assert "Solo un administrador" in response.json()["detail"]
    ok = client.post(f"{BASE}/", {"code": "7", "name": "Ingresos"}, format="json")
    assert ok.status_code == 201


# --------------------------------------------------------------------- concurrencia


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


def _committed_tree():
    """Empresa nueva confirmada con 9 (agrupación) -> 91 y 92. Queda en la base de pruebas
    (nombre aleatorio; ninguna prueba cuenta empresas globalmente)."""
    tag = uuid.uuid4().hex[:10]
    company = Company.all_objects.create(name=f"Jerarquía {tag}")
    user = User.objects.create_user(f"jerarquia-{tag}@example.com", "x")
    Membership.objects.create(user=user, company=company, role=Role.ADMIN)
    with company_context(company):
        nine = services.create_account(code="9", name="Nueve", user=user, allows_posting=False)
        n91 = services.create_account(code="91", name="Noventa y uno", user=user)
        n92 = services.create_account(code="92", name="Noventa y dos", user=user)
    return company, user, {"9": nine, "91": n91, "92": n92}


def _race(company, first, second):
    """Ejecuta ``first`` en una transacción que queda abierta, lanza ``second`` en otro
    hilo, comprueba que espera a un bloqueo y después confirma ``first``."""
    done, release = threading.Event(), threading.Event()

    def hold():
        with company_context(company), transaction.atomic():
            result = first()
            done.set()
            assert release.wait(TIMEOUT)
            return result

    def run_second():
        with company_context(company):
            return second()

    t1, r1 = _in_thread(hold)
    try:
        assert done.wait(TIMEOUT), r1
        t2, r2 = _in_thread(run_second)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
        assert t2.is_alive()
    finally:
        release.set()
    _join(t1, t2)
    return r1, r2


def test_create_child_waits_for_parent_deactivation_and_is_rejected(django_db_blocker):
    with django_db_blocker.unblock():
        company, user, acc = _committed_tree()
        with company_context(company):
            _deactivate(acc["91"], user)
            _deactivate(acc["92"], user)
        r1, r2 = _race(
            company,
            lambda: _deactivate(acc["9"], user),
            lambda: services.create_account(code="93", name="Hija", user=user),
        )
        assert "error" not in r1, r1
        assert isinstance(r2.get("error"), AccountingError), r2
        assert "desactivada" in str(r2["error"])
        with company_context(company):
            assert not Account.objects.filter(code="93").exists()
            assert not _active(acc["9"].pk)


def test_parent_deactivation_waits_for_child_creation_and_is_rejected(django_db_blocker):
    with django_db_blocker.unblock():
        company, user, acc = _committed_tree()
        with company_context(company):
            _deactivate(acc["91"], user)
            _deactivate(acc["92"], user)
        r1, r2 = _race(
            company,
            lambda: services.create_account(code="93", name="Hija", user=user),
            lambda: _deactivate(acc["9"], user),
        )
        assert "error" not in r1, r1
        assert isinstance(r2.get("error"), AccountingError), r2
        assert "subcuentas activas (93)" in str(r2["error"])
        with company_context(company):
            assert _active(acc["9"].pk)


def test_child_reactivation_waits_for_parent_deactivation_and_is_rejected(django_db_blocker):
    with django_db_blocker.unblock():
        company, user, acc = _committed_tree()
        with company_context(company):
            _deactivate(acc["91"], user)
            _deactivate(acc["92"], user)
        r1, r2 = _race(
            company,
            lambda: _deactivate(acc["9"], user),
            lambda: _activate(acc["91"], user),
        )
        assert "error" not in r1, r1
        assert isinstance(r2.get("error"), AccountingError), r2
        assert "reactívala" in str(r2["error"])
        with company_context(company):
            assert not _active(acc["91"].pk)
            assert not _active(acc["9"].pk)


def test_parent_deactivation_waits_for_child_reactivation_and_is_rejected(django_db_blocker):
    with django_db_blocker.unblock():
        company, user, acc = _committed_tree()
        with company_context(company):
            _deactivate(acc["91"], user)
            _deactivate(acc["92"], user)
        r1, r2 = _race(
            company,
            lambda: _activate(acc["91"], user),
            lambda: _deactivate(acc["9"], user),
        )
        assert "error" not in r1, r1
        assert isinstance(r2.get("error"), AccountingError), r2
        assert "subcuentas activas (91)" in str(r2["error"])
        with company_context(company):
            assert _active(acc["91"].pk)
            assert _active(acc["9"].pk)


def test_database_serializes_raw_deactivation_and_insert(django_db_blocker):
    """Sin pasar por el servicio: el trigger bloquea el padre y el alta en SQL directo
    espera a la desactivación en curso y la ve."""
    with django_db_blocker.unblock():
        company, user, acc = _committed_tree()
        with company_context(company):
            _deactivate(acc["91"], user)
            _deactivate(acc["92"], user)
        r1, r2 = _race(
            company,
            lambda: sql(
                "UPDATE accounting_account SET is_active = false WHERE id = %s", [acc["9"].pk]
            ),
            lambda: raw_account(company.pk, "93", acc["9"].pk),
        )
        assert "error" not in r1, r1
        assert getattr(r2.get("error"), "__cause__", None) is not None, r2
        assert r2["error"].__cause__.sqlstate == CHECK_VIOLATION
