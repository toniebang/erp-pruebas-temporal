from decimal import Decimal
from io import BytesIO

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from apps.invoicing.pdf_layout import FONT, FONT_BOLD, drawable, wrap_limited

from .monthly import loan_total, overtime, overtime_hours

LABELS = {
    "es": (
        "Recibo de nómina provisional|Borrador|Aprobación interna|Salario del "
        "período|Horas extra diurnas|Horas extra nocturnas|Bonificaciones|Otros "
        "ingresos|Importes exentos|Bruto|Deducciones por incidencias|Ausencias y "
        "retrasos|Seguridad social|Fondo de protección|Impuesto sobre la renta|Otras "
        "deducciones|Total deducciones|Neto|Aporte "
        "empresarial|Efectivo|Transferencia|Fecha y firma de recepción del "
        "efectivo|Este documento no acredita el pago ni la validación fiscal."
    ),
    "en": (
        "Provisional payslip|Draft|Internally approved|Period salary|Day overtime|Night"
        " overtime|Bonuses|Other earnings|Exempt amounts|Gross|Incident "
        "deductions|Absence and lateness|Social security|Protection fund|Income "
        "tax|Other deductions|Total deductions|Net|Employer contribution|Cash|Bank "
        "transfer|Date and signature on receipt of cash|This document does not certify "
        "payment or tax compliance."
    ),
    "fr": (
        "Bulletin de paie provisoire|Brouillon|Approbation interne|Salaire de la "
        "période|Heures supplémentaires de jour|Heures supplémentaires de "
        "nuit|Primes|Autres revenus|Montants exonérés|Brut|Retenues sur "
        "incidents|Absences et retards|Sécurité sociale|Fonds de protection|Impôt sur "
        "le revenu|Autres retenues|Total des retenues|Net|Part "
        "patronale|Espèces|Virement|Date et signature à la réception des espèces|Ce "
        "document ne certifie ni le paiement ni la conformité fiscale."
    ),
}


def amount(value):
    return f"{Decimal(value):,.0f}".replace(",", " ")


def render(row, lang, approved):
    labels = LABELS[lang].split("|")
    stream = BytesIO()
    c = Canvas(stream, pagesize=A4)
    c.setTitle(labels[0])
    src = row.source
    inputs = row.inputs
    ink = "#183443"
    green = "#10604F"

    def line(y, label, value="", bold=False, size=10, color=ink):
        c.setFillColor(color)
        c.setFont(FONT_BOLD if bold else FONT, size)
        c.drawString(44, y, label)
        c.drawRightString(551, y, value)

    def info(y, text):
        for part in wrap_limited(drawable(text), FONT, 10, 505, 2):
            line(y, part)
            y -= 13

    line(784, labels[0], row.month.strftime("%Y-%m"), True, 16, green)
    info(758, src["company"])
    info(725, src["code"] + "   /   " + src["name"])
    info(692, src["position"])
    line(650, labels[2 if approved else 1], "XAF", True, 11, green)
    values = [
        inputs["salary"],
        overtime(src, inputs, "day"),
        overtime(src, inputs, "night"),
        src["bonus"],
        inputs["extra"],
        inputs["exempt"],
        row.gross,
        src["deduction"],
        inputs["absence_cost"],
        inputs["social"],
        inputs["fund"],
        inputs["tax"],
        inputs["other"],
        row.deductions,
        row.net,
        inputs["employer"],
    ]
    for index, value in enumerate(values, 3):
        y = 626 - (index - 3) * 22
        if index >= 16:
            y -= 22
        total = index in (9, 16, 17)
        if total:
            c.setFillColor("#E7F2EE")
            c.rect(36, y - 6, 523, 22, fill=1, stroke=0)
        label = labels[index]
        if index in (4, 5):
            key = "day" if index == 4 else "night"
            hours = overtime_hours(src, inputs, key)
            label += f"   {hours} h × {amount(inputs[key + '_rate'])}"
        line(y, label, amount(value), total, 10, green if total else ink)
    if src.get("loans"):
        label = {"es": "Cuotas de préstamos", "en": "Loan repayments", "fr": "Échéances de prêts"}[
            lang
        ]
        line(340, label, amount(loan_total(src, inputs)))
    cash = inputs["method"] == "cash"
    line(220, labels[19 if cash else 20], amount(row.net) + " XAF", True, 13, green)
    if cash:
        c.line(44, 123, 375, 123)
        line(105, labels[21], size=9)
    line(54, labels[22], size=9)
    c.save()
    return stream.getvalue()


def voucher(payment, lang):
    title, period, date, reference, author, signature, paid = {
        "es": (
            "Justificante de pago de nómina",
            "Período",
            "Fecha de pago",
            "Referencia",
            "Registrado por",
            "Fecha y firma de recepción",
            "Importe del pago",
        ),
        "en": (
            "Salary payment voucher",
            "Period",
            "Payment date",
            "Reference",
            "Recorded by",
            "Receipt date and signature",
            "Payment amount",
        ),
        "fr": (
            "Justificatif de paiement du salaire",
            "Période",
            "Date de paiement",
            "Référence",
            "Enregistré par",
            "Date et signature de réception",
            "Montant versé",
        ),
    }[lang]
    slip = payment.payslip
    src = slip.source
    stream = BytesIO()
    c = Canvas(stream, pagesize=A4)
    c.setTitle(title)

    def block(y, text, size=11, bold=False, lines=2):
        font = FONT_BOLD if bold else FONT
        c.setFillColor("#10604F" if bold else "#183443")
        c.setFont(font, size)
        for part in wrap_limited(drawable(text), font, size, 500, lines):
            c.drawString(46, y, part)
            y -= size + 4

    block(780, title, 18, True)
    block(748, f"#{payment.pk}    /    {period}   {slip.month:%Y-%m}", 11, True)
    block(700, src["company"])
    block(640, src["code"] + "   /   " + src["name"], 13, True)
    block(576, f"{date}   {payment.date:%d/%m/%Y}")
    method = LABELS[lang].split("|")[19 if slip.inputs["method"] == "cash" else 20]
    block(540, method, 12, True)
    block(505, reference + "   " + payment.reference, 11, lines=3)
    block(442, author + "   " + payment.author, 10, lines=6)
    c.setFillColor("#E7F2EE")
    c.rect(36, 283, 523, 54, fill=1, stroke=0)
    block(304, paid + "    " + amount(payment.amount) + " XAF", 14, True)
    if hasattr(payment, "reversal"):
        from django.utils import timezone

        reversal = payment.reversal
        mark = {"es": "PAGO REVERTIDO", "fr": "PAIEMENT ANNULÉ", "en": "PAYMENT REVERSED"}[lang]
        c.setTitle(mark + " #" + str(payment.pk))
        c.setFillColor("#9E3227")
        c.setFont(FONT_BOLD, 15)
        c.drawString(
            46,
            246,
            mark + "   /   " + timezone.localtime(reversal.created_at).strftime("%d/%m/%Y %H:%M"),
        )
        block(215, reversal.author, 9, lines=5)
        block(140, reversal.reason, 10, lines=7)
    else:
        c.line(46, 138, 402, 138)
        block(116, signature, 10)
    c.save()
    return stream.getvalue()
