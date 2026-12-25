import { useTranslation } from 'react-i18next';
import type { ExpensesByNature } from '../api/dashboardContract';
import { HorizontalBarChart, type HorizontalBarDatum } from '../components/BarCharts';
import { ChartCard } from '../components/ChartCard';
import { compactTickFormatter } from '../components/chartTicks';
import { Table } from '../components/Table';
import { stripControlChars } from '../format/unicodeText';
import { useFormat } from '../format/useFormat';

interface GroupDatum extends HorizontalBarDatum {
  /** «62 · Servicios exteriores» o «Resto (3 grupos)». */
  name: string;
}

/**
 * Gráfico 2 (docs/dashboard.md §4.8, P-C5): los 6 grupos de gastos (2 dígitos) con mayor
 * importe y una barra «Resto» para que el total cuadre con el KPI 3. Admite negativas.
 */
export function ExpensesChart({
  expenses,
  currency,
}: {
  expenses: ExpensesByNature;
  currency: string;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const amount = (value: string) => format.amount(value, { currency });
  const data: GroupDatum[] = [
    ...expenses.groups.map((group) => {
      const name = stripControlChars(group.name).trim() || t('dashboard.nature.noName');
      const label = `${group.code} · ${name}`;
      return { key: group.code, label, name: label, value: group.amount };
    }),
    ...(expenses.others === null
      ? []
      : [
          {
            key: 'others',
            label: t('dashboard.nature.others', { count: expenses.othersCount }),
            name: t('dashboard.nature.others', { count: expenses.othersCount }),
            value: expenses.others,
          },
        ]),
  ];

  return (
    <ChartCard
      title={t('dashboard.nature.title')}
      note={t('dashboard.nature.note', { currency })}
      empty={data.length === 0 ? t('dashboard.nature.empty') : null}
      table={
        <Table<GroupDatum>
          caption={t('dashboard.nature.caption', { currency })}
          rows={data}
          rowKey={(row) => row.key}
          columns={[
            { key: 'group', header: t('dashboard.nature.group'), render: (row) => row.name },
            {
              key: 'amount',
              header: t('dashboard.nature.amount'),
              numeric: true,
              render: (row) => amount(row.value),
            },
          ]}
          totals={{
            label: t('dashboard.nature.total'),
            values: { amount: amount(expenses.total) },
          }}
        />
      }
    >
      <HorizontalBarChart<GroupDatum>
        data={data}
        color="var(--color-chart-expenses)"
        title={t('dashboard.nature.title')}
        formatTick={compactTickFormatter(format.locale)}
        renderTooltip={(row) => (
          <>
            <strong>
              <bdi>{row.name}</bdi>
            </strong>
            <span>{format.amount(row.value, { currency, withCurrencyCode: true })}</span>
          </>
        )}
      />
    </ChartCard>
  );
}
