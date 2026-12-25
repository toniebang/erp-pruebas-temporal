"""Cuentas de rebajas según el plan SYSCOHADA oficial (D-276), en la base:

1. Ventas: además de la 709 (del plan francés), se excluyen SIEMPRE las 70x9 (rebajas
   concedidas por cuenta de ventas: 7019, 7029... 7069 y sus subcuentas), también como
   prefijo adicional.
2. Compras: además de 603, 609, 60x9, 68 y 69, se excluye SIEMPRE la 619 (rebajas
   obtenidas en transportes) y sus subcuentas, también como prefijo adicional.

Solo cambia funciones: no toca datos. Las facturas ya emitidas o registradas quedan como
están. Si una empresa tiene una de esas cuentas por defecto o en un borrador, tendrá que
elegir otra la próxima vez que guarde la configuración, o para emitir o registrar.

Reversible: restaura las funciones de la 0002 (ventas) y de la 0005 (compras).
"""

import importlib

from django.db import migrations

SALES = importlib.import_module("apps.invoicing.migrations.0002_database_guarantees")
PURCHASES = importlib.import_module("apps.invoicing.migrations.0005_purchase_review_fixes")


def _replace(sql: str, *changes: tuple[str, str]) -> str:
    """Sustituye cada texto, que debe aparecer exactamente una vez."""
    for old, new in changes:
        if sql.count(old) != 1:
            raise ValueError(f"Se esperaba una sola aparición de {old!r}")
        sql = sql.replace(old, new)
    return sql


def _function(sql: str, name: str) -> str:
    """La definición de una función dentro de un bloque, como CREATE OR REPLACE."""
    sql = sql.replace("CREATE OR REPLACE FUNCTION", "CREATE FUNCTION")
    start = sql.index(f"CREATE FUNCTION {name}(")
    end = sql.index("\n$$;", start) + len("\n$$;")
    return sql[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION")


OLD_REVENUE = _function(SALES.REVENUE_RULE, "invoicing_revenue_code_allowed")
OLD_SALES_SETTINGS = _function(SALES.REVENUE_RULE, "invoicing_settings_rules")
OLD_EXPENSE = _function(PURCHASES.RULES, "invoicing_expense_code_allowed")
OLD_PURCHASING_SETTINGS = _function(PURCHASES.RULES, "invoicing_purchasing_settings_rules")

NEW_REVENUE = _replace(
    OLD_REVENUE,
    ("NOT starts_with(p_code, '709')", "p_code !~ '^(709|70[0-9]9)'"),
)
NEW_SALES_SETTINGS = _replace(
    OLD_SALES_SETTINGS,
    ("'^(72|73|78|79|709)'", "'^(72|73|78|79|709|70[0-9]9)'"),
    ("sin empezar por 72, 73, 78, 79 ni 709,", "sin empezar por 72, 73, 78, 79, 709 ni 70x9,"),
    ("(70 salvo 709 u otros", "(70 salvo 709 y 70x9, u otros"),
)
NEW_EXPENSE = _replace(
    OLD_EXPENSE,
    ("'^(603|609|68|69|60[0-9]9)'", "'^(603|609|619|68|69|60[0-9]9)'"),
)
NEW_PURCHASING_SETTINGS = _replace(
    OLD_PURCHASING_SETTINGS,
    ("'^(603|609|68|69|60[0-9]9)'", "'^(603|609|619|68|69|60[0-9]9)'"),
    ("por 603, 609, 60x9, 68 ni 69,", "por 603, 609, 60x9, 619, 68 ni 69,"),
    ("salvo 603/609/60x9, u otros", "salvo 603/609/60x9/619, u otros"),
)

FORWARD = "\n\n".join([NEW_REVENUE, NEW_SALES_SETTINGS, NEW_EXPENSE, NEW_PURCHASING_SETTINGS])
REVERSE = "\n\n".join([OLD_REVENUE, OLD_SALES_SETTINGS, OLD_EXPENSE, OLD_PURCHASING_SETTINGS])


class Migration(migrations.Migration):
    dependencies = [("invoicing", "0011_document_version")]

    operations = [migrations.RunSQL(FORWARD, reverse_sql=REVERSE)]
