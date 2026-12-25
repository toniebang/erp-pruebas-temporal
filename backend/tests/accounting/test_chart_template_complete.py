"""Completar el plan de una empresa que ya tiene cuentas con las oficiales que le faltan.

Decisión del usuario: el plan oficial de 3 y 4 cifras se añade también a las empresas ya
creadas. No se toca ninguna cuenta existente (nombre, estado, indicadores); las que
colgarían de una cuenta con movimientos, desactivada o que ya se usa para contabilizar se
omiten y se dice cuáles. Solo el administrador.
"""

from decimal import Decimal

import pytest

from apps.accounting import chart_templates, services
from apps.accounting.models import Account, Journal
from apps.accounting.services import AccountingError
from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditAction, AuditLog, Role
from apps.core.tenancy import company_context
from tests.conftest import company_host

pytestmark = pytest.mark.django_db

URL = "/api/accounting/accounts/complete-template/"


@pytest.fixture
def total():
    return len(chart_templates.load().accounts)


def _create(user, *codes, **kwargs):
    return [services.create_account(code=c, name=f"Propia {c}", user=user, **kwargs) for c in codes]


def _post_entry(user, debit, credit):
    services.create_entry(
        journal=Journal.objects.first(),
        date=services.today(),
        description="Movimiento",
        document_reference="DOC-1",
        lines=[
            services.LineInput(account=debit, debit=Decimal(100)),
            services.LineInput(account=credit, credit=Decimal(100)),
        ],
        user=user,
    )


def _complete(company, user, **kwargs):
    with company_context(company):
        return services.complete_chart_template(user=user, **kwargs)


def _tree(company):
    with company_context(company):
        return {
            a.code: (a.parent.code if a.parent else None, a.allows_posting)
            for a in Account.objects.select_related("parent")
        }


def _request(client_for, user, company, method="post", body=None):
    client = client_for(user)
    kwargs = {"format": "json", "HTTP_HOST": company_host(company)}
    return getattr(client, method)(URL, body if method == "post" else None, **kwargs)


# --------------------------------------------------------------------- qué se añade


def test_a_chart_of_classes_and_two_digits_gets_everything(company_a, admin_a, total):
    """El caso de las empresas que cargaron la plantilla anterior (83 cuentas de grupo)."""
    with company_context(company_a):
        old = [a.code for a in chart_templates.load().in_load_order() if len(a.code) <= 2]
        _create(admin_a, *old, allows_posting=False)
    created, plan = _complete(company_a, admin_a)
    assert len(created) == total - len(old)
    assert plan.skipped == ()
    tree = _tree(company_a)
    assert len(tree) == total
    assert all((parent or "") == code[:-1] for code, (parent, _) in tree.items())
    parents = {parent for parent, _ in tree.values()}
    assert all(posting == (code not in parents) for code, (_, posting) in tree.items())


def test_the_result_is_the_same_as_loading_from_scratch(company_a, company_b, admin_a, admin_b):
    with company_context(company_a):
        _create(admin_a, "5", "57", allows_posting=False)
    _complete(company_a, admin_a)
    with company_context(company_b):
        services.load_chart_template(user=admin_b)
    assert _tree(company_a) == _tree(company_b)


def test_accounts_with_entries_keep_working_and_their_branch_is_omitted(company_a, admin_a, total):
    with company_context(company_a):
        purchases, bank = _create(admin_a, "601", "52111")
        _post_entry(admin_a, purchases, bank)
    created, plan = _complete(company_a, admin_a)
    (branch,) = plan.skipped
    assert (branch.code, branch.reason) == ("601", "entries")
    assert branch.name == "Propia 601"
    assert branch.omitted == ("6011", "6012", "6013", "6014", "6015", "6019")
    # total - 601 (ya estaba) - 6 omitidas; 52111 no es de la plantilla.
    assert len(created) == total - 1 - 6
    tree = _tree(company_a)
    assert tree["601"] == ("60", True)
    assert "6011" not in tree
    with company_context(company_a):
        # Sigue admitiendo asientos.
        _post_entry(admin_a, Account.objects.get(code="601"), Account.objects.get(code="5711"))


def test_an_account_in_use_without_entries_is_not_turned_into_a_group(company_a, admin_a):
    """Admite movimientos y no tiene subcuentas: puede estar en los ajustes de facturación."""
    with company_context(company_a):
        _create(admin_a, "411", requires_party=True)
    _, plan = _complete(company_a, admin_a)
    assert [(b.code, b.reason) for b in plan.skipped] == [("411", "posting")]
    assert "4111" in plan.skipped[0].omitted
    with company_context(company_a):
        account = Account.objects.get(code="411")
        assert (account.allows_posting, account.requires_party) == (True, True)
        assert account.name == "Propia 411"


def test_an_inactive_account_stays_inactive_and_gets_nothing(company_a, admin_a):
    with company_context(company_a):
        (account,) = _create(admin_a, "58", allows_posting=False)
        services.set_account_active(account, is_active=False, user=admin_a)
    _, plan = _complete(company_a, admin_a)
    assert [(b.code, b.reason) for b in plan.skipped] == [("58", "inactive")]
    # Se omite la rama entera, no solo el primer nivel.
    assert {"581", "5811"} <= set(plan.skipped[0].omitted) or "581" in plan.skipped[0].omitted
    assert not any(c.startswith("58") and c != "58" for c in _tree(company_a))


def test_own_subaccounts_move_under_the_new_official_ones(company_a, admin_a):
    with company_context(company_a):
        _create(admin_a, "5", "52", allows_posting=False)
        bank, cash = _create(admin_a, "52111", "5711")
        _post_entry(admin_a, bank, cash)
    assert _tree(company_a)["52111"] == ("52", True)
    _complete(company_a, admin_a)
    tree = _tree(company_a)
    assert tree["52111"] == ("5211", True)
    # 5211 no tiene subcuentas en la plantilla, pero sí en la empresa: solo agrupa.
    assert tree["5211"] == ("521", False)
    assert tree["5711"] == ("571", True)
    with company_context(company_a):
        assert Account.objects.get(code="5711").name == "Propia 5711"
        row = AuditLog.objects.get(action=AuditAction.LOAD_TEMPLATE)
    assert row.changes["adopted_children"]["52111"] == ["52", "5211"]
    assert row.changes["adopted_children"]["5711"] == ["5", "571"]


def test_a_second_run_has_nothing_to_add(company_a, admin_a):
    with company_context(company_a):
        services.load_chart_template(user=admin_a)
        assert services.preview_chart_template(user=admin_a).missing == ()
        before = AuditLog.objects.count()
    with pytest.raises(AccountingError, match="ya está completo") as error:
        _complete(company_a, admin_a)
    assert error.value.code == "chart_complete"
    with company_context(company_a):
        assert AuditLog.objects.count() == before


def test_it_uses_few_queries(company_a, admin_a, django_assert_max_num_queries):
    with company_context(company_a):
        _create(admin_a, "5", "57", allows_posting=False)
        with django_assert_max_num_queries(20):
            services.complete_chart_template(user=admin_a)


# --------------------------------------------------------------------- auditoría e idioma


def test_it_leaves_one_audit_record_with_what_was_added_and_omitted(company_a, admin_a):
    with company_context(company_a):
        _create(admin_a, "601")
        before = AuditLog.objects.count()
    created, _ = _complete(company_a, admin_a, language="fr")
    with company_context(company_a):
        (row,) = AuditLog.objects.order_by("id")[before:]
        assert Account.objects.get(code="57").name == "Caisse"
        assert Account.objects.get(code="601").name == "Propia 601"
    assert (row.action, row.user_id) == (AuditAction.LOAD_TEMPLATE, admin_a.pk)
    assert row.changes["mode"] == "complete"
    assert row.changes["codes"] == [a.code for a in created]
    assert row.changes["omitted"]["601"][0] == "6011"
    assert row.changes["language"] == "fr"


# --------------------------------------------------------------------- permisos y empresa


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER, Role.HR])
def test_only_the_admin(company_a, user_with_role, client_for, role):
    user = user_with_role(role)
    with pytest.raises(NotAuthorizedError):
        _complete(company_a, user)
    with pytest.raises(NotAuthorizedError), company_context(company_a):
        services.preview_chart_template(user=user)
    for method in ("get", "post"):
        assert _request(client_for, user, company_a, method, {}).status_code == 403
    assert _tree(company_a) == {}


def test_users_of_other_companies_cannot(company_a, admin_b, client_for):
    for method in ("get", "post"):
        assert _request(client_for, admin_b, company_a, method, {}).status_code == 403
    assert _tree(company_a) == {}


def test_other_companies_are_not_touched_nor_read(company_a, company_b, admin_a, admin_b):
    with company_context(company_b):
        _create(admin_b, "601")
    _, plan = _complete(company_a, admin_a)
    assert plan.skipped == ()
    assert _tree(company_b) == {"601": (None, True)}


# --------------------------------------------------------------------- API


def test_api_preview_changes_nothing_and_matches_the_result(company_a, admin_a, client_for, total):
    with company_context(company_a):
        _create(admin_a, "601")
    preview = _request(client_for, admin_a, company_a, "get")
    assert preview.status_code == 200, preview.content
    body = preview.json()
    assert body["accounts_missing"] == total - 1 - 6
    assert body["accounts_omitted"] == 6
    assert body["skipped"] == [
        {
            "code": "601",
            "name": "Propia 601",
            "reason": "posting",
            "omitted": ["6011", "6012", "6013", "6014", "6015", "6019"],
        }
    ]
    # 601 no colgaba de nada: pasa a su cuenta oficial.
    assert [(m["code"], m["parent_code"]) for m in body["moved"]] == [("601", "60")]
    assert len(_tree(company_a)) == 1

    done = _request(client_for, admin_a, company_a, "post", {"language": "es"})
    assert done.status_code == 201, done.content
    assert done.json() == {
        "language": "es",
        "accounts_created": body["accounts_missing"],
        "accounts_omitted": 6,
        "skipped": body["skipped"],
    }
    again = _request(client_for, admin_a, company_a, "post", {})
    assert again.status_code == 400
    assert again.json()["code"] == "chart_complete"


def test_api_preview_lists_own_accounts_that_would_move(company_a, admin_a, client_for):
    """Una cuenta propia con un código oficial cercano puede acabar donde no toca (un banco
    en 5261 cuelga de «intereses devengados»): se avisa antes."""
    with company_context(company_a):
        _create(admin_a, "5", "52", allows_posting=False)
        _create(admin_a, "5269")
    client = client_for(admin_a)
    response = client.get(URL, {"language": "fr"}, HTTP_HOST=company_host(company_a))
    assert response.json()["moved"] == [
        {
            "code": "5269",
            "name": "Propia 5269",
            "parent_code": "526",
            "parent_name": "Banques, intérêts courus",
        }
    ]
    bad = client.get(URL, {"language": "de"}, HTTP_HOST=company_host(company_a))
    assert bad.status_code == 400


@pytest.mark.parametrize("body", [{"language": "de"}, {"language": "es", "extra": 1}])
def test_api_rejects_bad_requests(company_a, admin_a, client_for, body):
    assert _request(client_for, admin_a, company_a, "post", body).status_code == 400
    assert _tree(company_a) == {}


def test_api_only_the_write_is_throttled(company_a, admin_a, client_for, settings):
    from django.core.cache import cache

    settings.ACCOUNTING_WRITE_THROTTLE_RATE = "1/min"
    cache.clear()
    assert _request(client_for, admin_a, company_a, "post", {}).status_code == 201
    assert _request(client_for, admin_a, company_a, "post", {}).status_code == 429
    assert _request(client_for, admin_a, company_a, "get").status_code == 200
