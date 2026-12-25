"""Validación de textos libres introducidos por el usuario.

Se rechazan estas categorías de Unicode:
- Cc (control): saltos de línea ``\n`` y ``\r``, tabuladores, NUL, etc.;
- Cf (formato): marcas de dirección (U+202E), espacios de ancho cero, etc.;
- Zl y Zp: separadores de línea (U+2028) y de párrafo (U+2029), que también parten
  el texto en varias líneas;
- Cs: sustitutos (surrogates) sueltos, que no son caracteres válidos y no se pueden
  codificar en UTF-8 (el parser JSON ya los rechaza con 400; esto es la segunda barrera).
En nombres, conceptos y justificantes no tienen uso legítimo y permiten textos que se
muestran distinto de lo que contienen (libros e informes engañosos). El espacio normal
y los demás separadores de espacio (Zs) se admiten.
"""

import unicodedata

from django.core.exceptions import ValidationError

CONTROL_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs"})
CONTROL_CHARS_MESSAGE = "El texto no puede contener caracteres de control ni invisibles."

# Caracteres que no son de control ni espacios, pero se muestran en blanco: letras de
# relleno (Lo), el patrón Braille vacío (So), marcas combinantes sin forma visible (Mn),
# selectores de variante, etc. Se rechazan en todos los textos libres, como los de
# control: permiten textos (un nombre, un concepto) que se ven vacíos. Rangos inclusivos.
INVISIBLE_FILLER_RANGES = (
    (0x034F, 0x034F),  # COMBINING GRAPHEME JOINER
    (0x115F, 0x1160),  # HANGUL CHOSEONG / JUNGSEONG FILLER
    (0x17B4, 0x17B5),  # KHMER VOWEL INHERENT AQ / AA
    (0x180B, 0x180F),  # MONGOLIAN FREE VARIATION SELECTORS y VOWEL SEPARATOR
    (0x2800, 0x2800),  # BRAILLE PATTERN BLANK
    (0x3164, 0x3164),  # HANGUL FILLER
    (0xFE00, 0xFE0F),  # VARIATION SELECTOR-1 a 16
    (0xFFA0, 0xFFA0),  # HALFWIDTH HANGUL FILLER
    (0x16FE4, 0x16FE4),  # KHITAN SMALL SCRIPT FILLER
    (0x1D159, 0x1D159),  # MUSICAL SYMBOL NULL NOTEHEAD
    (0xE0100, 0xE01EF),  # VARIATION SELECTOR-17 a 256
)


def is_invisible_filler(ch: str) -> bool:
    cp = ord(ch)
    return any(low <= cp <= high for low, high in INVISIBLE_FILLER_RANGES)


def has_control_chars(value: str) -> bool:
    """Caracteres de control (``CONTROL_CATEGORIES``) o de relleno invisibles."""
    return any(
        unicodedata.category(ch) in CONTROL_CATEGORIES or is_invisible_filler(ch) for ch in value
    )


def is_visually_blank(value: str) -> bool:
    """Sin ningún carácter visible: vacío o solo espacios, controles y rellenos."""
    return all(
        ch.isspace() or unicodedata.category(ch) in CONTROL_CATEGORIES or is_invisible_filler(ch)
        for ch in value
    )


def has_surrogates(value: str) -> bool:
    """Sustitutos sueltos (U+D800 a U+DFFF): JSON los admite escapados, pero no son
    texto válido."""
    return any("\ud800" <= ch <= "\udfff" for ch in value)


def no_control_chars(value) -> None:
    """Validador para campos de texto (DRF convierte el ValidationError de Django)."""
    if isinstance(value, str) and has_control_chars(value):
        raise ValidationError(CONTROL_CHARS_MESSAGE)


def _pg_char(cp: int) -> str:
    prefix = "\\" + ("u" if cp <= 0xFFFF else "U")
    return f"{prefix}{cp:04x}" if cp <= 0xFFFF else f"{prefix}{cp:08x}"


# CHECK de "al menos un carácter visible" para la base: alguno que no sea espacio, de
# control habitual ni de relleno invisible. Lista explícita (los espacios son los mismos
# que str.isspace) en vez de \S, cuyo significado en Postgres depende de la configuración
# regional: con locale C el espacio de no separación no cuenta como espacio. Los de
# control (Cc y los Cf habituales) se excluyen aquí solo para el "no vacío": rechazarlos
# en cualquier posición es cosa de los servicios (``has_control_chars``).
_DB_WHITESPACE = (
    r"\t\n\v\f\r\u001c-\u001f \u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000"
)
_DB_CONTROLS = (
    r"\u0001-\u0008\u000e-\u001b\u007f-\u0084\u0086-\u009f\u00ad\u061c\u200b-\u200f"
    r"\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff"
)
_DB_FILLERS = "".join(
    _pg_char(low) if low == high else f"{_pg_char(low)}-{_pg_char(high)}"
    for low, high in INVISIBLE_FILLER_RANGES
)
NON_BLANK_DB_REGEX = f"[^{_DB_WHITESPACE}{_DB_CONTROLS}{_DB_FILLERS}]"


def forbidden_ranges() -> list[tuple[int, int]]:
    """Rangos de los caracteres que rechaza ``has_control_chars`` (sin los sustitutos,
    que Postgres no admite en un texto), según la versión de Unicode de este Python."""
    ranges: list[tuple[int, int]] = []
    for cp in range(0x110000):
        if 0xD800 <= cp <= 0xDFFF:
            continue
        ch = chr(cp)
        if unicodedata.category(ch) in CONTROL_CATEGORIES or is_invisible_filler(ch):
            if ranges and ranges[-1][1] == cp - 1:
                ranges[-1] = (ranges[-1][0], cp)
            else:
                ranges.append((cp, cp))
    return ranges


# CHECK de "ningún carácter de control ni invisible" para la base: el mismo conjunto que
# ``has_control_chars`` (Cc, Cf, Zl, Zp y rellenos invisibles), como clase de Postgres.
# Segunda barrera para los textos que la aplicación puede escribir por SQL directo. El
# NUL (U+0000) no puede estar en un texto de Postgres y se omite. Es un literal (calcularlo
# recorre todo Unicode y tardaría en cada arranque); ``control_chars_db_regex()`` lo
# genera y una prueba comprueba que coinciden.
CONTROL_CHARS_DB_REGEX = (
    r"[\u0001-\u001f\u007f-\u009f\u00ad\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890-\u0891"
    r"\u08e2\u115f-\u1160\u17b4-\u17b5\u180b-\u180f\u200b-\u200f\u2028-\u202e\u2060-\u2064"
    r"\u2066-\u206f\u2800\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff9-\ufffb\U000110bd\U000110cd"
    r"\U00013430-\U00013438\U00016fe4\U0001bca0-\U0001bca3\U0001d159\U0001d173-\U0001d17a"
    r"\U000e0001\U000e0020-\U000e007f\U000e0100-\U000e01ef]"
)


def control_chars_db_regex() -> str:
    """Genera ``CONTROL_CHARS_DB_REGEX`` desde ``has_control_chars``."""
    body = "".join(
        _pg_char(low) if low == high else f"{_pg_char(low)}-{_pg_char(high)}"
        for low, high in forbidden_ranges()
    )
    return "[{}]".format(body.replace(_pg_char(0) + "-", _pg_char(1) + "-", 1))
