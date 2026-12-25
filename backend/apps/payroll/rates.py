"""Consulta de los ajustes de nómina vigentes en un mes (D-232), sin dependencias de la API."""

from __future__ import annotations

import datetime

from .models import PayrollSettings

VALUES = ("day_overtime_rate", "night_overtime_rate", "social_rate", "fund_rate", "employer_rate")


def applicable(month: datetime.date) -> PayrollSettings | None:
    """La versión vigente en ``month`` (primer día del mes), o None si no hay ninguna."""
    return (
        PayrollSettings.objects.filter(effective_from__lte=month)
        .order_by("-effective_from", "-id")
        .first()
    )
