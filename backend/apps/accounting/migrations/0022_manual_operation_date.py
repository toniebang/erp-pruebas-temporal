"""La fecha de operación solo difiere en asientos manuales tardíos."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounting", "0021_storno_and_registration_by_fiscal_year")]
    operations = [
        migrations.AddField(
            model_name="journalentry",
            name="operation_date",
            field=models.DateField(blank=True, null=True, verbose_name="fecha de operación"),
        ),
        migrations.RunSQL(
            """
            CREATE FUNCTION accounting_guard_operation_date() RETURNS trigger
            LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
            BEGIN
                -- El guard de periodos ya exige que el destino esté abierto.
                IF NEW.operation_date >= NEW.date OR NEW.reversal_of_id IS NOT NULL
                   OR NOT EXISTS (
                     SELECT 1 FROM accounting_accountingperiod
                     WHERE company_id = NEW.company_id AND fiscal_year_id = NEW.fiscal_year_id
                       AND start_date = NEW.date
                   ) OR NOT EXISTS (
                     SELECT 1 FROM accounting_accountingperiod
                     WHERE company_id = NEW.company_id AND fiscal_year_id = NEW.fiscal_year_id
                       AND NEW.operation_date BETWEEN start_date AND end_date AND status = 'closed'
                   ) OR EXISTS (
                     SELECT 1 FROM accounting_accountingperiod
                     WHERE company_id = NEW.company_id AND fiscal_year_id = NEW.fiscal_year_id
                       AND end_date >= NEW.operation_date AND start_date < NEW.date
                       AND status <> 'closed'
                   ) THEN
                    RAISE EXCEPTION 'invalid late operation date' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END;
            $$;
            CREATE TRIGGER accounting_guard_operation_date
              BEFORE INSERT ON accounting_journalentry FOR EACH ROW
              WHEN (NEW.operation_date IS NOT NULL)
              EXECUTE FUNCTION accounting_guard_operation_date();
            """,
            """
            DROP TRIGGER accounting_guard_operation_date ON accounting_journalentry;
            DROP FUNCTION accounting_guard_operation_date();
            """,
        ),
    ]
