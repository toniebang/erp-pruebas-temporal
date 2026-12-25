"""Plantillas de plan de cuentas (archivos JSON de este paquete).

Formato (``syscohada_2017.json``):

    {
      "template": "syscohada_2017",          # igual que el nombre del archivo
      "title": {"es": "...", "fr": "..."},    # un texto por idioma declarado
      "version": "...", "status": "...", "date": "AAAA-MM-DD",
      "languages": ["es", "fr"],              # idiomas disponibles
      "notes": "...",
      "sources": [{"title": "...", "url": "https://..."}],
      "accounts": [
        {"code": "1", "name": {"es": "...", "fr": "..."}},
        {"code": "4011", "name": {...}, "requires_party": true},   # opcional: exige tercero
        ...
      ]
    }

Reglas que se comprueban al cargar (``ChartTemplateError`` si no se cumplen):
- Códigos únicos, solo dígitos ASCII: clases de 1 dígito (del 1 al 9) y cuentas de 2 a
  4 dígitos (las que fija el SYSCOHADA; de ahí en adelante subdivide cada empresa).
- Sin saltos: la cuenta de n dígitos tiene en la plantilla la de n-1 dígitos con la que
  empieza (4011 -> 401 -> 40 -> 4), y cada clase tiene al menos una cuenta.
- ``requires_party`` (opcional) es ``true`` y solo se admite en cuentas sin subcuentas.
- ``date`` en formato ISO extendido estricto ``AAAA-MM-DD``.
- Cada nombre tiene exactamente los idiomas declarados en ``languages``, no vacíos, sin
  espacios alrededor, sin caracteres de control ni invisibles y de 200 caracteres como
  máximo (longitud de ``Account.name``).

Para añadir un idioma (p. ej. inglés) basta con añadirlo a ``languages`` y rellenar ese
idioma en ``title`` y en todas las cuentas: el código no cambia.

La plantilla cargada se guarda en caché (``load``) y es inmutable: objetos congelados,
tuplas y ``MappingProxyType``; ningún llamante puede alterar la de los demás.
"""

from __future__ import annotations

import datetime
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType

from apps.core.text import has_control_chars

TEMPLATES_DIR = Path(__file__).resolve().parent
DEFAULT_TEMPLATE = "syscohada_2017"
_TEMPLATE_NAME_RE = re.compile(r"[a-z0-9_]{1,50}")
_LANGUAGE_RE = re.compile(r"[a-z]{2}")
_CODE_RE = re.compile(r"[1-9][0-9]{0,3}")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
NAME_MAX_LENGTH = 200  # Account.name


class ChartTemplateError(ValueError):
    """La plantilla no existe o su archivo no es válido (error del programa, no del usuario)."""


@dataclass(frozen=True)
class TemplateAccount:
    code: str
    names: Mapping[str, str]
    requires_party: bool = False
    # Tiene subcuentas en la plantilla: solo agrupa. Las demás admiten movimientos.
    is_group: bool = False

    @property
    def parent_code(self) -> str | None:
        return self.code[:-1] or None


@dataclass(frozen=True)
class ChartTemplate:
    template: str
    title: Mapping[str, str]
    version: str
    status: str
    date: datetime.date
    languages: tuple[str, ...]
    sources: tuple[Mapping[str, str], ...]
    accounts: tuple[TemplateAccount, ...]

    def in_load_order(self) -> list[TemplateAccount]:
        """Por número de cifras: cada padre existe antes que sus hijas."""
        return sorted(self.accounts, key=lambda a: (len(a.code), a.code))


def available_templates() -> list[str]:
    return sorted(p.stem for p in TEMPLATES_DIR.glob("*.json"))


@lru_cache(maxsize=8)
def load(name: str = DEFAULT_TEMPLATE) -> ChartTemplate:
    """Lee y valida la plantilla ``name`` (``<name>.json`` de este paquete)."""
    if not isinstance(name, str) or not _TEMPLATE_NAME_RE.fullmatch(name):
        raise ChartTemplateError(f"Nombre de plantilla no válido: {name!r}.")
    path = TEMPLATES_DIR / f"{name}.json"
    if not path.is_file():
        raise ChartTemplateError(f"No existe la plantilla {name}.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ChartTemplateError(f"La plantilla {name} no es JSON UTF-8 válido: {exc}") from exc
    return parse(data, expected_name=name)


def parse(data, *, expected_name: str | None = None) -> ChartTemplate:
    """Valida el contenido de una plantilla ya decodificado."""
    if not isinstance(data, dict):
        raise ChartTemplateError("La plantilla debe ser un objeto JSON.")
    required = {
        "template",
        "title",
        "version",
        "status",
        "date",
        "languages",
        "sources",
        "accounts",
    }
    missing = sorted(required - set(data))
    if missing:
        raise ChartTemplateError(f"Faltan campos en la plantilla: {', '.join(missing)}.")
    name = data["template"]
    if not isinstance(name, str) or not _TEMPLATE_NAME_RE.fullmatch(name):
        raise ChartTemplateError("template debe ser un nombre en minúsculas, dígitos y _.")
    if expected_name is not None and name != expected_name:
        raise ChartTemplateError(f"La plantilla se llama {name!r} y el archivo {expected_name!r}.")

    languages = data["languages"]
    if (
        not isinstance(languages, list)
        or not languages
        or len(set(languages)) != len(languages)
        or not all(isinstance(lang, str) and _LANGUAGE_RE.fullmatch(lang) for lang in languages)
    ):
        raise ChartTemplateError("languages debe ser una lista no vacía de códigos ISO 639-1.")

    for field in ("version", "status", "notes"):
        if field in data:
            _check_text(field, data[field], max_length=2000)
    title = _check_names("title", data["title"], languages, max_length=NAME_MAX_LENGTH)
    raw_date = data["date"]
    try:
        if not isinstance(raw_date, str) or not _DATE_RE.fullmatch(raw_date):
            raise ValueError(raw_date)
        date = datetime.date.fromisoformat(raw_date)
    except ValueError as exc:
        raise ChartTemplateError("date debe tener la forma AAAA-MM-DD.") from exc

    sources = data["sources"]
    if not isinstance(sources, list) or not sources:
        raise ChartTemplateError("sources debe ser una lista no vacía.")
    for n, source in enumerate(sources):
        if not isinstance(source, dict) or set(source) != {"title", "url"}:
            raise ChartTemplateError(f"sources[{n}] debe tener title y url.")
        _check_text(f"sources[{n}].title", source["title"], max_length=2000)
        _check_text(f"sources[{n}].url", source["url"], max_length=2000)
        if not source["url"].startswith("https://"):
            raise ChartTemplateError(f"sources[{n}].url debe empezar por https://.")

    raw_accounts = data["accounts"]
    if not isinstance(raw_accounts, list) or not raw_accounts:
        raise ChartTemplateError("accounts debe ser una lista no vacía.")
    accounts: list[TemplateAccount] = []
    seen: set[str] = set()
    for n, raw in enumerate(raw_accounts):
        if not isinstance(raw, dict) or set(raw) - {"requires_party"} != {"code", "name"}:
            raise ChartTemplateError(
                f"accounts[{n}] debe tener code y name (y, si acaso, requires_party)."
            )
        if raw.get("requires_party", True) is not True:
            raise ChartTemplateError(f"accounts[{n}]: requires_party solo puede ser true.")
        code = raw["code"]
        if not isinstance(code, str) or not code.isascii() or not _CODE_RE.fullmatch(code):
            raise ChartTemplateError(
                f"accounts[{n}]: código {code!r} no válido (de 1 a 4 dígitos, del 1 al 9)."
            )
        if code in seen:
            raise ChartTemplateError(f"Código repetido en la plantilla: {code}.")
        seen.add(code)
        names = _check_names(f"accounts[{n}] ({code})", raw["name"], languages)
        accounts.append(
            TemplateAccount(
                code=code,
                names=MappingProxyType(names),
                requires_party="requires_party" in raw,
            )
        )

    for account in accounts:
        if account.parent_code is not None and account.parent_code not in seen:
            level = "clase" if len(account.parent_code) == 1 else "cuenta"
            raise ChartTemplateError(
                f"La cuenta {account.code} no tiene su {level} {account.parent_code} "
                "en la plantilla."
            )
    with_children = {a.parent_code for a in accounts if a.parent_code is not None}
    accounts = [replace(a, is_group=a.code in with_children) for a in accounts]
    for account in accounts:
        if account.is_group and account.requires_party:
            raise ChartTemplateError(
                f"La cuenta {account.code} solo agrupa: no puede exigir tercero."
            )
    childless = sorted(c for c in seen if len(c) == 1 and c not in with_children)
    if childless:
        raise ChartTemplateError(f"Clases sin ninguna cuenta: {', '.join(childless)}.")
    return ChartTemplate(
        template=name,
        title=MappingProxyType(title),
        version=data["version"],
        status=data["status"],
        date=date,
        languages=tuple(languages),
        sources=tuple(MappingProxyType(dict(s)) for s in sources),
        accounts=tuple(accounts),
    )


def _check_text(label: str, value, *, max_length: int) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ChartTemplateError(f"{label}: texto vacío o con espacios alrededor.")
    if len(value) > max_length:
        raise ChartTemplateError(f"{label}: más de {max_length} caracteres.")
    if has_control_chars(value):
        raise ChartTemplateError(f"{label}: contiene caracteres de control o invisibles.")
    return value


def _check_names(
    label: str, names, languages: list[str], *, max_length: int = NAME_MAX_LENGTH
) -> dict[str, str]:
    if not isinstance(names, dict) or set(names) != set(languages):
        raise ChartTemplateError(
            f"{label}: el nombre debe tener exactamente los idiomas {', '.join(languages)}."
        )
    return {
        lang: _check_text(f"{label}[{lang}]", names[lang], max_length=max_length)
        for lang in languages
    }
