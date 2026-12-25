import { useTranslation } from 'react-i18next';
import { type FinancialStatements, lineByRef } from '../api/financialStatements';
import { KpiCard, KpiGroup, KpiSeal } from '../components/KpiCard';
import { absDecimal } from '../format/decimalMath';
import { isZeroAmount } from '../format/decimalText';
import { useFormat } from '../format/useFormat';

/** Total del activo, volumen de negocio, resultado y cuadre. `undefined` mientras carga. */
export function StatementKpis({ report }: { report: FinancialStatements | undefined }) {
  const { t } = useTranslation();
  const format = useFormat();
  const currency = report?.currency;
  const amount = (statement: 'assets' | 'income', ref: string) =>
    report
      ? format.amount(lineByRef(report[statement], ref).amount, { currency: report.currency })
      : null;
  const balanced = report ? isZeroAmount(report.checks.difference) : true;
  const seal = report
    ? balanced
      ? t('statements.kpi.balanced')
      : t('statements.kpi.unbalanced', {
          diff: format.amount(absDecimal(report.checks.difference), {
            currency: report.currency,
            withCurrencyCode: true,
          }),
        })
    : null;
  return (
    <KpiGroup label={t('statements.kpi.summary')} busy={!report}>
      <KpiCard label={t('statements.kpi.assets')} value={amount('assets', 'BZ')} unit={currency} />
      <KpiCard
        label={t('statements.kpi.turnover')}
        value={amount('income', 'XB')}
        unit={currency}
      />
      <KpiCard
        label={t('statements.kpi.result')}
        value={amount('income', 'XI')}
        unit={currency}
        accent
      />
      <KpiSeal label={t('statements.kpi.check')} text={seal} tone={balanced ? 'ok' : 'error'} />
    </KpiGroup>
  );
}
