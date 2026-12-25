"""Equivalencias de puestos. El texto de cada versión sigue siendo el original."""

from unicodedata import combining, normalize

POSITIONS = (
    {"es": "Analista contable", "fr": "Analyste comptable", "en": "Accounting analyst"},
    {"es": "Supervisor de turno", "fr": "Chef de quart", "en": "Shift supervisor"},
    {"es": "Gestor de cuentas", "fr": "Gestionnaire de comptes", "en": "Account manager"},
    {"es": "Responsable de almacén", "fr": "Responsable d’entrepôt", "en": "Warehouse manager"},
    {"es": "Analista de sistemas", "fr": "Analyste de systèmes", "en": "Systems analyst"},
    {
        "es": "Auxiliar de gestión",
        "fr": "Assistant administratif",
        "en": "Administrative assistant",
    },
    {
        "es": "Técnico de mantenimiento",
        "fr": "Technicien de maintenance",
        "en": "Maintenance technician",
    },
    {
        "es": "Coordinador de transporte",
        "fr": "Coordinateur de transport",
        "en": "Transport coordinator",
    },
)

BY_TITLE = {title.upper(): labels for labels in POSITIONS for title in labels.values()}


def _search_key(value):
    text = normalize("NFD", value.casefold().replace("’", "'"))
    return "".join(char for char in text if not combining(char))


def matching_titles(term):
    """Busca también por las traducciones antes de paginar y sumar salarios."""
    needle = _search_key(term)
    return [
        title.upper()
        for labels in POSITIONS
        if any(needle in _search_key(label) for label in labels.values())
        for title in labels.values()
    ]
