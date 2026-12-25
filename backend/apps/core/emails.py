"""Forma canónica de los emails de las cuentas: ÚNICA función de normalización.

La usan ``UserManager`` (alta de cuentas por comandos, admin e invitaciones, y búsqueda
en el login con ``get_by_natural_key``), el límite de intentos por cuenta del login y las
invitaciones (``apps.core.invitations``). Así la misma dirección escrita de formas
distintas (mayúsculas, NFC/NFD, dominio en Unicode o en punycode) es siempre la misma
cuenta y comparte contador de intentos.

Antes de desplegar con usuarios reales hay que comprobar que no quedan emails guardados
sin normalizar (``backend/README.md``, «Emails de las cuentas»).
"""

from __future__ import annotations

import unicodedata

import idna

from .text import has_control_chars, has_surrogates

# Longitud máxima de un email (columnas de User e Invitation).
EMAIL_MAX_LENGTH = 254


class EmailNormalizationError(ValueError):
    """El email no se puede canonizar (vacío, sin ``@``, caracteres de control o de
    formato, dominio no convertible a ASCII o demasiado largo)."""


def canonical_email(value) -> str:
    """- Sin caracteres de control, de formato ni rellenos invisibles (``apps.core.text``).
    - Unicode en NFC.
    - Dominio en minúsculas y en ASCII (IDNA, punycode): ``exämple.com`` →
      ``xn--exmple-cua.com``.
    - Todo en minúsculas (como hacía ``UserManager``).
    """
    text = unicodedata.normalize("NFC", str(value).strip())
    if has_control_chars(text) or has_surrogates(text):
        raise EmailNormalizationError("El email contiene caracteres no admitidos.")
    local, at, domain = text.rpartition("@")
    if not at or not local or not domain:
        raise EmailNormalizationError("El email no es válido.")
    try:
        # IDNA 2008 con UTS 46 no transicional: «straße.de» y «strasse.de» son dominios
        # distintos (el códec "idna" de Python aplica IDNA 2003 y los confundía).
        domain = idna.encode(domain, uts46=True, transitional=False).decode("ascii")
    except (idna.IDNAError, UnicodeError):
        raise EmailNormalizationError("El dominio del email no es válido.") from None
    normalized = f"{local}@{domain}".lower()
    if len(normalized) > EMAIL_MAX_LENGTH:
        raise EmailNormalizationError("El email es demasiado largo.")
    return normalized


def canonical_email_or_none(value) -> str | None:
    try:
        return canonical_email(value)
    except EmailNormalizationError:
        return None


def email_lookup_values(value) -> list[str]:
    """Valores con los que buscar una cuenta por su email: la forma canónica y, por
    compatibilidad con cuentas antiguas guardadas sin normalizar, el texto tal cual (la
    búsqueda exacta que se hacía antes). Sin forma canónica (p. ej. con caracteres de
    formato), solo el texto tal cual: no coincide con ninguna cuenta normalizada."""
    raw = str(value).strip()
    canonical = canonical_email_or_none(raw)
    return [canonical, raw] if canonical and canonical != raw else [raw]
