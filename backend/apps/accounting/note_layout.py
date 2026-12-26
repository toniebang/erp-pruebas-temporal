"""Estructura de las notas anexas del SYSCOHADA (función 9.5): solo datos.

Fuente: modelos de las p. 1000 a 1047 (``docs/normativa/estados-financieros-syscohada.md``).
El libro da los nombres de las líneas de cada nota, pero no las cuentas: el reparto sale
de los nombres del plan oficial (deducido, POR VERIFICAR). Español e inglés: traducción
nuestra (POR VERIFICAR).

Cada tabla parte de líneas de los estados (``lines``), así que su total es el de esas
líneas. Una cuenta que no encaja en ninguna fila sale en ``OTHER``, nunca se esconde.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Text:
    es: str
    fr: str
    en: str

    def label(self, language: str) -> str:
        return {"es": self.es, "fr": self.fr, "en": self.en}[language]


@dataclass(frozen=True)
class Item:
    """Fila de una tabla: las cuentas de esos prefijos o, con ``whole``, la línea entera."""

    accounts: str
    text: Text
    whole: bool = False


@dataclass(frozen=True)
class Block:
    """Filas seguidas de su total. ``sign`` -1 pone en positivo los gastos."""

    lines: tuple[str, ...]
    items: tuple[Item, ...]
    total: Text | None = None
    net: Text | None = None  # total tras restar los deterioros, si la línea los lleva
    title: Text | None = None
    sign: int = 1


@dataclass(frozen=True)
class Note:
    code: str
    text: Text
    blocks: tuple[Block, ...] = ()
    grand_total: Text | None = None
    percent: bool = True  # variación en %; si no, en importe (nota 14)
    # Solo las que el sistema no calcula: lo que, con importe, dice que la nota se aplica.
    # «AZ.gross», una línea (y columna); «681», las cuentas que empiezan así (también las de
    # gastos e ingresos: avisan de lo que se movió y se saldó en el año); «!…», un aviso del
    # balance (``statements.YearChecks``). Sin pistas no se puede saber.
    clues: tuple[str, ...] = ()


def _t(es: str, fr: str, en: str) -> Text:
    return Text(es, fr, en)


def _i(accounts: str, es: str, fr: str, en: str) -> Item:
    return Item(accounts, Text(es, fr, en))


OTHER = _t(
    "Cuentas sin apartado en el modelo",
    "Comptes sans rubrique dans le modèle",
    "Accounts with no row in the template",
)
DEPRECIATION = _t("Deterioros", "Dépréciations", "Impairment")
GROSS = _t("Total bruto", "Total brut", "Gross total")
NET = _t("Total neto de deterioros", "Total net de dépréciations", "Total net of impairment")
TOTAL = _t("Total", "Total", "Total")

COMPUTED = (
    Note(
        "5",
        _t(
            "Activo y deudas circulantes HAO",
            "Actif circulant et dettes circulantes HAO",
            "Non-ordinary (HAO) current assets and liabilities",
        ),
        (
            Block(
                ("BA",),
                (
                    _i(
                        "485",
                        "Créditos por venta de inmovilizado",
                        "Créances sur cessions d'immobilisations",
                        "Receivables on sale of fixed assets",
                    ),
                    _i(
                        "488",
                        "Otros créditos fuera de las actividades ordinarias",
                        "Autres créances hors activités ordinaires",
                        "Other non-ordinary receivables",
                    ),
                ),
                GROSS,
                NET,
                _t("Activo circulante HAO", "Actif circulant HAO", "Non-ordinary current assets"),
            ),
            Block(
                ("DH",),
                (
                    _i(
                        "481",
                        "Proveedores de inmovilizado",
                        "Fournisseurs d'investissements",
                        "Fixed asset suppliers",
                    ),
                    _i(
                        "482",
                        "Proveedores de inmovilizado, efectos a pagar",
                        "Fournisseurs d'investissements, effets à payer",
                        "Fixed asset suppliers, notes payable",
                    ),
                    _i(
                        "4813",
                        "Desembolsos pendientes sobre títulos no liberados",
                        "Versements restant à effectuer sur titres non libérés",
                        "Uncalled payments on securities",
                    ),
                    _i(
                        "484 4998",
                        "Otras deudas fuera de las actividades ordinarias",
                        "Autres dettes hors activités ordinaires",
                        "Other non-ordinary liabilities",
                    ),
                ),
                TOTAL,
                title=_t(
                    "Deudas circulantes HAO",
                    "Dettes circulantes HAO",
                    "Non-ordinary current liabilities",
                ),
            ),
        ),
    ),
    Note(
        "6",
        _t("Existencias y producción en curso", "Stocks et encours", "Inventories"),
        (
            Block(
                ("BB",),
                (
                    _i("31", "Mercancías", "Marchandises", "Goods for resale"),
                    _i(
                        "32",
                        "Materias primas y suministros vinculados",
                        "Matières premières et fournitures liées",
                        "Raw materials and related supplies",
                    ),
                    _i(
                        "33",
                        "Otros aprovisionamientos",
                        "Autres approvisionnements",
                        "Other supplies",
                    ),
                    _i("34", "Productos en curso", "Produits en cours", "Products in progress"),
                    _i("35", "Servicios en curso", "Services en cours", "Services in progress"),
                    _i("36", "Productos terminados", "Produits finis", "Finished goods"),
                    _i(
                        "37",
                        "Productos intermedios",
                        "Produits intermédiaires",
                        "Intermediate products",
                    ),
                    _i(
                        "38",
                        "Existencias en camino, en consignación o en depósito",
                        "Stocks en cours de route, en consignation ou en dépôt",
                        "Goods in transit, on consignment or in storage",
                    ),
                ),
                GROSS,
                NET,
            ),
        ),
    ),
    Note(
        "9",
        _t("Títulos de inversión a corto plazo", "Titres de placement", "Short-term investments"),
        (
            Block(
                ("BQ",),
                (
                    _i(
                        "501",
                        "Títulos del Tesoro y bonos de caja a corto plazo",
                        "Titres de trésor et bons de caisse à court terme",
                        "Treasury securities and short-term notes",
                    ),
                    _i("502", "Acciones", "Actions", "Shares"),
                    _i("503", "Obligaciones", "Obligations", "Bonds"),
                    _i("504", "Bonos de suscripción", "Bons de souscription", "Warrants"),
                    _i(
                        "505",
                        "Títulos negociables fuera de la región",
                        "Titres négociables hors région",
                        "Securities traded outside the region",
                    ),
                    _i("506", "Intereses devengados", "Intérêts courus", "Accrued interest"),
                    _i(
                        "508",
                        "Otros valores asimilados",
                        "Autres valeurs assimilées",
                        "Other similar items",
                    ),
                ),
                GROSS,
                NET,
            ),
        ),
    ),
    Note(
        "10",
        _t("Valores por cobrar", "Valeurs à encaisser", "Items for collection"),
        (
            Block(
                ("BR",),
                (
                    _i("511", "Efectos por cobrar", "Effets à encaisser", "Notes to collect"),
                    _i(
                        "512",
                        "Efectos en gestión de cobro",
                        "Effets à l'encaissement",
                        "Notes in collection",
                    ),
                    _i("513", "Cheques por cobrar", "Chèques à encaisser", "Cheques to collect"),
                    _i(
                        "514",
                        "Cheques en gestión de cobro",
                        "Chèques à l'encaissement",
                        "Cheques in collection",
                    ),
                    _i(
                        "515",
                        "Tarjetas de crédito por cobrar",
                        "Cartes de crédit à encaisser",
                        "Credit card receipts to collect",
                    ),
                    _i(
                        "518",
                        "Otros valores por cobrar",
                        "Autres valeurs à encaisser",
                        "Other items for collection",
                    ),
                ),
                GROSS,
                NET,
            ),
        ),
    ),
    Note(
        "11",
        _t("Disponibilidades", "Disponibilités", "Cash and cash equivalents"),
        (
            Block(
                ("BS",),
                (
                    _i("521", "Bancos locales", "Banques locales", "Local banks"),
                    _i(
                        "522",
                        "Bancos de otros Estados de la región",
                        "Banques autres États région",
                        "Banks in other states of the region",
                    ),
                    _i(
                        "525",
                        "Bancos, depósitos a plazo",
                        "Banques, dépôts à terme",
                        "Banks, term deposits",
                    ),
                    _i("523 524", "Otros bancos", "Autres banques", "Other banks"),
                    _i(
                        "526",
                        "Bancos, intereses devengados",
                        "Banques, intérêts courus",
                        "Banks, accrued interest",
                    ),
                    _i("531", "Cheques postales", "Chèques postaux", "Postal accounts"),
                    _i(
                        "532 533 538",
                        "Otros establecimientos financieros",
                        "Autres établissements financiers",
                        "Other financial institutions",
                    ),
                    _i(
                        "536",
                        "Establecimientos financieros, intereses devengados",
                        "Établissements financiers, intérêts courus",
                        "Financial institutions, accrued interest",
                    ),
                    _i(
                        "54",
                        "Instrumentos de tesorería",
                        "Instruments de trésorerie",
                        "Treasury instruments",
                    ),
                    _i("57", "Caja", "Caisse", "Cash on hand"),
                    _i(
                        "55",
                        "Dinero electrónico y móvil",
                        "Caisse électronique mobile",
                        "Electronic and mobile money",
                    ),
                    _i(
                        "581 582",
                        "Fondos a justificar y acreditivos",
                        "Régies d'avances et accréditifs",
                        "Advances to account for and letters of credit",
                    ),
                ),
                GROSS,
                NET,
            ),
        ),
    ),
    Note(
        "14",
        _t("Primas y reservas", "Primes et réserves", "Premiums and reserves"),
        (
            Block(
                ("CD",),
                (
                    _i("1052", "Prima de aportación", "Primes d'apport", "Contribution premium"),
                    _i("1051", "Primas de emisión", "Primes d'émission", "Issue premium"),
                    _i("1053", "Primas de fusión", "Primes de fusion", "Merger premium"),
                    _i(
                        "1054", "Primas de conversión", "Primes de conversion", "Conversion premium"
                    ),
                    _i("1058", "Otras primas", "Autres primes", "Other premiums"),
                ),
                _t("Total primas", "Total primes", "Total premiums"),
            ),
            Block(
                ("CF",),
                (
                    _i("111", "Reserva legal", "Réserve légale", "Legal reserve"),
                    _i(
                        "112",
                        "Reservas estatutarias",
                        "Réserves statutaires",
                        "Statutory reserves",
                    ),
                    _i(
                        "1131",
                        "Reservas de plusvalías netas a largo plazo",
                        "Réserves de plus-values nettes à long terme",
                        "Long-term net capital gain reserves",
                    ),
                    _i(
                        "1132",
                        "Reservas para entregar acciones gratuitas a empleados y directivos",
                        "Réserves d'attribution gratuite d'actions au personnel et aux dirigeants",
                        "Reserves for free shares to staff and directors",
                    ),
                    _i(
                        "113",
                        "Otras reservas reglamentadas",
                        "Autres réserves réglementées",
                        "Other regulated reserves",
                    ),
                ),
                _t(
                    "Total reservas no disponibles",
                    "Total réserves indisponibles",
                    "Total restricted reserves",
                ),
            ),
            Block(
                ("CG", "CH"),
                (
                    Item("CG", _t("Reservas libres", "Réserves libres", "Free reserves"), True),
                    Item(
                        "CH",
                        _t(
                            "Resultados anteriores pendientes de aplicación",
                            "Report à nouveau",
                            "Retained earnings brought forward",
                        ),
                        True,
                    ),
                ),
            ),
        ),
        percent=False,
    ),
    Note(
        "20",
        _t(
            "Bancos, crédito de descuento y de tesorería",
            "Banques, crédit d'escompte et de trésorerie",
            "Banks, discount and cash credit",
        ),
        (
            Block(
                ("DQ",),
                (
                    _i(
                        "564",
                        "Descuento de créditos de campaña",
                        "Escomptes de crédits de campagne",
                        "Discounted seasonal credit",
                    ),
                    _i(
                        "565",
                        "Descuento de créditos ordinarios",
                        "Escomptes de crédits ordinaires",
                        "Discounted ordinary credit",
                    ),
                ),
                _t(
                    "Total créditos de descuento",
                    "Total banques, crédits d'escompte",
                    "Total discount credit",
                ),
            ),
            Block(
                ("DR",),
                (
                    _i("521", "Bancos locales", "Banques locales", "Local banks"),
                    _i(
                        "522",
                        "Bancos de otros Estados de la región",
                        "Banques autres États région",
                        "Banks in other states of the region",
                    ),
                    _i("523 524 525", "Otros bancos", "Autres banques", "Other banks"),
                    _i(
                        "526 566",
                        "Bancos, intereses devengados",
                        "Banques, intérêts courus",
                        "Banks, accrued interest",
                    ),
                    _i("561", "Créditos de tesorería", "Crédits de trésorerie", "Cash credit"),
                ),
                _t(
                    "Total créditos de tesorería",
                    "Total banques, crédits de trésorerie",
                    "Total cash credit",
                ),
            ),
        ),
        _t("Total general", "Total général", "Grand total"),
    ),
    Note(
        "23",
        _t("Transportes", "Transports", "Transport"),
        (
            Block(
                ("RG",),
                (
                    _i("612", "Transportes de ventas", "Transports sur ventes", "Outbound freight"),
                    _i(
                        "613",
                        "Transportes por cuenta de terceros",
                        "Transports pour le compte de tiers",
                        "Transport on behalf of third parties",
                    ),
                    _i(
                        "614",
                        "Transporte del personal",
                        "Transports du personnel",
                        "Staff transport",
                    ),
                    _i("616", "Transporte de correo", "Transports de plis", "Mail transport"),
                    _i("618", "Otros transportes", "Autres transports", "Other transport"),
                ),
                TOTAL,
                sign=-1,
            ),
        ),
    ),
    Note(
        "24",
        _t("Servicios exteriores", "Services extérieurs", "External services"),
        (
            Block(
                ("RH",),
                (
                    _i(
                        "621",
                        "Subcontratación general",
                        "Sous-traitance générale",
                        "General subcontracting",
                    ),
                    _i(
                        "622",
                        "Alquileres y gastos de arrendamiento",
                        "Locations et charges locatives",
                        "Rent and rental charges",
                    ),
                    _i(
                        "623",
                        "Cuotas de arrendamiento financiero",
                        "Redevances de location acquisition",
                        "Finance lease payments",
                    ),
                    _i(
                        "624",
                        "Conservación, reparaciones y mantenimiento",
                        "Entretien, réparations et maintenance",
                        "Upkeep, repairs and maintenance",
                    ),
                    _i("625", "Primas de seguros", "Primes d'assurance", "Insurance premiums"),
                    _i(
                        "626",
                        "Estudios, investigación y documentación",
                        "Études, recherches et documentation",
                        "Studies, research and documentation",
                    ),
                    _i(
                        "627",
                        "Publicidad, publicaciones y relaciones públicas",
                        "Publicité, publications, relations publiques",
                        "Advertising, publications and public relations",
                    ),
                    _i(
                        "628",
                        "Telecomunicaciones",
                        "Frais de télécommunications",
                        "Telecommunications",
                    ),
                    _i("631", "Gastos bancarios", "Frais bancaires", "Bank charges"),
                    _i(
                        "632",
                        "Honorarios de intermediarios y asesores",
                        "Rémunérations d'intermédiaires et de conseils",
                        "Fees to intermediaries and advisers",
                    ),
                    _i(
                        "633",
                        "Formación del personal",
                        "Frais de formation du personnel",
                        "Staff training",
                    ),
                    _i(
                        "634",
                        "Cánones por patentes, licencias, programas y concesiones",
                        "Redevances pour brevets, licences, logiciels, concessions et droits"
                        " similaires",
                        "Royalties for patents, licences, software and concessions",
                    ),
                    _i("635", "Cuotas de asociaciones", "Cotisations", "Membership fees"),
                    _i(
                        "638",
                        "Otros gastos externos",
                        "Autres charges externes",
                        "Other external expenses",
                    ),
                ),
                TOTAL,
                sign=-1,
            ),
        ),
    ),
    Note(
        "25",
        _t("Impuestos y tasas", "Impôts et taxes", "Taxes and duties"),
        (
            Block(
                ("RI",),
                (
                    _i(
                        "641",
                        "Impuestos y tasas directos",
                        "Impôts et taxes directs",
                        "Direct taxes",
                    ),
                    _i(
                        "645",
                        "Impuestos y tasas indirectos",
                        "Impôts et taxes indirects",
                        "Indirect taxes",
                    ),
                    _i(
                        "646",
                        "Derechos de registro",
                        "Droits d'enregistrement",
                        "Registration duties",
                    ),
                    _i(
                        "647",
                        "Recargos y multas fiscales",
                        "Pénalités et amendes fiscales",
                        "Tax penalties and fines",
                    ),
                    _i("648", "Otros impuestos y tasas", "Autres impôts et taxes", "Other taxes"),
                ),
                TOTAL,
                sign=-1,
            ),
        ),
    ),
    Note(
        "26",
        _t("Otros gastos", "Autres charges", "Other expenses"),
        (
            Block(
                ("RJ",),
                (
                    _i(
                        "6511",
                        "Pérdidas por créditos de clientes",
                        "Pertes sur créances clients",
                        "Losses on trade receivables",
                    ),
                    _i(
                        "6515",
                        "Pérdidas por otros deudores",
                        "Pertes sur autres débiteurs",
                        "Losses on other receivables",
                    ),
                    _i(
                        "652",
                        "Resultado cedido de operaciones en común",
                        "Quote-part de résultat sur opérations faites en commun",
                        "Share of result of joint operations",
                    ),
                    _i(
                        "654",
                        "Valor contable de ventas corrientes de inmovilizado",
                        "Valeur comptable des cessions courantes d'immobilisations",
                        "Carrying amount of routine fixed asset disposals",
                    ),
                    _i(
                        "6581",
                        "Retribución de administradores",
                        "Indemnités de fonction et autres rémunérations d'administrateurs",
                        "Directors' remuneration",
                    ),
                    _i("6582 6583", "Donativos y mecenazgo", "Dons et mécénat", "Donations"),
                    _i(
                        "658",
                        "Otros gastos diversos",
                        "Autres charges diverses",
                        "Other sundry expenses",
                    ),
                    _i(
                        "659",
                        "Dotaciones por deterioros y riesgos a corto plazo de explotación",
                        "Charges pour dépréciations et provisions pour risques à court terme"
                        " d'exploitation",
                        "Charges for short-term operating impairment and risks",
                    ),
                ),
                TOTAL,
                sign=-1,
            ),
        ),
    ),
    Note(
        "27A",
        _t("Gastos de personal", "Charges de personnel", "Staff costs"),
        (
            Block(
                ("RK",),
                (
                    _i(
                        "661 662",
                        "Retribuciones directas al personal",
                        "Rémunérations directes versées au personnel",
                        "Direct pay to staff",
                    ),
                    _i(
                        "663",
                        "Indemnizaciones fijas al personal",
                        "Indemnités forfaitaires versées au personnel",
                        "Fixed allowances to staff",
                    ),
                    _i("664", "Cargas sociales", "Charges sociales", "Social security costs"),
                    _i(
                        "666",
                        "Retribución y cargas sociales del empresario individual",
                        "Rémunérations et charges sociales de l'exploitant individuel",
                        "Pay and social security of the sole trader",
                    ),
                    _i(
                        "667",
                        "Retribución traspasada de personal externo",
                        "Rémunération transférée de personnel extérieur",
                        "Transferred cost of external staff",
                    ),
                    _i(
                        "668",
                        "Otras cargas sociales",
                        "Autres charges sociales",
                        "Other social costs",
                    ),
                ),
                TOTAL,
                sign=-1,
            ),
        ),
    ),
    Note(
        "29",
        _t(
            "Gastos e ingresos financieros",
            "Charges et revenus financiers",
            "Finance costs and income",
        ),
        (
            Block(
                ("RM",),
                (
                    _i(
                        "671",
                        "Intereses de préstamos",
                        "Intérêts des emprunts",
                        "Interest on loans",
                    ),
                    _i(
                        "672",
                        "Intereses en cuotas de arrendamiento financiero",
                        "Intérêts dans loyers de locations acquisition",
                        "Interest in finance lease payments",
                    ),
                    _i("673", "Descuentos concedidos", "Escomptes accordés", "Discounts allowed"),
                    _i("674", "Otros intereses", "Autres intérêts", "Other interest"),
                    _i(
                        "675",
                        "Descuento de efectos comerciales",
                        "Escomptes des effets de commerce",
                        "Discounting of commercial notes",
                    ),
                    _i("676", "Pérdidas de cambio", "Pertes de change", "Exchange losses"),
                    _i(
                        "6771",
                        "Pérdidas por venta de títulos de inversión",
                        "Pertes sur cessions de titres de placement",
                        "Losses on sale of short-term investments",
                    ),
                    _i(
                        "6772",
                        "Pérdidas por entrega gratuita de acciones",
                        "Malis provenant d'attribution gratuite d'actions",
                        "Losses on free share grants",
                    ),
                    _i(
                        "678",
                        "Pérdidas por riesgos financieros",
                        "Pertes sur risques financiers",
                        "Losses on financial risks",
                    ),
                    _i(
                        "679",
                        "Dotaciones por deterioros y riesgos financieros a corto plazo",
                        "Charges pour dépréciations et provisions à court terme à caractère"
                        " financier",
                        "Charges for short-term financial impairment and risks",
                    ),
                ),
                _t("Total gastos financieros", "Total frais financiers", "Total finance costs"),
                sign=-1,
            ),
            Block(
                ("TK",),
                (
                    _i(
                        "771",
                        "Intereses de préstamos y créditos",
                        "Intérêts de prêts et créances diverses",
                        "Interest on loans and receivables",
                    ),
                    _i(
                        "772",
                        "Ingresos de participaciones",
                        "Revenus de participations",
                        "Income from equity investments",
                    ),
                    _i("773", "Descuentos obtenidos", "Escomptes obtenus", "Discounts received"),
                    _i(
                        "774",
                        "Ingresos de inversiones",
                        "Revenus de placement",
                        "Income from short-term investments",
                    ),
                    _i("776", "Ganancias de cambio", "Gains de change", "Exchange gains"),
                    _i(
                        "777",
                        "Ganancias por venta de títulos de inversión",
                        "Gains sur cessions de titres de placement",
                        "Gains on sale of short-term investments",
                    ),
                    _i(
                        "778",
                        "Ganancias por riesgos financieros",
                        "Gains sur risques financiers",
                        "Gains on financial risks",
                    ),
                    _i(
                        "779",
                        "Reversión de deterioros y riesgos financieros a corto plazo",
                        "Reprises de charges pour dépréciations et provisions à court terme à"
                        " caractère financier",
                        "Reversals of short-term financial impairment and risks",
                    ),
                ),
                _t(
                    "Total ingresos financieros", "Total revenus financiers", "Total finance income"
                ),
            ),
        ),
        _t(
            "Ingresos menos gastos financieros",
            "Revenus moins frais financiers",
            "Finance income less costs",
        ),
    ),
    Note(
        "30",
        _t(
            "Otros gastos e ingresos HAO",
            "Autres charges et produits HAO",
            "Other non-ordinary (HAO) expenses and income",
        ),
        (
            Block(
                ("RP", "RQ"),
                (
                    _i(
                        "831",
                        "Gastos HAO registrados",
                        "Charges HAO constatées",
                        "Non-ordinary expenses recorded",
                    ),
                    _i(
                        "834",
                        "Pérdidas por créditos HAO",
                        "Pertes sur créances HAO",
                        "Losses on non-ordinary receivables",
                    ),
                    _i(
                        "835",
                        "Donativos concedidos",
                        "Dons et libéralités accordés",
                        "Donations given",
                    ),
                    _i(
                        "836",
                        "Condonaciones de créditos concedidas",
                        "Abandons de créances consentis",
                        "Debts forgiven",
                    ),
                    _i(
                        "839",
                        "Dotaciones HAO a corto plazo",
                        "Charges provisionnées HAO",
                        "Short-term non-ordinary charges",
                    ),
                    _i(
                        "85",
                        "Dotaciones fuera de las actividades ordinarias",
                        "Dotations hors activités ordinaires",
                        "Non-ordinary depreciation and provisions",
                    ),
                    _i(
                        "87",
                        "Participación de los trabajadores",
                        "Participation des travailleurs",
                        "Employee profit sharing",
                    ),
                ),
                _t(
                    "Total otros gastos HAO",
                    "Total autres charges HAO",
                    "Total other non-ordinary expenses",
                ),
                sign=-1,
            ),
            Block(
                ("TO",),
                (
                    _i(
                        "841",
                        "Ingresos HAO registrados",
                        "Produits HAO constatés",
                        "Non-ordinary income recorded",
                    ),
                    _i(
                        "845",
                        "Donativos recibidos",
                        "Dons et libéralités obtenus",
                        "Donations received",
                    ),
                    _i(
                        "846",
                        "Condonaciones de deudas obtenidas",
                        "Abandons de créances obtenus",
                        "Debt forgiveness obtained",
                    ),
                    _i(
                        "848",
                        "Transferencias de gastos HAO",
                        "Transferts de charges HAO",
                        "Non-ordinary expense transfers",
                    ),
                    _i(
                        "849",
                        "Reversión de dotaciones HAO a corto plazo",
                        "Reprises des charges pour dépréciations et provisions à court terme HAO",
                        "Reversals of short-term non-ordinary charges",
                    ),
                    _i(
                        "86",
                        "Reversiones fuera de las actividades ordinarias",
                        "Reprises hors activités ordinaires",
                        "Non-ordinary reversals",
                    ),
                    # El modelo (p. 1040) la pone entre los gastos; la 88 es un ingreso y en
                    # la cuenta de resultados va en TO.
                    _i(
                        "88",
                        "Subvenciones de equilibrio",
                        "Subventions d'équilibre",
                        "Balancing grants",
                    ),
                ),
                _t(
                    "Total otros ingresos HAO",
                    "Total autres produits HAO",
                    "Total other non-ordinary income",
                ),
            ),
        ),
        _t("Ingresos menos gastos HAO", "Produits moins charges HAO", "Income less expenses"),
    ),
)

# Las que el sistema no calcula: piden datos que no guarda. Se pueden redactar.
_CUSTOMERS = ("BI.gross", "BI.contra", "DI", "!customers_in_credit")
# Deterioros del balance y las cuentas de gastos e ingresos que los dotan y los revierten.
_IMPAIRMENT = "29 39 49 59 659 679 691 697 759 779 791 797 839 849 851 853 854 861 863 864"

OTHERS = (
    Note(
        "1",
        _t(
            "Deudas garantizadas con garantías reales",
            "Dettes garanties par des sûretés réelles",
            "Secured liabilities",
        ),
    ),
    Note(
        "3A",
        _t("Inmovilizado bruto", "Immobilisation brute", "Gross fixed assets"),
        clues=("AZ.gross", "81", "654"),
    ),
    Note(
        "3B",
        _t(
            "Bienes en arrendamiento financiero",
            "Biens pris en location-acquisition",
            "Assets held under finance leases",
        ),
        clues=("DB",),
    ),
    Note(
        "3C",
        _t(
            "Inmovilizado: amortizaciones",
            "Immobilisations : amortissements",
            "Fixed assets: depreciation",
        ),
        clues=("28", "681", "798", "852", "862"),
    ),
    Note(
        "3D",
        _t(
            "Inmovilizado: resultado de las ventas",
            "Immobilisations : plus-values et moins-values de cession",
            "Fixed assets: gains and losses on disposal",
        ),
        clues=("TN", "RO"),
    ),
    Note(
        "3E",
        _t("Revalorizaciones", "Informations sur les réévaluations", "Revaluations"),
        clues=("CE",),
    ),
    Note(
        "3F",
        _t(
            "Reparto de gastos inmovilizados",
            "Tableau d'étalement des charges immobilisées",
            "Spreading of capitalised expenses",
        ),
    ),
    Note(
        "4",
        _t("Inmovilizado financiero", "Immobilisations financières", "Financial fixed assets"),
        clues=("AQ.gross",),
    ),
    Note("7", _t("Clientes", "Clients", "Customers"), clues=_CUSTOMERS),
    Note(
        "8",
        _t("Otros créditos", "Autres créances", "Other receivables"),
        clues=("BJ.gross", "BJ.contra"),
    ),
    Note(
        "12",
        _t(
            "Diferencias de conversión y transferencias de gastos",
            "Écarts de conversion et transferts de charges",
            "Translation differences and expense transfers",
        ),
        clues=("BU", "DV", "TI", "TM"),
    ),
    Note("13", _t("Capital", "Capital", "Share capital"), clues=("CA", "CB")),
    Note(
        "15A",
        _t(
            "Subvenciones y provisiones reglamentadas",
            "Subventions et provisions réglementées",
            "Grants and regulated provisions",
        ),
        clues=("CL", "CM"),
    ),
    Note("15B", _t("Otros fondos propios", "Autres fonds propres", "Other equity")),
    Note(
        "16A",
        _t(
            "Deudas financieras y recursos asimilados",
            "Dettes financières et ressources assimilées",
            "Financial liabilities and similar resources",
        ),
        clues=("DA", "DB", "DC"),
    ),
    Note(
        "16B",
        _t(
            "Compromisos de jubilación (método actuarial)",
            "Engagements de retraite (méthode actuarielle)",
            "Retirement commitments (actuarial method)",
        ),
    ),
    Note(
        "16C",
        _t(
            "Activos y pasivos contingentes",
            "Actifs et passifs éventuels",
            "Contingent assets and liabilities",
        ),
    ),
    Note(
        "17",
        _t("Proveedores", "Fournisseurs d'exploitation", "Trade suppliers"),
        clues=("DJ", "BH.gross", "!suppliers_in_debit"),
    ),
    Note(
        "18",
        _t(
            "Deudas fiscales y sociales",
            "Dettes fiscales et sociales",
            "Tax and social security liabilities",
        ),
        clues=("DK",),
    ),
    Note(
        "19",
        _t(
            "Otras deudas y provisiones a corto plazo",
            "Autres dettes et provisions pour risques à court terme",
            "Other liabilities and short-term provisions",
        ),
        clues=("DM", "DN"),
    ),
    Note(
        "21",
        _t(
            "Volumen de negocio y otros ingresos",
            "Chiffre d'affaires et autres produits",
            "Turnover and other income",
        ),
        clues=("TA", "TB", "TC", "TD", "TF", "TG", "TH"),
    ),
    Note("22", _t("Compras", "Achats", "Purchases"), clues=("RA", "RC", "RE")),
    Note(
        "27B",
        _t(
            "Plantilla, masa salarial y personal externo",
            "Effectifs, masse salariale et personnel extérieur",
            "Headcount, payroll and external staff",
        ),
        clues=("RK", "637"),
    ),
    Note(
        "28",
        _t(
            "Provisiones y deterioros del balance",
            "Provisions et dépréciations inscrites au bilan",
            "Provisions and impairment in the balance sheet",
        ),
        clues=("CM", "DC", "DN", *_IMPAIRMENT.split()),
    ),
    Note(
        "31",
        _t(
            "Reparto del resultado y datos de los cinco últimos ejercicios",
            "Répartition du résultat et autres éléments des cinq derniers exercices",
            "Appropriation of the result and five-year data",
        ),
    ),
    Note("32", _t("Producción del ejercicio", "Production de l'exercice", "Production")),
    Note(
        "33",
        _t(
            "Compras destinadas a la producción",
            "Achats destinés à la production",
            "Purchases for production",
        ),
    ),
    Note(
        "34",
        _t(
            "Resumen de los principales indicadores financieros",
            "Fiche de synthèse des principaux indicateurs financiers",
            "Summary of key financial indicators",
        ),
    ),
    Note(
        "35",
        _t(
            "Información social, ambiental y societaria",
            "Informations sociales, environnementales et sociétales",
            "Social, environmental and governance information",
        ),
    ),
)

# Nota 2: apartados del modelo (p. 1002). El A es la declaración, sin texto.
MANDATORY = Note(
    "2", _t("Información obligatoria", "Informations obligatoires", "Mandatory information")
)
DECLARATION = "2A"
MANDATORY_PARTS = {
    DECLARATION: _t(
        "Declaración de conformidad con el SYSCOHADA",
        "Déclaration de conformité au SYSCOHADA",
        "Statement of compliance with SYSCOHADA",
    ),
    "2B": _t(
        "Reglas y métodos contables",
        "Règles et méthodes comptables",
        "Accounting rules and methods",
    ),
    "2C": _t(
        "Excepciones a los postulados y convenciones contables",
        "Dérogations aux postulats et conventions comptables",
        "Departures from accounting postulates and conventions",
    ),
    "2D": _t(
        "Información complementaria sobre los estados",
        "Informations complémentaires relatives aux états financiers",
        "Additional information on the statements",
    ),
}


def _order(note: Note) -> tuple[int, str]:
    digits = note.code.rstrip("ABCDEF")
    return int(digits), note.code[len(digits) :]


ALL = tuple(sorted((*COMPUTED, *OTHERS, MANDATORY), key=_order))
# Apartados que admiten texto: cada nota menos la 2, que va por partes.
SECTIONS = frozenset({note.code for note in ALL} - {MANDATORY.code} | set(MANDATORY_PARTS))
