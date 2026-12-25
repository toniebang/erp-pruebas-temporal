"""Estructura del balance y de la cuenta de resultados del SYSCOHADA (sistema normal).

Solo datos: qué líneas tiene cada estado, en qué orden, cómo se llaman y qué cuentas
entran en cada una. El cálculo está en ``apps.accounting.statements``.

Fuente: SYSCOHADA revisado (2017), modelos de las p. 981, 982 y 986 y tabla de cuentas de
las p. 1049 y 1050 (``docs/normativa/estados-financieros-syscohada.md``). Los nombres en
francés son los del modelo; español e inglés son traducción nuestra (POR VERIFICAR).

Una cuenta va a la línea de su prefijo MÁS LARGO: así «24 salvo 245» se escribe con dos
entradas, ``24`` y ``245``. ``None`` marca un prefijo sin línea aunque su grupo la tenga.
"""

from __future__ import annotations

from dataclasses import dataclass

LINE = "line"
GROUP = "group"  # suma de las líneas que la siguen (AD, AI, AQ, BG)
TOTAL = "total"
GRAND_TOTAL = "grand_total"


@dataclass(frozen=True)
class Row:
    ref: str
    kind: str
    es: str
    fr: str
    en: str
    adds: tuple[str, ...] = ()  # líneas que suma, si no es LINE
    sign: str = ""  # cuenta de resultados: «+», «-» o «-/+», como en el modelo

    def label(self, language: str) -> str:
        return {"es": self.es, "fr": self.fr, "en": self.en}[language]


ASSETS = (
    Row(
        "AD",
        GROUP,
        "Inmovilizaciones intangibles",
        "Immobilisations incorporelles",
        "Intangible assets",
        ("AE", "AF", "AG", "AH"),
    ),
    Row(
        "AE",
        LINE,
        "Gastos de desarrollo y prospección",
        "Frais de développement et de prospection",
        "Development and exploration costs",
    ),
    Row(
        "AF",
        LINE,
        "Patentes, licencias, programas y derechos similares",
        "Brevets, licences, logiciels et droits similaires",
        "Patents, licences, software and similar rights",
    ),
    Row(
        "AG",
        LINE,
        "Fondo de comercio y derecho de arrendamiento",
        "Fonds commercial et droit au bail",
        "Goodwill and leasehold rights",
    ),
    Row(
        "AH",
        LINE,
        "Otras inmovilizaciones intangibles",
        "Autres immobilisations incorporelles",
        "Other intangible assets",
    ),
    Row(
        "AI",
        GROUP,
        "Inmovilizaciones materiales",
        "Immobilisations corporelles",
        "Property, plant and equipment",
        ("AJ", "AK", "AL", "AM", "AN"),
    ),
    Row("AJ", LINE, "Terrenos", "Terrains", "Land"),
    Row("AK", LINE, "Edificios", "Bâtiments", "Buildings"),
    Row(
        "AL",
        LINE,
        "Acondicionamientos e instalaciones",
        "Aménagements, agencements et installations",
        "Fixtures, fittings and installations",
    ),
    Row(
        "AM",
        LINE,
        "Material, mobiliario y activos biológicos",
        "Matériel, mobilier et actifs biologiques",
        "Equipment, furniture and biological assets",
    ),
    Row("AN", LINE, "Material de transporte", "Matériel de transport", "Vehicles"),
    Row(
        "AP",
        LINE,
        "Anticipos sobre inmovilizaciones",
        "Avances et acomptes versés sur immobilisations",
        "Advances paid on fixed assets",
    ),
    Row(
        "AQ",
        GROUP,
        "Inmovilizaciones financieras",
        "Immobilisations financières",
        "Financial fixed assets",
        ("AR", "AS"),
    ),
    Row("AR", LINE, "Títulos de participación", "Titres de participation", "Equity investments"),
    Row(
        "AS",
        LINE,
        "Otras inmovilizaciones financieras",
        "Autres immobilisations financières",
        "Other financial fixed assets",
    ),
    Row(
        "AZ",
        TOTAL,
        "Total activo inmovilizado",
        "Total actif immobilisé",
        "Total fixed assets",
        ("AD", "AI", "AP", "AQ"),
    ),
    Row(
        "BA",
        LINE,
        "Activo circulante HAO",
        "Actif circulant HAO",
        "Non-ordinary (HAO) current assets",
    ),
    Row(
        "BB",
        LINE,
        "Existencias y producción en curso",
        "Stocks et encours",
        "Inventories and work in progress",
    ),
    Row(
        "BG",
        GROUP,
        "Créditos y asimilados",
        "Créances et emplois assimilés",
        "Receivables and similar items",
        ("BH", "BI", "BJ"),
    ),
    Row(
        "BH",
        LINE,
        "Anticipos a proveedores",
        "Fournisseurs, avances versées",
        "Advances paid to suppliers",
    ),
    Row("BI", LINE, "Clientes", "Clients", "Trade receivables"),
    Row("BJ", LINE, "Otros créditos", "Autres créances", "Other receivables"),
    Row(
        "BK",
        TOTAL,
        "Total activo circulante",
        "Total actif circulant",
        "Total current assets",
        ("BA", "BB", "BG"),
    ),
    Row(
        "BQ",
        LINE,
        "Títulos de inversión a corto plazo",
        "Titres de placement",
        "Short-term investments",
    ),
    Row("BR", LINE, "Valores por cobrar", "Valeurs à encaisser", "Items for collection"),
    Row(
        "BS",
        LINE,
        "Bancos, caja y asimilados",
        "Banques, chèques postaux, caisse et assimilés",
        "Banks, cash and similar items",
    ),
    Row(
        "BT",
        TOTAL,
        "Total tesorería de activo",
        "Total trésorerie-actif",
        "Total cash assets",
        ("BQ", "BR", "BS"),
    ),
    Row(
        "BU",
        LINE,
        "Diferencias de conversión, activo",
        "Écart de conversion-Actif",
        "Translation differences, assets",
    ),
    Row(
        "BZ",
        GRAND_TOTAL,
        "Total activo",
        "Total général actif",
        "Total assets",
        ("AZ", "BK", "BT", "BU"),
    ),
)

LIABILITIES = (
    Row("CA", LINE, "Capital", "Capital", "Share capital"),
    Row(
        "CB",
        LINE,
        "Capital suscrito no exigido",
        "Apporteurs, capital non appelé",
        "Uncalled share capital",
    ),
    Row(
        "CD",
        LINE,
        "Primas ligadas al capital",
        "Primes liées au capital social",
        "Share premium",
    ),
    Row(
        "CE",
        LINE,
        "Diferencias de revalorización",
        "Écarts de réévaluation",
        "Revaluation surplus",
    ),
    Row(
        "CF",
        LINE,
        "Reservas no disponibles",
        "Réserves indisponibles",
        "Restricted reserves",
    ),
    Row("CG", LINE, "Reservas libres", "Réserves libres", "Free reserves"),
    Row(
        "CH",
        LINE,
        "Resultados anteriores pendientes de aplicación",
        "Report à nouveau",
        "Retained earnings brought forward",
    ),
    Row(
        "CJ",
        LINE,
        "Resultado neto del ejercicio",
        "Résultat net de l'exercice",
        "Net result for the year",
    ),
    Row(
        "CL",
        LINE,
        "Subvenciones de inversión",
        "Subventions d'investissement",
        "Investment grants",
    ),
    Row(
        "CM",
        LINE,
        "Provisiones reglamentadas",
        "Provisions réglementées",
        "Regulated provisions",
    ),
    Row(
        "CP",
        TOTAL,
        "Total fondos propios y asimilados",
        "Total capitaux propres et ressources assimilées",
        "Total equity and similar resources",
        ("CA", "CB", "CD", "CE", "CF", "CG", "CH", "CJ", "CL", "CM"),
    ),
    Row(
        "DA",
        LINE,
        "Préstamos y deudas financieras diversas",
        "Emprunts et dettes financières diverses",
        "Loans and other financial liabilities",
    ),
    Row(
        "DB",
        LINE,
        "Deudas por arrendamiento financiero",
        "Dettes de location-acquisition",
        "Finance lease liabilities",
    ),
    Row(
        "DC",
        LINE,
        "Provisiones para riesgos y gastos",
        "Provisions pour risques et charges",
        "Provisions for risks and charges",
    ),
    Row(
        "DD",
        TOTAL,
        "Total deudas financieras y asimiladas",
        "Total dettes financières et ressources assimilées",
        "Total financial liabilities and similar resources",
        ("DA", "DB", "DC"),
    ),
    Row(
        "DF",
        TOTAL,
        "Total recursos estables",
        "Total ressources stables",
        "Total long-term resources",
        ("CP", "DD"),
    ),
    Row(
        "DH",
        LINE,
        "Deudas circulantes HAO",
        "Dettes circulantes HAO",
        "Non-ordinary (HAO) current liabilities",
    ),
    Row(
        "DI",
        LINE,
        "Anticipos de clientes",
        "Clients, avances reçues",
        "Advances received from customers",
    ),
    Row(
        "DJ",
        LINE,
        "Proveedores de explotación",
        "Fournisseurs d'exploitation",
        "Trade payables",
    ),
    Row(
        "DK",
        LINE,
        "Deudas fiscales y sociales",
        "Dettes fiscales et sociales",
        "Tax and social liabilities",
    ),
    Row("DM", LINE, "Otras deudas", "Autres dettes", "Other liabilities"),
    Row(
        "DN",
        LINE,
        "Provisiones para riesgos a corto plazo",
        "Provisions pour risques à court terme",
        "Short-term provisions for risks",
    ),
    Row(
        "DP",
        TOTAL,
        "Total pasivo circulante",
        "Total passif circulant",
        "Total current liabilities",
        ("DH", "DI", "DJ", "DK", "DM", "DN"),
    ),
    Row(
        "DQ",
        LINE,
        "Bancos, créditos de descuento",
        "Banques, crédits d'escompte",
        "Banks, discounting facilities",
    ),
    Row(
        "DR",
        LINE,
        "Bancos, entidades financieras y créditos de tesorería",
        "Banques, établissements financiers et crédits de trésorerie",
        "Banks, financial institutions and short-term credit",
    ),
    Row(
        "DT",
        TOTAL,
        "Total tesorería de pasivo",
        "Total trésorerie-passif",
        "Total cash liabilities",
        ("DQ", "DR"),
    ),
    Row(
        "DV",
        LINE,
        "Diferencias de conversión, pasivo",
        "Écart de conversion-Passif",
        "Translation differences, liabilities",
    ),
    Row(
        "DZ",
        GRAND_TOTAL,
        "Total pasivo",
        "Total général passif",
        "Total equity and liabilities",
        ("DF", "DP", "DT", "DV"),
    ),
)

INCOME = (
    Row(
        "TA",
        LINE,
        "Ventas de mercancías",
        "Ventes de marchandises",
        "Sales of goods for resale",
        sign="+",
    ),
    Row(
        "RA",
        LINE,
        "Compras de mercancías",
        "Achats de marchandises",
        "Purchases of goods for resale",
        sign="-",
    ),
    Row(
        "RB",
        LINE,
        "Variación de existencias de mercancías",
        "Variation de stocks de marchandises",
        "Change in inventories of goods for resale",
        sign="-/+",
    ),
    Row(
        "XA",
        TOTAL,
        "Margen comercial",
        "Marge commerciale",
        "Trading margin",
        ("TA", "RA", "RB"),
    ),
    Row(
        "TB",
        LINE,
        "Ventas de productos fabricados",
        "Ventes de produits fabriqués",
        "Sales of manufactured products",
        sign="+",
    ),
    Row(
        "TC",
        LINE,
        "Trabajos y servicios vendidos",
        "Travaux, services vendus",
        "Work and services sold",
        sign="+",
    ),
    Row("TD", LINE, "Ingresos accesorios", "Produits accessoires", "Ancillary income", sign="+"),
    Row(
        "XB",
        TOTAL,
        "Volumen de negocio",
        "Chiffre d'affaires",
        "Turnover",
        ("TA", "TB", "TC", "TD"),
    ),
    Row(
        "TE",
        LINE,
        "Variación de la producción almacenada",
        "Production stockée (ou déstockage)",
        "Change in inventories of own production",
        sign="-/+",
    ),
    Row(
        "TF",
        LINE,
        "Producción inmovilizada",
        "Production immobilisée",
        "Own work capitalised",
        sign="+",
    ),
    Row(
        "TG",
        LINE,
        "Subvenciones de explotación",
        "Subventions d'exploitation",
        "Operating grants",
        sign="+",
    ),
    Row("TH", LINE, "Otros ingresos", "Autres produits", "Other income", sign="+"),
    Row(
        "TI",
        LINE,
        "Transferencias de gastos de explotación",
        "Transferts de charges d'exploitation",
        "Operating expense transfers",
        sign="+",
    ),
    Row(
        "RC",
        LINE,
        "Compras de materias primas y suministros",
        "Achats de matières premières et fournitures liées",
        "Purchases of raw materials and supplies",
        sign="-",
    ),
    Row(
        "RD",
        LINE,
        "Variación de existencias de materias primas y suministros",
        "Variation de stocks de matières premières et fournitures liées",
        "Change in inventories of raw materials and supplies",
        sign="-/+",
    ),
    Row("RE", LINE, "Otras compras", "Autres achats", "Other purchases", sign="-"),
    Row(
        "RF",
        LINE,
        "Variación de existencias de otros aprovisionamientos",
        "Variation de stocks d'autres approvisionnements",
        "Change in inventories of other supplies",
        sign="-/+",
    ),
    Row("RG", LINE, "Transportes", "Transports", "Transport", sign="-"),
    Row("RH", LINE, "Servicios exteriores", "Services extérieurs", "External services", sign="-"),
    Row("RI", LINE, "Impuestos y tasas", "Impôts et taxes", "Taxes and duties", sign="-"),
    Row("RJ", LINE, "Otros gastos", "Autres charges", "Other expenses", sign="-"),
    Row(
        "XC",
        TOTAL,
        "Valor añadido",
        "Valeur ajoutée",
        "Value added",
        (
            *("XB", "RA", "RB", "TE", "TF", "TG", "TH", "TI"),
            *("RC", "RD", "RE", "RF", "RG", "RH", "RI", "RJ"),
        ),
    ),
    Row("RK", LINE, "Gastos de personal", "Charges de personnel", "Personnel expenses", sign="-"),
    Row(
        "XD",
        TOTAL,
        "Excedente bruto de explotación",
        "Excédent brut d'exploitation",
        "Gross operating surplus",
        ("XC", "RK"),
    ),
    Row(
        "TJ",
        LINE,
        "Reversiones de amortizaciones, provisiones y deterioros",
        "Reprises d'amortissements, provisions et dépréciations",
        "Reversals of depreciation, provisions and impairment",
        sign="+",
    ),
    Row(
        "RL",
        LINE,
        "Dotaciones a amortizaciones, provisiones y deterioros",
        "Dotations aux amortissements, aux provisions et dépréciations",
        "Depreciation, provisions and impairment charges",
        sign="-",
    ),
    Row(
        "XE",
        TOTAL,
        "Resultado de explotación",
        "Résultat d'exploitation",
        "Operating result",
        ("XD", "TJ", "RL"),
    ),
    Row(
        "TK",
        LINE,
        "Ingresos financieros y asimilados",
        "Revenus financiers et assimilés",
        "Financial and similar income",
        sign="+",
    ),
    Row(
        "TL",
        LINE,
        "Reversiones de provisiones y deterioros financieros",
        "Reprises de provisions et dépréciations financières",
        "Reversals of financial provisions and impairment",
        sign="+",
    ),
    Row(
        "TM",
        LINE,
        "Transferencias de gastos financieros",
        "Transferts de charges financières",
        "Financial expense transfers",
        sign="+",
    ),
    Row(
        "RM",
        LINE,
        "Gastos financieros y asimilados",
        "Frais financiers et charges assimilées",
        "Financial and similar expenses",
        sign="-",
    ),
    Row(
        "RN",
        LINE,
        "Dotaciones a provisiones y deterioros financieros",
        "Dotations aux provisions et aux dépréciations financières",
        "Financial provisions and impairment charges",
        sign="-",
    ),
    Row(
        "XF",
        TOTAL,
        "Resultado financiero",
        "Résultat financier",
        "Financial result",
        ("TK", "TL", "TM", "RM", "RN"),
    ),
    Row(
        "XG",
        TOTAL,
        "Resultado de las actividades ordinarias",
        "Résultat des activités ordinaires",
        "Result from ordinary activities",
        ("XE", "XF"),
    ),
    Row(
        "TN",
        LINE,
        "Ingresos por venta de inmovilizado",
        "Produits des cessions d'immobilisations",
        "Proceeds from disposal of fixed assets",
        sign="+",
    ),
    Row(
        "TO",
        LINE,
        "Otros ingresos HAO",
        "Autres produits HAO",
        "Other non-ordinary (HAO) income",
        sign="+",
    ),
    Row(
        "RO",
        LINE,
        "Valor contable del inmovilizado vendido",
        "Valeurs comptables des cessions d'immobilisations",
        "Carrying amount of fixed assets sold",
        sign="-",
    ),
    Row(
        "RP",
        LINE,
        "Otros gastos HAO",
        "Autres charges HAO",
        "Other non-ordinary (HAO) expenses",
        sign="-",
    ),
    Row(
        "XH",
        TOTAL,
        "Resultado fuera de las actividades ordinarias",
        "Résultat hors activités ordinaires",
        "Result from non-ordinary activities",
        ("TN", "TO", "RO", "RP"),
    ),
    Row(
        "RQ",
        LINE,
        "Participación de los trabajadores",
        "Participation des travailleurs",
        "Employee profit sharing",
        sign="-",
    ),
    Row(
        "RS",
        LINE,
        "Impuestos sobre el resultado",
        "Impôts sur le résultat",
        "Income taxes",
        sign="-",
    ),
    Row(
        "XI",
        GRAND_TOTAL,
        "Resultado neto",
        "Résultat net",
        "Net result",
        ("XG", "XH", "RQ", "RS"),
    ),
)

# Modelo de la p. 997. Los pagos van en negativo. Cálculo: ``apps.accounting.cash_flow``.
CASH_FLOWS = (
    Row(
        "ZA",
        TOTAL,
        "Tesorería neta al empezar el ejercicio",
        "Trésorerie nette au 1er janvier",
        "Net cash at the start of the year",
    ),
    Row(
        "FA",
        LINE,
        "Capacidad de autofinanciación global",
        "Capacité d'autofinancement globale (CAFG)",
        "Cash flow from operations before working capital",
    ),
    Row(
        "FB",
        LINE,
        "Variación del activo circulante HAO",
        "Variation de l'actif circulant HAO",
        "Change in non-ordinary (HAO) current assets",
    ),
    Row("FC", LINE, "Variación de existencias", "Variation des stocks", "Change in inventories"),
    Row("FD", LINE, "Variación de créditos", "Variation des créances", "Change in receivables"),
    Row(
        "FE",
        LINE,
        "Variación del pasivo circulante",
        "Variation du passif circulant",
        "Change in current liabilities",
    ),
    Row(
        "ZB",
        TOTAL,
        "Flujo de las actividades operativas",
        "Flux de trésorerie provenant des activités opérationnelles",
        "Cash flow from operating activities",
        (
            "FA",
            "FB",
            "FC",
            "FD",
            "FE",
        ),
    ),
    Row(
        "FF",
        LINE,
        "Pagos por compra de inmovilizado intangible",
        "Décaissements liés aux acquisitions d'immobilisations incorporelles",
        "Payments for intangible assets",
    ),
    Row(
        "FG",
        LINE,
        "Pagos por compra de inmovilizado material",
        "Décaissements liés aux acquisitions d'immobilisations corporelles",
        "Payments for property, plant and equipment",
    ),
    Row(
        "FH",
        LINE,
        "Pagos por compra de inmovilizado financiero",
        "Décaissements liés aux acquisitions d'immobilisations financières",
        "Payments for financial fixed assets",
    ),
    Row(
        "FI",
        LINE,
        "Cobros por venta de inmovilizado intangible y material",
        "Encaissements liés aux cessions d'immobilisations incorporelles et corporelles",
        "Proceeds from sale of intangible and tangible assets",
    ),
    Row(
        "FJ",
        LINE,
        "Cobros por venta de inmovilizado financiero",
        "Encaissements liés aux cessions d'immobilisations financières",
        "Proceeds from financial fixed assets",
    ),
    Row(
        "ZC",
        TOTAL,
        "Flujo de las actividades de inversión",
        "Flux de trésorerie provenant des activités d'investissement",
        "Cash flow from investing activities",
        (
            "FF",
            "FG",
            "FH",
            "FI",
            "FJ",
        ),
    ),
    Row(
        "FK",
        LINE,
        "Ampliaciones de capital con aportaciones nuevas",
        "Augmentations de capital par apports nouveaux",
        "Capital increases from new contributions",
    ),
    Row(
        "FL",
        LINE,
        "Subvenciones de inversión cobradas",
        "Subventions d'investissement reçues",
        "Investment grants received",
    ),
    Row(
        "FM", LINE, "Retiradas de capital", "Prélèvements sur le capital", "Withdrawals of capital"
    ),
    Row("FN", LINE, "Dividendos pagados", "Dividendes versés", "Dividends paid"),
    Row(
        "ZD",
        TOTAL,
        "Flujo de los fondos propios",
        "Flux de trésorerie provenant des capitaux propres",
        "Cash flow from equity",
        (
            "FK",
            "FL",
            "FM",
            "FN",
        ),
    ),
    Row("FO", LINE, "Préstamos recibidos", "Emprunts", "Loans received"),
    Row(
        "FP",
        LINE,
        "Otras deudas financieras recibidas",
        "Autres dettes financières",
        "Other financial liabilities received",
    ),
    Row(
        "FQ",
        LINE,
        "Devoluciones de préstamos y otras deudas financieras",
        "Remboursements des emprunts et autres dettes financières",
        "Repayments of loans and other financial liabilities",
    ),
    Row(
        "ZE",
        TOTAL,
        "Flujo de la financiación ajena",
        "Flux de trésorerie provenant des capitaux étrangers",
        "Cash flow from borrowings",
        (
            "FO",
            "FP",
            "FQ",
        ),
    ),
    Row(
        "ZF",
        TOTAL,
        "Flujo de las actividades de financiación",
        "Flux de trésorerie provenant des activités de financement",
        "Cash flow from financing activities",
        (
            "ZD",
            "ZE",
        ),
    ),
    Row(
        "ZG",
        TOTAL,
        "Variación de la tesorería neta",
        "Variation de la trésorerie nette de la période",
        "Net change in cash",
        (
            "ZB",
            "ZC",
            "ZF",
        ),
    ),
    Row(
        "ZH",
        GRAND_TOTAL,
        "Tesorería neta al cierre del ejercicio",
        "Trésorerie nette au 31 décembre",
        "Net cash at the end of the year",
        (
            "ZA",
            "ZG",
        ),
    ),
)


def _by_prefix(table: dict[str | None, str]) -> dict[str, str | None]:
    return {prefix: ref for ref, prefixes in table.items() for prefix in prefixes.split()}


# Activo, columna «Bruto». 2394, 2395 y 2398 no figuran en la tabla del libro (p. 1049),
# que solo cita 2391 a 2393, pero son instalaciones en curso: van con las otras de su
# clase (deducido, POR VERIFICAR).
GROSS = _by_prefix(
    {
        "AE": "211 2181 2191",
        "AF": "212 213 214 2193",
        "AG": "215 216",
        "AH": "217 218 2198",
        "AJ": "22",
        "AK": "231 232 233 237 2391",
        "AL": "234 235 238 2392 2393 2394 2395 2398",
        "AM": "24",
        "AN": "245 2495",
        "AP": "251 252",
        "AR": "26",
        "AS": "27",
        "BA": "485 488",
        "BB": "31 32 33 34 35 36 37 38",
        "BH": "409",
        "BI": "41",
        "BQ": "50",
        "BR": "51",
        "BU": "478",
    }
)

# Activo, columna «Amortización y deterioro» (saldo acreedor, resta).
CONTRA = _by_prefix(
    {
        "AE": "2811 2911",
        "AF": "2812 2813 2814 2912 2913 2914",
        "AG": "2815 2816 2915 2916",
        "AH": "2817 2818 2917 2918 2919",
        "AJ": "282 292",
        "AK": "2831 2832 2833 2837 2931 2932 2933 2937",
        "AL": "2834 2835 2838 2934 2935 2938 2939",
        "AM": "284 294",
        "AN": "2845 2945",
        "AP": "2951 2952",
        "AR": "296",
        "AS": "297",
        "BA": "498",
        "BB": "39",
        "BH": "490",
        "BI": "491",
        "BJ": "492 493 494 495 496 497",
        "BQ": "590",
        "BR": "591",
        "BS": "592 593 594",
    }
)

# Deterioros que la tabla reparte entre varias líneas («p», en parte): cuenta -> prefijo
# de los bienes a los que corresponde. La línea sale de esos bienes; si están en más de
# una, se usa la de ``CONTRA`` y el informe lo avisa.
SHARED_CONTRA = {"2818": "218", "2918": "218", "2919": "219", "2939": "239", "2949": "249"}

# Pasivo. La 13 y las clases 6 a 8 (CH y CJ) se calculan aparte.
CREDIT = _by_prefix(
    {
        "CA": "101 102 103 104",
        "CB": "109",
        "CD": "105",
        "CE": "106",
        "CF": "111 112 113",
        "CG": "118",
        "CH": "12",
        "CL": "14",
        "CM": "15",
        "DA": "16 181 182 183 184",
        "DB": "17",
        "DC": "19",
        "DH": "481 482 484 4998",
        "DI": "419",
        "DJ": "40",
        "DN": "499 599",
        "DQ": "564 565",
        "DV": "479",
    }
)

# Cuentas que van al activo o al pasivo según su saldo, sin compensarse entre ellas.
# La 475 (transitoria) no está en ninguna línea: ``None``.
DEBIT_SIDE = _by_prefix(
    {"BJ": "185 42 43 44 45 46 47", "BS": "52 53 54 55 57 581 582", None: "475"}
)
CREDIT_SIDE = _by_prefix(
    {"DK": "42 43 44", "DM": "185 45 46 47", "DR": "52 53 561 566", None: "475"}
)

# Cuenta de resultados: ingresos en positivo y gastos en negativo.
RESULT = _by_prefix(
    {
        "TA": "701",
        "RA": "601",
        "RB": "6031",
        "TB": "702 703 704",
        "TC": "705 706",
        "TD": "707",
        "TE": "73",
        "TF": "72",
        "TG": "71",
        "TH": "75",
        "TI": "781",
        "RC": "602",
        "RD": "6032",
        "RE": "604 605 608",
        "RF": "6033",
        "RG": "61",
        "RH": "62 63",
        "RI": "64",
        "RJ": "65",
        "RK": "66",
        "TJ": "791 798 799",
        "RL": "681 691",
        "TK": "77",
        "TL": "797",
        "TM": "787",
        "RM": "67",
        "RN": "697",
        "TN": "82",
        "TO": "84 86 88",
        "RO": "81",
        "RP": "83 85",
        "RQ": "87",
        "RS": "89",
    }
)


def match(rules: dict[str, str | None], code: str) -> tuple[str | None, int]:
    """Línea del prefijo más largo de ``code`` en ``rules`` y longitud de ese prefijo
    (``(None, 0)`` si no hay ninguno)."""
    for size in range(len(code), 0, -1):
        if code[:size] in rules:
            return rules[code[:size]], size
    return None, 0
