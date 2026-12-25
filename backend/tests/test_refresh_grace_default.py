"""Valor por defecto del periodo de gracia de refresh (rama frontend-f2: 10 s -> 5 s).

Las pruebas de gracia de test_auth_api.py usan el valor por defecto o lo fijan en
``settings``; ninguna depende de que sea 10 s. Esta fija el valor por defecto nuevo y los
bordes del rango (0 y 60 se aceptan; -1 y 61 no).
"""

import importlib
from datetime import timedelta

import pytest
from django.core.exceptions import ImproperlyConfigured

VAR = "JWT_REFRESH_REUSE_GRACE_SECONDS"


@pytest.fixture
def base_module(monkeypatch):
    base = importlib.import_module("config.settings.base")
    yield base
    # Deja el módulo como estaba (sin la variable fijada por la prueba).
    monkeypatch.delenv(VAR, raising=False)
    importlib.reload(base)


def test_refresh_grace_defaults_to_5_seconds_when_variable_is_unset(monkeypatch, base_module):
    monkeypatch.delenv(VAR, raising=False)
    importlib.reload(base_module)
    assert timedelta(seconds=5) == base_module.JWT_REFRESH_REUSE_GRACE


@pytest.mark.parametrize("value", ["0", "60"])
def test_refresh_grace_accepts_range_limits(monkeypatch, base_module, value):
    monkeypatch.setenv(VAR, value)
    importlib.reload(base_module)
    assert timedelta(seconds=int(value)) == base_module.JWT_REFRESH_REUSE_GRACE


@pytest.mark.parametrize("value", ["-1", "61"])
def test_refresh_grace_rejects_values_outside_range(monkeypatch, base_module, value):
    monkeypatch.setenv(VAR, value)
    with pytest.raises(ImproperlyConfigured):
        importlib.reload(base_module)
