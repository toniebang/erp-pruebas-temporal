"""Forma canónica de los emails de las cuentas (apps.core.emails), compartida por
UserManager, el login, su límite por cuenta, los comandos y las invitaciones."""

import unicodedata

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.emails import EmailNormalizationError, canonical_email
from apps.core.models import Company, Membership, Role, User

from .conftest import PASSWORD, company_host

UNICODE = "Persona@Exämple.com"
PUNYCODE = "persona@xn--exmple-cua.com"
LOGIN = "/api/auth/login/"


@pytest.mark.parametrize(
    "value",
    [UNICODE, unicodedata.normalize("NFD", UNICODE), " persona@EXÄMPLE.com ", PUNYCODE.upper()],
)
def test_canonical_form(value):
    assert canonical_email(value) == PUNYCODE


@pytest.mark.parametrize(
    ("unicode", "ascii"),
    [("ana@straße.de", "ana@strasse.de"), ("ana@ς.gr", "ana@σ.gr")],
)
def test_idna2008_keeps_distinct_domains_apart(unicode, ascii):
    # IDNA 2003 (códec "idna" de Python) convertía ß en ss y ς en σ: dos buzones de
    # dueños distintos acababan en la misma cuenta (revisión de seguridad, MEDIA).
    assert canonical_email(unicode) != canonical_email(ascii)
    assert canonical_email(unicode).isascii()
    assert canonical_email("ana@straße.de") == "ana@xn--strae-oqa.de"


@pytest.mark.parametrize(
    "value",
    ["x@example.com‮", "x@exa​mple.com", "x﻿@example.com", "sin-arroba", "@x.com"],
)
def test_rejected(value):
    with pytest.raises(EmailNormalizationError):
        canonical_email(value)


def test_create_user_stores_punycode(db):
    user = User.objects.create_user(UNICODE, PASSWORD)
    assert user.email == PUNYCODE
    assert User.objects.get_by_natural_key(unicodedata.normalize("NFD", UNICODE)) == user
    with pytest.raises(ValueError):
        User.objects.create_user("x@exa​mple.com", PASSWORD)
    superuser = User.objects.create_superuser("Jefe@Exämple.com", PASSWORD)
    assert superuser.email == "jefe@xn--exmple-cua.com"


@pytest.fixture
def member(db, company_a):
    user = User.objects.create_user(UNICODE, PASSWORD)
    Membership.objects.create(user=user, company=company_a, role=Role.VIEWER)
    return user


def _login(company, email, password=PASSWORD):
    client = APIClient(HTTP_HOST=company_host(company))
    return client.post(LOGIN, {"email": email, "password": password}, format="json")


def test_login_with_unicode_and_punycode_forms(member, company_a):
    for email in (UNICODE, PUNYCODE, unicodedata.normalize("NFD", UNICODE), "PERSONA@exämple.COM"):
        assert _login(company_a, email).status_code == 200, email


def test_both_forms_share_the_account_counter(member, company_a):
    forms = [UNICODE, PUNYCODE] * 3
    codes = [_login(company_a, email, "mala-contraseña-x").status_code for email in forms[:5]]
    assert codes == [401] * 5
    # Sexto intento, con la otra forma y la contraseña correcta: mismo contador.
    assert _login(company_a, forms[5]).status_code == 429


@pytest.mark.parametrize("email", ["persona@exämple.com‮", "persona@exä​mple.com"])
def test_login_with_format_characters_looks_like_a_failed_login(member, company_a, email):
    reference = _login(company_a, "nadie@example.com")
    response = _login(company_a, email)
    assert response.status_code == reference.status_code == 401
    assert response.json() == reference.json()


def test_format_character_logins_count_for_the_limits(member, company_a):
    email = "persona@exämple.com‮"
    assert [_login(company_a, email).status_code for _ in range(5)] == [401] * 5
    assert _login(company_a, email).status_code == 429


def test_legacy_unnormalized_account_still_logs_in_with_its_exact_email(db, company_a):
    legacy = User(email="Legado@Example.COM")
    legacy.set_password(PASSWORD)
    legacy.save()
    Membership.objects.create(user=legacy, company=company_a, role=Role.VIEWER)
    assert _login(company_a, "Legado@Example.COM").status_code == 200


def test_create_company_finds_admin_by_any_form(member):
    call_command(
        "create_company", "Empresa IDN", "--admin-email", UNICODE, "--subdomain", "empresa-idn"
    )
    company = Company.all_objects.get(subdomain="empresa-idn")
    assert Membership.objects.get(company=company, user=member).role == Role.ADMIN
