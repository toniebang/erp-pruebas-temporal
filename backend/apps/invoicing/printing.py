"""Impresión de facturas de venta en PDF (servicio de dominio; el dibujo está en
``apps.invoicing.pdf_layout``).

Decisiones del usuario:
- El PDF se genera cada vez a partir de los datos (no se guarda) y es DETERMINISTA: los
  mismos datos dan los mismos bytes (metadatos con la fecha de la factura, sin
  identificadores aleatorios).
- Idioma por factura (``Invoice.language``), con textos fijos propios del backend que no
  dependen del idioma de quien lo pide. Los textos y el formato numérico de cada idioma
  están en el catálogo ``LANGUAGES`` (una entrada por idioma).
- Contador local (P33, 15-12-2026): las facturas fiscales se emiten EN ESPAÑOL; en
  operaciones internacionales pueden ser bilingües español/francés o español/inglés. Por
  eso ``Invoice.language`` se imprime así (``DOCUMENT_LANGUAGES``): ``es`` = solo
  español; ``fr`` = español/francés; ``en`` = español/inglés. Cada etiqueta va en los dos
  idiomas, el español primero («Factura / Facture»). Números y fechas, siempre con el
  formato español (el de la lengua fiscal). Los códigos guardados no cambian (sin
  migración: el trigger de inmutabilidad impide reescribir las emitidas).
- Mientras no haya IVA (hasta la función 7), toda factura lleva la marca
  ``VAT_NOT_INCLUDED_NOTICE``: ÚNICO punto que hay que quitar en la función 7.
- Un borrador se imprime como vista previa con la marca de borrador.

Contenido (TODO POR VERIFICAR en lo legal; ``docs/normativa/facturacion-ge.md`` y
``terceros-identificacion-ge.md``):
- Emisor (FA5.b, FA9; R1 AUSCGIE art. 17, R2 AUDCG art. 59): razón social, forma
  jurídica, capital, domicilio social, NIF, RCCM y lugar de inscripción. En una factura
  emitida, la copia fija; en un borrador, el perfil fiscal actual. Si falta alguno, el
  PDF se genera igual: la API añade la cabecera ``X-Issuer-Data-Missing`` y el BORRADOR
  lleva un aviso visible (la emitida no: decisión del usuario). Ver
  ``missing_issuer_data``.
- Cliente (FA5.d): nombre, dirección y NIF (copia fija en la emitida; ficha actual en el
  borrador). El lector no ve la calle del cliente (D-079): su PDF no la lleva y lleva en
  cada página la marca "Copia de consulta — no válida para el cliente" (decisión del
  usuario).
- Cliente sin NIF (P23): si es persona física, «Consumidor final»; si es persona
  jurídica, falta el NIF. Ver ``missing_customer_data`` y la cabecera
  ``X-Customer-Data-Missing``.
- Serie (derivada del número: ``FV-2026``) y número correlativo, fecha de expedición
  (FA5.a, P20); vencimiento; moneda (FA13), con XAF impreso como FCFA. Fecha de
  entrega (P30, ``Invoice.delivery_date``): se imprime si existe.
- Líneas y total sin IVA (FA5.c y P21 exigen tipo y cuota de IVA: llegan en la función
  7). Huecos ya preparados en el dibujo: líneas de conversión a FCFA y tipo de cambio
  (P32, multimoneda en la 8b) y menciones legales (exenciones o IVA al 0 %, P38: el
  artículo que hay que citar está POR VERIFICAR).
- Las observaciones NO se imprimen: son internas (D-087).
- Idioma de la factura: P33 del contador (arriba). Las traducciones francesa e inglesa
  de los textos fijos son POR VERIFICAR (no las ha revisado un contador ni un traductor).
- Sin factura electrónica, QR ni firma (FA18: sin obligación conocida, POR VERIFICAR).
"""

from __future__ import annotations

import datetime
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings

from apps.accounting.reports import format_amount
from apps.core.models import Company, User
from apps.core.permissions import require_company_role
from apps.core.tenancy import require_current_company_id
from apps.core.text import CONTROL_CATEGORIES, is_invisible_filler
from apps.parties.models import PartyKind

from . import permissions
from .models import CompanyFiscalProfile, Invoice, InvoiceLanguage, InvoiceStatus, IssuerType
from .services import InvoicingError, profile_values

# ----------------------------------------------------------------- marca sin IVA

# ÚNICO PUNTO de la marca "sin validez fiscal" (decisión del usuario). En la función 7,
# cuando las facturas lleven IVA, se pone a ``None`` (o se borra) y desaparece de todos
# los PDF; con ella, la etiqueta del total vuelve a ser "Total" (``total_label``).
# VERIFICADO que la Orden Ministerial núm. 04/2025, de 5 de septiembre (de 2025), obliga
# a reflejar el IVA (FA1; se cita con número y fecha porque hay otras "4/2025"). En el
# texto francés se mantiene el nombre oficial en español; las traducciones quedan POR
# VERIFICAR.
# AVISO PARA LA FUNCIÓN 7 (decisión del usuario): es un interruptor GLOBAL. Al quitarlo,
# las facturas emitidas ANTES (sin IVA) también saldrían sin la marca al reimprimirse.
# Decidir en la función 7 si se conserva para ellas (p. ej. según la fecha de emisión o
# un dato de la propia factura).
VAT_NOT_INCLUDED_NOTICE: dict[str, str] | None = {
    InvoiceLanguage.EN: (
        "Not valid for tax purposes: VAT not included "
        "(Ministerial Order No. 04/2025 of 5 September 2025)"
    ),
    InvoiceLanguage.ES: (
        "Documento sin validez fiscal: no incluye IVA "
        "(Orden Ministerial núm. 04/2025, de 5 de septiembre)"
    ),
    InvoiceLanguage.FR: (
        "Document sans valeur fiscale : n\u2019inclut pas la TVA "
        "(Orden Ministerial n\u00b0 04/2025 du 5 septembre 2025)"
    ),
}
# Etiqueta del total mientras rige la marca (decisión del usuario): base sin IVA.
VAT_NOT_INCLUDED_TOTAL_LABEL: dict[str, str] = {
    InvoiceLanguage.EN: "Total excluding VAT",
    InvoiceLanguage.ES: "Total sin IVA",
    InvoiceLanguage.FR: "Total HT",
}


def vat_notice(language: str) -> str | None:
    """Texto de la marca sin IVA para una factura en ``language`` (bilingüe si la factura
    lo es); None cuando ya no haga falta."""
    if VAT_NOT_INCLUDED_NOTICE is None:
        return None
    return bilingual(VAT_NOT_INCLUDED_NOTICE[lang] for lang in document_languages(language))


def total_label(language: str, currency: str) -> str:
    """ "Total sin IVA (FCFA)" mientras rige la marca sin IVA; si no, "Total (FCFA)".
    Bilingüe si la factura lo es: "Total sin IVA / Total HT (FCFA)"."""
    langs = document_languages(language)
    if VAT_NOT_INCLUDED_NOTICE is None:
        label = bilingual(LANGUAGES[lang].texts["total"] for lang in langs)
    else:
        label = bilingual(VAT_NOT_INCLUDED_TOTAL_LABEL[lang] for lang in langs)
    return f"{label} ({currency_text(currency)})"


# ------------------------------------------------------------- idiomas del documento

# Idiomas en que se imprime cada valor de ``Invoice.language`` (P33 del contador local,
# 15-12-2026: factura fiscal en español; bilingüe es/fr o es/en en operaciones
# internacionales). El primero es el principal: da el formato de números y fechas y los
# nombres de países. Toda entrada empieza por el español.
DOCUMENT_LANGUAGES: dict[str, tuple[str, ...]] = {
    InvoiceLanguage.ES: (InvoiceLanguage.ES,),
    InvoiceLanguage.FR: (InvoiceLanguage.ES, InvoiceLanguage.FR),
    InvoiceLanguage.EN: (InvoiceLanguage.ES, InvoiceLanguage.EN),
}
BILINGUAL_SEPARATOR = " / "


def document_languages(language: str) -> tuple[str, ...]:
    """Idiomas del catálogo con que se imprime una factura en ``language``."""
    return DOCUMENT_LANGUAGES[language]


def primary_language(language: str) -> str:
    """Idioma principal (formato de números y fechas): siempre el español."""
    return document_languages(language)[0]


def bilingual(values) -> str:
    """Une los textos de cada idioma con " / ", español primero; un texto igual en los
    dos idiomas (``NIF``, ``RCCM``, ``Total``) se escribe una sola vez."""
    out: list[str] = []
    for value in values:
        if value not in out:
            out.append(value)
    return BILINGUAL_SEPARATOR.join(out)


def document_texts(language: str) -> dict[str, str]:
    """Textos fijos del documento de una factura en ``language`` (bilingües si procede).
    Los textos con huecos (``{n}``, ``{fields}``) conservan los huecos en cada idioma."""
    langs = document_languages(language)
    return {key: bilingual(LANGUAGES[lang].texts[key] for lang in langs) for key in TEXT_KEYS}


# Nombre impreso de la moneda: XAF es el código ISO del franco CFA de África Central,
# que el contador llama FCFA (P21: "total en FCFA"). Las demás, con su código ISO.
CURRENCY_PRINT_NAMES = {"XAF": "FCFA"}


def currency_text(code: str) -> str:
    return CURRENCY_PRINT_NAMES.get(code, code)


# ------------------------------------------------------------- textos por idioma


@dataclass(frozen=True)
class LanguageProfile:
    """Textos fijos y formato numérico de un idioma del PDF."""

    texts: dict[str, str]
    thousands_separator: str
    decimal_separator: str
    date_format: str  # strftime
    # Nombres de país por código ISO (los que falten se imprimen con su código).
    countries: dict[str, str]


# Claves que todo idioma debe tener (una prueba lo comprueba).
TEXT_KEYS = (
    "title",
    "draft_mark",
    "draft_number",
    "viewer_copy",
    "number",
    "issue_date",
    "issue_date_pending",
    "due_date",
    "currency",
    "customer",
    "tax_id",
    "legal_form",
    "share_capital",
    "registered_office",
    "trade_register",
    "trade_register_place",
    "description",
    "quantity",
    "unit_price",
    "discount",
    "amount",
    "total",
    "page",
    "continued",
    "missing_issuer_data",
    "field_legal_name",
    "field_tax_id",
    "field_street_address",
    "field_city",
    "field_country",
    "field_legal_form",
    "field_share_capital",
    "field_share_capital_zero",
    "field_trade_register_number",
    "field_trade_register_place",
    "document_title",
    "series",
    "delivery_date",
    "individual_tax_id",
    "final_consumer",
    "missing_customer_data",
    "customer_field_tax_id",
    "customer_field_address",
    "exchange_rate",
    "base_equivalent",
)

LANGUAGES: dict[str, LanguageProfile] = {
    InvoiceLanguage.EN: LanguageProfile(
        texts={
            "title": "INVOICE",
            "draft_mark": "DRAFT — unnumbered, not valid",
            "draft_number": "Unnumbered (draft)",
            "viewer_copy": "Reference copy — not valid for the customer",
            "number": "Number",
            "issue_date": "Issue date",
            "issue_date_pending": "Set on issue",
            "due_date": "Due date",
            "currency": "Currency",
            "customer": "Customer",
            "tax_id": "Tax ID (NIF)",
            "legal_form": "Legal form",
            "share_capital": "Share capital",
            "registered_office": "Registered office",
            "trade_register": "RCCM",
            "trade_register_place": "registered in",
            "description": "Description",
            "quantity": "Quantity",
            "unit_price": "Unit price",
            "discount": "Disc. %",
            "amount": "Amount",
            "total": "Total",
            "page": "Page {n} of {total}",
            "continued": "(continued)",
            "missing_issuer_data": (
                "Missing issuer details: {fields}. An administrator must complete "
                "the company’s tax profile."
            ),
            "field_legal_name": "legal name",
            "field_tax_id": "tax ID (NIF)",
            "field_street_address": "address",
            "field_city": "city",
            "field_country": "country",
            "field_legal_form": "legal form",
            "field_share_capital": "share capital",
            "field_share_capital_zero": "share capital (zero)",
            "field_trade_register_number": "RCCM number",
            "field_trade_register_place": "place of RCCM registration",
            "document_title": "Invoice",
            "series": "Series",
            "delivery_date": "Delivery date",
            "individual_tax_id": "Tax ID or identity document",
            "final_consumer": "Final consumer",
            "missing_customer_data": (
                "Missing customer details: {fields}. Complete them in the party record."
            ),
            "customer_field_tax_id": "tax ID (NIF)",
            "customer_field_address": "address",
            "exchange_rate": "Exchange rate applied",
            "base_equivalent": "Equivalent in {currency}",
        },
        thousands_separator=",",
        decimal_separator=".",
        date_format="%d/%m/%Y",
        countries={
            "GQ": "Equatorial Guinea",
            "CM": "Cameroon",
            "GA": "Gabon",
            "CG": "Republic of the Congo",
            "CF": "Central African Republic",
            "TD": "Chad",
            "ES": "Spain",
            "FR": "France",
        },
    ),
    InvoiceLanguage.ES: LanguageProfile(
        texts={
            "title": "FACTURA",
            "draft_mark": "BORRADOR — sin número, no válido",
            "draft_number": "Sin número (borrador)",
            "viewer_copy": "Copia de consulta \u2014 no válida para el cliente",
            "number": "Número",
            "issue_date": "Fecha de expedición",
            "issue_date_pending": "Se fija al emitir",
            "due_date": "Vencimiento",
            "currency": "Moneda",
            "customer": "Cliente",
            "tax_id": "NIF",
            "legal_form": "Forma jurídica",
            "share_capital": "Capital social",
            "registered_office": "Domicilio social",
            "trade_register": "RCCM",
            "trade_register_place": "inscrita en",
            "description": "Descripción",
            "quantity": "Cantidad",
            "unit_price": "Precio unitario",
            "discount": "Dto. %",
            "amount": "Importe",
            "total": "Total",
            "page": "Página {n} de {total}",
            "continued": "(continuación)",
            "missing_issuer_data": (
                "Faltan datos del emisor: {fields}. Un administrador debe completarlos en "
                "los datos fiscales de la empresa."
            ),
            "field_legal_name": "razón social",
            "field_tax_id": "NIF",
            "field_street_address": "domicilio",
            "field_city": "ciudad",
            "field_country": "país",
            "field_legal_form": "forma jurídica",
            "field_share_capital": "capital social",
            "field_share_capital_zero": "capital social (es 0)",
            "field_trade_register_number": "número RCCM",
            "field_trade_register_place": "lugar de inscripción en el RCCM",
            "document_title": "Factura",
            "series": "Serie",
            "delivery_date": "Fecha de entrega",
            "individual_tax_id": "NIF o documento de identidad",
            "final_consumer": "Consumidor final",
            "missing_customer_data": (
                "Faltan datos del cliente: {fields}. Complétalos en la ficha del tercero."
            ),
            "customer_field_tax_id": "NIF",
            "customer_field_address": "dirección",
            "exchange_rate": "Tipo de cambio aplicado",
            "base_equivalent": "Equivalente en {currency}",
        },
        thousands_separator=".",
        decimal_separator=",",
        date_format="%d/%m/%Y",
        countries={
            "GQ": "Guinea Ecuatorial",
            "CM": "Camerún",
            "GA": "Gabón",
            "CG": "República del Congo",
            "CF": "República Centroafricana",
            "TD": "Chad",
            "ES": "España",
            "FR": "Francia",
        },
    ),
    InvoiceLanguage.FR: LanguageProfile(
        texts={
            "title": "FACTURE",
            "draft_mark": "BROUILLON — sans numéro, non valable",
            "draft_number": "Sans numéro (brouillon)",
            "viewer_copy": "Copie de consultation \u2014 non valable pour le client",
            "number": "Numéro",
            "issue_date": "Date d’émission",
            "issue_date_pending": "Fixée à l’émission",
            "due_date": "Échéance",
            "currency": "Devise",
            "customer": "Client",
            "tax_id": "NIF",
            "legal_form": "Forme juridique",
            "share_capital": "Capital social",
            "registered_office": "Siège social",
            "trade_register": "RCCM",
            "trade_register_place": "immatriculée à",
            "description": "Désignation",
            "quantity": "Quantité",
            "unit_price": "Prix unitaire",
            "discount": "Remise %",
            "amount": "Montant",
            "total": "Total",
            "page": "Page {n} sur {total}",
            "continued": "(suite)",
            "missing_issuer_data": (
                "Données de l’émetteur manquantes : {fields}. Un administrateur doit les "
                "compléter dans les données fiscales de l’entreprise."
            ),
            "field_legal_name": "raison sociale",
            "field_tax_id": "NIF",
            "field_street_address": "adresse",
            "field_city": "ville",
            "field_country": "pays",
            "field_legal_form": "forme juridique",
            "field_share_capital": "capital social",
            "field_share_capital_zero": "capital social (égal à 0)",
            "field_trade_register_number": "numéro RCCM",
            "field_trade_register_place": "lieu d’immatriculation au RCCM",
            "document_title": "Facture",
            "series": "Série",
            "delivery_date": "Date de livraison",
            "individual_tax_id": "NIF ou pièce d’identité",
            "final_consumer": "Consommateur final",
            "missing_customer_data": (
                "Données du client manquantes : {fields}. Complétez-les dans la fiche du tiers."
            ),
            "customer_field_tax_id": "NIF",
            "customer_field_address": "adresse",
            "exchange_rate": "Taux de change appliqué",
            "base_equivalent": "Contre-valeur en {currency}",
        },
        # Espacio fino de no separación (U+202F), la tipografía francesa habitual.
        thousands_separator=" ",
        decimal_separator=",",
        date_format="%d/%m/%Y",
        countries={
            "GQ": "Guinée équatoriale",
            "CM": "Cameroun",
            "GA": "Gabon",
            "CG": "République du Congo",
            "CF": "République centrafricaine",
            "TD": "Tchad",
            "ES": "Espagne",
            "FR": "France",
        },
    ),
}

# Datos del emisor que el PDF debería llevar (FA5.b, FA9: R1, R2; POR VERIFICAR). Si
# falta alguno, cabecera ``X-Issuer-Data-Missing`` (códigos en inglés, los nombres de
# los campos del perfil fiscal) y, SOLO EN EL BORRADOR, aviso visible (decisión del
# usuario: la factura emitida no lleva instrucciones internas). Reglas en
# ``missing_issuer_data``. No impiden emitir (D-076).
ISSUER_PRINT_FIELDS = (
    "legal_name",
    "tax_id",
    "street_address",
    "city",
    "country",
    "legal_form",
    "share_capital",
    "trade_register_number",
    "trade_register_place",
)


# D-143. Solo los perfiles y facturas sin tipo explícito recurren a esta heurística.
# Si la forma está vacía o no se reconoce, se trata como
# sociedad y se avisa de que falta el capital (solo un aviso; no impide emitir).
# Qué emisores deben indicar capital (AUSCGIE art. 17, R1: "sociedades"; el GIE puede
# constituirse sin capital; la sucursal no tiene capital propio): POR VERIFICAR.
NON_COMPANY_LEGAL_FORMS = (
    "EMPRESARIO INDIVIDUAL",
    "EMPRESA INDIVIDUAL",
    "COMERCIANTE INDIVIDUAL",
    "PERSONA FISICA",
    "ENTREPRENEUR INDIVIDUEL",
    "ENTREPRISE INDIVIDUELLE",
    "COMMERCANT",
    "PERSONNE PHYSIQUE",
    "EI",
    "GIE",
    "AGRUPACION DE INTERES ECONOMICO",
    "GROUPEMENT D INTERET ECONOMIQUE",
    "ASOCIACION",
    "ASSOCIATION",
    "ONG",
    "FUNDACION",
    "FONDATION",
    "ADMINISTRACION PUBLICA",
    "ADMINISTRATION PUBLIQUE",
    "SUCURSAL",
    "SUCCURSALE",
)


def _normalized_form(value: str) -> str:
    text = unicodedata.normalize("NFKD", value)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).upper()
    text = text.replace(".", "")  # "G.I.E." -> "GIE", "S.A." -> "SA"
    text = re.sub(r"[^A-Z0-9]+", " ", text)
    return text.strip()


def is_company_legal_form(legal_form: str) -> bool | None:
    """True si la forma jurídica es (o podría ser) de una sociedad; False si es una de
    ``NON_COMPANY_LEGAL_FORMS``; None si está vacía (no se sabe)."""
    form = _normalized_form(clean_text(legal_form))
    if not form:
        return None
    return not any(
        form == known or form.startswith(known + " ") for known in NON_COMPANY_LEGAL_FORMS
    )


def missing_issuer_data(issuer: dict, *, has_profile: bool = True) -> tuple[str, ...]:
    """Códigos de ``ISSUER_PRINT_FIELDS`` que faltan:
    - razón social, NIF, domicilio, ciudad, forma jurídica, número y lugar del RCCM:
      vacíos (R2 pide número y lugar del RCCM a toda persona inscrita);
    - país: vacío o sin perfil fiscal (nadie lo ha indicado; el valor por defecto GQ no
      cuenta);
    - capital social: vacío o 0 en sociedades. Si no hay tipo explícito, se conserva
      el criterio anterior basado en la forma jurídica (POR VERIFICAR)."""

    def blank(name):
        value = issuer.get(name)
        return value is None or not clean_text(value)

    missing = []
    for name in ISSUER_PRINT_FIELDS:
        if name == "country":
            absent = blank(name) or not has_profile
        elif name == "share_capital":
            capital = issuer.get(name)
            kind = issuer.get("issuer_type")
            company = (
                kind == IssuerType.COMPANY
                if kind
                else is_company_legal_form(issuer.get("legal_form") or "") is not False
            )
            absent = company and (capital is None or capital == 0)
        else:
            absent = blank(name)
        if absent:
            missing.append(name)
    return tuple(missing)


# Datos del comprador que la factura debe llevar (P20, P23 del contador local): nombre,
# dirección y NIF. El nombre es obligatorio para emitir (CHECK de la base). En la venta a
# particulares se admite «Consumidor final» o un DIP o pasaporte (P23): una persona
# física sin identificación se imprime como «Consumidor final» y no se avisa de nada.
# Si a un particular le hace falta la dirección: POR VERIFICAR (el contador no lo
# distingue). Como en el emisor, faltar un dato no impide imprimir ni emitir: cabecera
# ``X-Customer-Data-Missing`` y, solo en el borrador, aviso visible.
CUSTOMER_PRINT_FIELDS = ("tax_id", "address")


def is_individual_customer(customer: dict) -> bool:
    """Persona física (``PartyKind.INDIVIDUAL``). Un tipo vacío (datos antiguos) cuenta
    como persona jurídica: así se avisa si falta el NIF."""
    return customer.get("kind") == PartyKind.INDIVIDUAL


def missing_customer_data(customer: dict) -> tuple[str, ...]:
    """Códigos de ``CUSTOMER_PRINT_FIELDS`` que faltan. Persona física: ninguno (se
    admite «Consumidor final»). Persona jurídica: NIF y dirección (calle), si vacíos."""
    if is_individual_customer(customer):
        return ()
    return tuple(name for name in CUSTOMER_PRINT_FIELDS if not clean_text(customer.get(name)))


# ------------------------------------------------------------------- formato


def clean_text(value) -> str:
    """Texto de usuario apto para dibujar: NFC; los controles que separan (saltos de
    línea, tabuladores, separadores de línea y párrafo) pasan a espacio; los demás
    caracteres de control, de formato (marcas bidi, ancho cero) y de relleno invisible se
    quitan. Espacios repetidos se reducen a uno. Los caracteres que la fuente no tiene
    los sustituye después ``pdf_layout``."""
    if value is None:
        return ""
    out = []
    for ch in unicodedata.normalize("NFC", str(value)):
        category = unicodedata.category(ch)
        if ch.isspace() or category in ("Zl", "Zp"):
            out.append(" ")
        elif category in CONTROL_CATEGORIES or is_invisible_filler(ch):
            continue
        else:
            out.append(ch)
    return re.sub(r" {2,}", " ", "".join(out)).strip()


def localize_number(text: str, language: str) -> str:
    """``"-1234567.50"`` -> ``"-1.234.567,50"`` (es) o ``"-1 234 567,50"`` (fr). Trabaja
    sobre el TEXTO del Decimal: nunca float."""
    profile = LANGUAGES[language]
    sign = ""
    if text.startswith("-"):
        sign, text = "-", text[1:]
    integer, _, fraction = text.partition(".")
    groups = []
    while len(integer) > 3:
        groups.insert(0, integer[-3:])
        integer = integer[:-3]
    groups.insert(0, integer)
    result = profile.thousands_separator.join(groups)
    if fraction:
        result += profile.decimal_separator + fraction
    return sign + result


def _plain(value: Decimal) -> str:
    """Decimal sin ceros finales ni exponente ("2", "1500.5")."""
    text = f"{value.normalize():f}"
    return "0" if text in ("-0", "") else text


def money_text(value: Decimal, currency: str, language: str) -> str:
    """Importe con los decimales de la moneda (``format_amount``) en el formato del
    idioma. Si el valor tuviera más decimales (no debería: lo impiden servicio y base),
    se imprime exacto en vez de fallar."""
    try:
        text = format_amount(value, currency)
    except ArithmeticError:
        text = _plain(value)
    return localize_number(text, language)


def number_text(value: Decimal, language: str) -> str:
    return localize_number(_plain(value), language)


def date_text(value: datetime.date | None, language: str) -> str:
    if value is None:
        return ""
    # %Y no rellena con ceros los años < 1000 en Linux (glibc) y sí en Windows: el año se
    # pone a mano con 4 cifras para que el PDF salga igual en cualquier servidor.
    fmt = LANGUAGES[language].date_format.replace("%Y", f"{value.year:04d}")
    return value.strftime(fmt)


def country_text(code: str, language: str) -> str:
    code = clean_text(code)
    return LANGUAGES[language].countries.get(code, code)


SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9\-]")


def pdf_filename(invoice: Invoice) -> str:
    """``FV-2026-000001.pdf`` o ``borrador-<id>.pdf``: solo ASCII seguro."""
    if invoice.status == InvoiceStatus.ISSUED and invoice.number:
        return SAFE_FILENAME_RE.sub("", invoice.number) + ".pdf"
    return f"borrador-{int(invoice.pk)}.pdf"


# ------------------------------------------------------------------- datos


@dataclass(frozen=True)
class PrintLine:
    description: str
    quantity: str
    unit_price: str
    discount: str
    amount: str


@dataclass(frozen=True)
class PrintableInvoice:
    """Todo lo que se dibuja, ya como texto limpio y formateado. ``texts`` son los textos
    fijos del documento (bilingües si la factura lo es: ``document_texts``)."""

    language: str
    texts: dict[str, str]
    is_draft: bool
    number: str
    issue_date: str
    due_date: str
    currency: str
    issuer_name: str
    issuer_lines: tuple[str, ...]  # bloque del emisor bajo la razón social
    customer_lines: tuple[str, ...]  # nombre primero
    lines: tuple[PrintLine, ...]
    total: str
    notices: tuple[str, ...]  # avisos de la primera página (datos que faltan)
    footer: str  # menciones mercantiles del pie (FA9: R1, R2)
    vat_notice: str | None
    document_title: str
    metadata_date: datetime.date
    author: str
    missing_issuer_data: tuple[str, ...]  # códigos de ``ISSUER_PRINT_FIELDS``
    # Copia del lector (sin la calle del cliente, D-079): marca en cada página.
    viewer_copy: bool = False
    # Serie (P20): "FV-2026" en una emitida; vacía en el borrador.
    series: str = ""
    # Fecha de entrega (P30): vacía si la factura no la tiene (no se dibuja).
    delivery_date: str = ""
    missing_customer_data: tuple[str, ...] = ()  # códigos de ``CUSTOMER_PRINT_FIELDS``
    # Bajo el total: equivalente en FCFA y tipo de cambio de una factura en otra moneda
    # (P32; ``conversion_lines``, vacío hasta la multimoneda) y menciones legales
    # (exención o IVA al 0 %, P38; ``legal_mentions``, vacío: POR VERIFICAR).
    conversion_lines: tuple[str, ...] = ()
    legal_mentions: tuple[str, ...] = ()


@dataclass(frozen=True)
class InvoicePdf:
    filename: str
    content: bytes
    missing_issuer_data: tuple[str, ...]
    missing_customer_data: tuple[str, ...] = ()


def _issuer_values(invoice: Invoice, company: Company) -> tuple[dict, bool]:
    """Datos del emisor: la copia fija en una factura emitida; el perfil fiscal actual en
    un borrador (vista previa). Segundo valor: ¿hay perfil fiscal? (siempre en una
    emitida)."""
    if invoice.status == InvoiceStatus.ISSUED:
        return {
            "issuer_type": invoice.issuer_type,
            **{
                name: getattr(invoice, f"issuer_{name}")
                for name in (*ISSUER_PRINT_FIELDS, "region")
            },
        }, True
    profile = CompanyFiscalProfile.objects.first()
    return profile_values(company, profile), profile is not None


def _customer_values(invoice: Invoice) -> dict:
    if invoice.status == InvoiceStatus.ISSUED:
        return {
            "name": invoice.customer_name,
            "tax_id": invoice.customer_tax_id,
            "address": invoice.customer_address,
            "city": invoice.customer_city,
            "country": invoice.customer_country,
            "kind": invoice.customer_kind,
        }
    party = invoice.customer
    return {
        "name": party.name,
        "tax_id": party.tax_id,
        "address": party.address,
        "city": party.city,
        "country": party.country,
        "kind": party.kind,
    }


def _join(*parts: str, sep: str = ", ") -> str:
    return sep.join(p for p in parts if p)


def invoice_series(number: str | None) -> str:
    """Serie de un número de factura: lo que va antes del último guion
    (``FV-2026-000001`` -> ``FV-2026``). Si la factura llega a tener un campo de serie
    propio (series por establecimiento o de notas de crédito, P29), usar ese campo."""
    if not number or "-" not in number:
        return ""
    return number.rpartition("-")[0]


def conversion_lines(invoice: Invoice, company: Company) -> tuple[str, ...]:
    """Equivalente del total en la moneda base (FCFA) y tipo de cambio aplicado, obligatorios
    en las facturas en EUR o USD (P32). HOY VACÍO: la factura solo admite XAF (CHECK
    ``invoice_currency_xaf``) y no guarda tipo de cambio; llega con la multimoneda (8b).
    El dibujo ya los imprime bajo el total si esta función devuelve líneas (textos
    ``base_equivalent`` y ``exchange_rate`` del catálogo)."""
    return ()


def legal_mentions(invoice: Invoice) -> tuple[str, ...]:
    """Menciones legales impresas bajo el total. Hueco para las facturas exentas o al
    0 % de IVA, que deben citar el artículo que lo ampara (P38). El artículo está POR
    VERIFICAR y el IVA llega en la función 7: hoy no devuelve nada. NO escribir aquí
    ningún artículo sin confirmarlo con un contador local; la mención deberá salir de
    la configuración (tipo de IVA o exención), no de un texto fijo en el código."""
    return ()


def _missing_notice(language: str, key: str, labels: list[str]) -> str:
    """Aviso de datos que faltan, en cada idioma del documento con sus propios nombres de
    campo (``labels``: claves del catálogo)."""
    return bilingual(
        LANGUAGES[lang]
        .texts[key]
        .format(fields=", ".join(LANGUAGES[lang].texts[label] for label in labels))
        for lang in document_languages(language)
    )


def printable_invoice(
    invoice: Invoice, *, show_customer_street: bool, viewer_copy: bool = False
) -> PrintableInvoice:
    """Datos de ``invoice`` listos para dibujar (sin consultar al usuario ni la hora)."""
    language = invoice.language
    t = document_texts(language)
    # Formato de números, fechas y países: el del idioma principal (español).
    fmt = primary_language(language)
    currency = invoice.currency
    is_draft = invoice.status != InvoiceStatus.ISSUED
    company = Company.objects.get(pk=invoice.company_id)

    issuer, has_profile = _issuer_values(invoice, company)
    missing = missing_issuer_data(issuer, has_profile=has_profile)
    name = clean_text(issuer["legal_name"])
    legal_form = clean_text(issuer["legal_form"])
    # Capital social en la moneda BASE de la empresa (en la que se guarda), no en la de
    # la factura (hoy coinciden: solo XAF; con la multimoneda, 8b, podrán no coincidir).
    base_currency = company.base_currency
    capital = (
        ""
        if issuer["share_capital"] is None
        else (
            f"{money_text(issuer['share_capital'], base_currency, fmt)} "
            f"{currency_text(base_currency)}"
        )
    )
    office = _join(
        clean_text(issuer["street_address"]),
        clean_text(issuer["city"]),
        clean_text(issuer["region"]),
        country_text(issuer["country"] or "", fmt),
    )
    tax_id = clean_text(issuer["tax_id"])
    register = clean_text(issuer["trade_register_number"])
    register_place = clean_text(issuer["trade_register_place"])
    register_text = ""
    if register or register_place:
        register_text = f"{t['trade_register']} {register}".strip()
        if register_place:
            register_text += f" ({t['trade_register_place']} {register_place})"

    issuer_lines = tuple(
        line
        for line in (
            _join(
                f"{t['legal_form']}: {legal_form}" if legal_form else "",
                f"{t['share_capital']}: {capital}" if capital else "",
                sep=" · ",
            ),
            f"{t['registered_office']}: {office}" if office else "",
            f"{t['tax_id']}: {tax_id}" if tax_id else "",
            register_text,
        )
        if line
    )
    # Pie: menciones mercantiles (R1: denominación, forma, capital, domicilio social y
    # RCCM; R2: número y lugar de inscripción). POR VERIFICAR.
    footer = _join(
        name,
        legal_form,
        f"{t['share_capital']} {capital}" if capital else "",
        f"{t['registered_office']}: {office}" if office else "",
        register_text,
        f"{t['tax_id']} {tax_id}" if tax_id else "",
        sep=" — ",
    )

    customer = _customer_values(invoice)
    missing_customer = missing_customer_data(customer)
    if not show_customer_street:
        # La copia sin calle (lector, D-079) tampoco revela si el cliente tiene dirección.
        missing_customer = tuple(code for code in missing_customer if code != "address")
    customer_tax_id = clean_text(customer["tax_id"])
    if is_individual_customer(customer):
        # P23: particular con DIP o pasaporte, o «Consumidor final» si no se identifica.
        customer_id_line = (
            f"{t['individual_tax_id']}: {customer_tax_id}"
            if customer_tax_id
            else t["final_consumer"]
        )
    else:
        customer_id_line = f"{t['tax_id']}: {customer_tax_id}" if customer_tax_id else ""
    customer_lines = tuple(
        line
        for line in (
            clean_text(customer["name"]),
            clean_text(customer["address"]) if show_customer_street else "",
            _join(clean_text(customer["city"]), country_text(customer["country"], fmt)),
            customer_id_line,
        )
        if line
    )

    lines = tuple(
        PrintLine(
            description=clean_text(line.description),
            quantity=number_text(line.quantity, fmt),
            unit_price=number_text(line.unit_price, fmt),
            discount="" if line.discount_percent == 0 else number_text(line.discount_percent, fmt),
            amount=money_text(line.amount, currency, fmt),
        )
        for line in sorted(invoice.lines.all(), key=lambda line: line.line_no)
    )

    # Avisos de datos que faltan: solo en el borrador (decisión del usuario).
    notices: tuple[str, ...] = ()
    if is_draft:
        if missing:
            notices += (
                _missing_notice(
                    language,
                    "missing_issuer_data",
                    [
                        "field_share_capital_zero"
                        if field == "share_capital" and issuer["share_capital"] is not None
                        else f"field_{field}"
                        for field in missing
                    ],
                ),
            )
        if missing_customer:
            notices += (
                _missing_notice(
                    language,
                    "missing_customer_data",
                    [f"customer_field_{field}" for field in missing_customer],
                ),
            )

    number = invoice.number if not is_draft else t["draft_number"]
    # Fecha de los metadatos del PDF (determinista): la de expedición; en un borrador sin
    # ella, la fecha de creación en la zona de la aplicación.
    metadata_date = (
        invoice.issue_date or invoice.created_at.astimezone(ZoneInfo(settings.TIME_ZONE)).date()
    )
    return PrintableInvoice(
        language=language,
        texts=t,
        is_draft=is_draft,
        number=number,
        issue_date=(
            date_text(invoice.issue_date, fmt) if invoice.issue_date else t["issue_date_pending"]
        ),
        due_date=date_text(invoice.due_date, fmt),
        currency=currency,
        issuer_name=name,
        issuer_lines=issuer_lines,
        customer_lines=customer_lines,
        lines=lines,
        total=money_text(invoice.total, currency, fmt),
        notices=notices,
        footer=footer,
        vat_notice=vat_notice(language),
        document_title=f"{t['document_title']} {number}",
        metadata_date=metadata_date,
        author=name,
        missing_issuer_data=missing,
        viewer_copy=viewer_copy,
        series="" if is_draft else invoice_series(invoice.number),
        # P30: fecha de entrega o de fin del servicio; vacía no se dibuja.
        delivery_date=date_text(invoice.delivery_date, fmt),
        missing_customer_data=missing_customer,
        conversion_lines=conversion_lines(invoice, company),
        legal_mentions=legal_mentions(invoice),
    )


def invoice_pdf(invoice: Invoice, *, user: User) -> InvoicePdf:
    """PDF de una factura de venta de la empresa activa (emitida o vista previa de un
    borrador). Mismos roles que para ver la factura; el lector no ve la calle del
    cliente (D-079)."""
    from .pdf_layout import render_invoice_pdf

    membership = require_company_role(user, permissions.READ_ROLES)
    if not isinstance(invoice, Invoice) or invoice.company_id != require_current_company_id():
        raise InvoicingError("La factura no existe en esta empresa.")
    full_copy = membership.role in permissions.VIEW_CUSTOMER_ADDRESS_ROLES
    data = printable_invoice(invoice, show_customer_street=full_copy, viewer_copy=not full_copy)
    return InvoicePdf(
        filename=pdf_filename(invoice),
        content=render_invoice_pdf(data),
        missing_issuer_data=data.missing_issuer_data,
        missing_customer_data=data.missing_customer_data,
    )
