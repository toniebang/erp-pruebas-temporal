import { useTranslation } from 'react-i18next';
import type { MonthAmounts } from '../api/dashboardContract';
import { GroupedBarChart, type GroupedBarDatum } from '../components/BarCharts';
import { ChartCard } from '../components/ChartCard';
import { compactTickFormatter } from '../components/chartTicks';
import { Table } from '../components/Table';
import { subtractDecimals } from '../format/decimalMath';
import { isZeroAmount } from '../format/decimalText';
import { useFormat } from '../format/useFormat';

const REVENUE = 'var(--color-chart-revenue)';
const EXPENSES = 'var(--color-chart-expenses)';

interface MonthDatum extends GroupedBarDatum {
  month: MonthAmounts;
}

/** Mes corto para el eje («ene 26»), en el idioma de la interfaz. */
function shortMonth(isoDate: string, locale: string): string {
  const [year, month] = isoDate.split('-').map(Number);
  return new Intl.DateTimeFormat(locale, {
    timeZone: 'UTC',
    month: 'short',
    year: '2-digit',
  }).format(new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, 1)));
}

/**
 * Gráfico 1 (docs/dashboard.md §4.7): ingresos y gastos por mes del ejercicio; los meses
 * futuros, a cero y atenuados. Detalle al pasar el ratón (mes, ingresos, gastos y
 * diferencia) y tabla equivalente para los lectores de pantalla.
 */
export function MonthlyChart({
  months,
  currency,
}: {
  months: readonly MonthAmounts[];
  currency: string;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const withCode = (value: string) => format.amount(value, { currency, withCurrencyCode: true });
  const amount = (value: string) => format.amount(value, { currency });
  const empty = months.every((m) => isZeroAmount(m.revenue) && isZeroAmount(m.expenses));
  const data: MonthDatum[] = months.map((month) => ({
    key: month.month,
    label: shortMonth(month.month, format.locale),
    values: { revenue: month.revenue, expenses: month.expenses },
    muted: month.future,
    month,
  }));
  const revenueLabel = t('dashboard.monthly.revenue');
  const expensesLabel = t('dashboard.monthly.expenses');
  const monthName = (m: MonthAmounts) =>
    format.month(m.month) + (m.future ? ` (${t('dashboard.monthly.future')})` : '');

  return (
    <ChartCard
      title={t('dashboard.monthly.title')}
      note={t('dashboard.monthly.note', { currency })}
      legend={[
        { label: revenueLabel, color: REVENUE },
        { label: expensesLabel, color: EXPENSES },
      ]}
      empty={empty ? t('dashboard.monthly.empty') : null}
      table={
        <Table<MonthAmounts>
          caption={t('dashboard.monthly.caption', { currency })}
          rows={months}
          rowKey={(m) => m.month}
          columns={[
            { key: 'month', header: t('dashboard.monthly.month'), render: monthName },
            {
              key: 'revenue',
              header: revenueLabel,
              numeric: true,
              render: (m) => amount(m.revenue),
            },
            {
              key: 'expenses',
              header: expensesLabel,
              numeric: true,
              render: (m) => amount(m.expenses),
            },
          ]}
        />
      }
    >
      <GroupedBarChart<MonthDatum>
        data={data}
        title={t('dashboard.monthly.title')}
        series={[
          { key: 'revenue', label: revenueLabel, color: REVENUE },
          { key: 'expenses', label: expensesLabel, color: EXPENSES },
        ]}
        formatTick={compactTickFormatter(format.locale)}
        renderTooltip={({ month }) => (
          <>
            <strong>{monthName(month)}</strong>
            <span>
              {revenueLabel}: {withCode(month.revenue)}
            </span>
            <span>
              {expensesLabel}: {withCode(month.expenses)}
            </span>
            <span>
              {t('dashboard.monthly.difference')}:{' '}
              {withCode(subtractDecimals(month.revenue, month.expenses))}
            </span>
          </>
        )}
      />
    </ChartCard>
  );
}
