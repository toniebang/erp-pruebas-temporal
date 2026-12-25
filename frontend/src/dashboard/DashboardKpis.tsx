import { Link } from 'react-router';
import { Icon } from '../components/Icon';
import { compareDecimals, subtractDecimals } from '../format/decimalMath';
import { useTranslation } from 'react-i18next';
import type { DashboardKpis as Kpis, KpiFlags, DashboardAnalysis } from '../api/dashboardContract';
import { KpiCard, KpiDetail, KpiGroup, type KpiMark, KpiNote } from '../components/KpiCard';
import { useFormat } from '../format/useFormat';
import styles from './Dashboard.module.css';

/**
 * Fila de 6 cifras del ejercicio (docs/dashboard.md §4.1-4.6), todas del servidor, con
 * sus líneas aparte (clase 8, anticipos 419/409, créditos de tesorería y tesorería neta)
 * y la marca «Provisional» de las cifras que la piden.
 */
export function DashboardKpis({
  kpis,
  currency,
  analysis,
  today,
}: {
  kpis: Kpis;
  currency: string;
  analysis: DashboardAnalysis;
  today: string;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const amount = (value: string) => format.amount(value, { currency });
  const withCode = (value: string) => format.amount(value, { currency, withCurrencyCode: true });
  const label = (key: keyof Kpis) => {
    const params = new URLSearchParams({ date_from: analysis.startDate, date_to: today, kpi: key });
    const title =
      key === 'result' && analysis.window !== 'year'
        ? t('dashboard.range.result')
        : t(`dashboard.kpi.${key}`);
    return (
      <Link
        className={styles.kpiLink}
        to={'/trial-balance?' + params.toString()}
        title={t('nav.trialBalance')}
      >
        {title} <Icon name="arrowRight" size={14} />
      </Link>
    );
  };
  const change = (key: keyof Kpis) => {
    if (!analysis.previous) return null;
    const delta = subtractDecimals(kpis[key].amount, analysis.previous[key]);
    const sign = compareDecimals(delta, '0');
    const score = key === 'expenses' ? -sign : key === 'result' || key === 'revenue' ? sign : 0;
    return (
      <span
        className={styles.delta}
        data-tone={score > 0 ? 'positive' : score < 0 ? 'negative' : undefined}
      >
        {sign > 0 ? '+' : ''}
        {withCode(delta)}{' '}
        <span>{t('dashboard.range.before', { amount: withCode(analysis.previous[key]) })}</span>
      </span>
    );
  };
  const marks = (flags: KpiFlags): KpiMark[] =>
    flags.provisional ? [{ text: t('dashboard.kpi.provisional') }] : [];
  return (
    <div className={styles.kpis}>
      <KpiGroup label={t('dashboard.kpi.summary')} columns={3}>
        <KpiCard
          label={label('result')}
          value={amount(kpis.result.amount)}
          unit={currency}
          marks={marks(kpis.result)}
          accent
        >
          {change('result')}
          <KpiDetail label={t('dashboard.kpi.class8')} value={withCode(kpis.result.class8Net)} />
          <KpiNote>{t('dashboard.kpi.resultNote')}</KpiNote>
        </KpiCard>
        <KpiCard
          label={label('revenue')}
          value={amount(kpis.revenue.amount)}
          unit={currency}
          marks={marks(kpis.revenue)}
        >
          {change('revenue')}
          <KpiNote>{t('dashboard.kpi.revenueNote')}</KpiNote>
        </KpiCard>
        <KpiCard
          label={label('expenses')}
          value={amount(kpis.expenses.amount)}
          unit={currency}
          marks={marks(kpis.expenses)}
        >
          {change('expenses')}
          <KpiNote>{t('dashboard.kpi.expensesNote')}</KpiNote>
        </KpiCard>
        <KpiCard
          label={label('receivables')}
          value={amount(kpis.receivables.amount)}
          unit={currency}
          marks={marks(kpis.receivables)}
        >
          {change('receivables')}
          <KpiDetail
            label={t('dashboard.kpi.customerAdvances')}
            value={withCode(kpis.receivables.customerAdvances)}
          />
          <KpiNote>{t('dashboard.kpi.receivablesNote')}</KpiNote>
        </KpiCard>
        <KpiCard
          label={label('payables')}
          value={amount(kpis.payables.amount)}
          unit={currency}
          marks={marks(kpis.payables)}
        >
          {change('payables')}
          <KpiDetail
            label={t('dashboard.kpi.supplierAdvances')}
            value={withCode(kpis.payables.supplierAdvances)}
          />
          <KpiNote>{t('dashboard.kpi.payablesNote')}</KpiNote>
        </KpiCard>
        <KpiCard
          label={label('treasury')}
          value={amount(kpis.treasury.amount)}
          unit={currency}
          marks={marks(kpis.treasury)}
        >
          {change('treasury')}
          <KpiDetail
            label={t('dashboard.kpi.treasuryCredits')}
            value={withCode(kpis.treasury.treasuryCredits)}
          />
          <KpiDetail
            label={t('dashboard.kpi.netTreasury')}
            value={withCode(kpis.treasury.netTreasury)}
          />
          <KpiNote>{t('dashboard.kpi.treasuryNote')}</KpiNote>
        </KpiCard>
      </KpiGroup>
      <p className={styles.footnote}>{t('dashboard.kpi.scope')}</p>
    </div>
  );
}
