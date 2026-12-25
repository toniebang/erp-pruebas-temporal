import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';
import type { CompanyMembership } from '../api/contract';
import type { Dashboard, DashboardWindow } from '../api/dashboardContract';
import { Icon } from '../components/Icon';
import { Notice } from '../components/Notice';
import { PageHeader } from '../components/PageHeader';
import { QueryBoundary } from '../components/QueryBoundary';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { useDashboard, useRefreshDashboard } from '../data/dashboardQueries';
import { useFormat } from '../format/useFormat';
import { useShortcut } from '../layout/useShortcut';
import { ActivityColumn } from './ActivityColumn';
import styles from './Dashboard.module.css';
import { DashboardKpis } from './DashboardKpis';
import { DashboardTasks } from './DashboardTasks';
import { ExpensesChart } from './ExpensesChart';
import { LatestEntries } from './LatestEntries';
import { MonthlyChart } from './MonthlyChart';
import { PeriodStrip } from './PeriodStrip';
import { PRIVACY_SHORTCUT, usePrivacyMode } from './usePrivacyMode';

/**
 * Inicio con el dashboard (función C, docs/dashboard.md) para quien tiene acceso (P-C2):
 * cifras del ejercicio en curso (P-C4) y, para los administradores, la columna de
 * actividad (P-C1). Con las cifras ocultas (D-188) los importes, los gráficos y la
 * actividad salen del DOM: no solo se tapan; de los últimos asientos quedan solo el
 * número y la fecha (B6).
 */
export function DashboardHome() {
  const company = useCompany();
  // `key`: si la sesión pasa a otra empresa, nada de la anterior queda en la pantalla.
  return <DashboardScreen key={company.id} company={company} />;
}

function DashboardScreen({ company }: { company: CompanyMembership }) {
  const { t } = useTranslation();
  const format = useFormat();
  const [params, setParams] = useSearchParams();
  const selected = params.get('window');
  const period: DashboardWindow =
    selected === 'quarter' || selected === 'month' ? selected : 'year';
  function setPeriod(key: DashboardWindow) {
    const next = new URLSearchParams(params);
    if (key === 'year') next.delete('window');
    else next.set('window', key);
    setParams(next, { replace: true });
  }
  const query = useDashboard(company, period);
  const analysis = query.data?.year?.analysis;
  const previous = analysis?.previous;
  const { refreshing, refresh } = useRefreshDashboard(company.id);
  const [hidden, toggle] = usePrivacyMode();
  useShortcut(PRIVACY_SHORTCUT, toggle);
  const refreshLabel = refreshing ? t('dashboard.refreshing') : t('dashboard.refresh');
  const privacyLabel = hidden ? t('dashboard.privacy.show') : t('dashboard.privacy.hide');
  const shortcut = [t('keys.ctrl'), t('keys.shift'), t('keys.h')].join('+');
  const showActivity = can(company.role, 'manageDashboard');
  const data = query.data;
  const yearLabel = data?.year
    ? data.year.startDate.slice(0, 4) === data.year.endDate.slice(0, 4)
      ? t('company.fiscalYear', { year: data.year.startDate.slice(0, 4) })
      : t('company.fiscalYearSpan', {
          startYear: data.year.startDate.slice(0, 4),
          endYear: data.year.endDate.slice(0, 4),
        })
    : null;
  const title =
    yearLabel === null ? t('dashboard.title') : t('dashboard.titleYear', { year: yearLabel });

  return (
    <section className={styles.page} data-activity={showActivity || undefined}>
      <div className={styles.main}>
        <PageHeader
          title={title}
          {...(data ? { intro: t('dashboard.intro', { date: format.date(data.today) }) } : {})}
          actions={
            <div className={styles.actions}>
              <button
                type="button"
                className={styles.headerButton}
                title={refreshLabel}
                aria-label={refreshLabel}
                disabled={refreshing}
                aria-busy={refreshing}
                onClick={() => void refresh()}
              >
                <Icon name="refresh" size={18} />
              </button>
              <button
                type="button"
                className={styles.headerButton}
                title={privacyLabel + ' (' + shortcut + ')'}
                aria-label={privacyLabel}
                aria-pressed={hidden}
                aria-keyshortcuts="Control+Shift+H"
                onClick={toggle}
              >
                <Icon name={hidden ? 'show' : 'hide'} size={18} />
              </button>
            </div>
          }
        />
        <p className="visually-hidden" role="status" aria-live="polite">
          {hidden ? t('dashboard.privacy.announceHidden') : ''}
        </p>
        {(data?.year || period !== 'year') && (
          <div className={styles.periodBar}>
            <div
              role="group"
              aria-label={t('dashboard.range.label')}
              className={styles.periodChoices}
            >
              {(['year', 'quarter', 'month'] as const).map((key) => (
                <button
                  type="button"
                  key={key}
                  aria-pressed={key === period}
                  onClick={() => setPeriod(key)}
                >
                  {t(`dashboard.range.${key}`)}
                </button>
              ))}
            </div>
            {analysis && data && (
              <span>
                {format.date(analysis.startDate)} – {format.date(data.today)} ·{' '}
                {previous
                  ? t('dashboard.range.vs', {
                      from: format.date(previous.startDate),
                      to: format.date(previous.endDate),
                    })
                  : t('dashboard.range.none')}
              </span>
            )}
          </div>
        )}
        <QueryBoundary
          query={query}
          loadingText={t('dashboard.loading')}
          errorTitle={t('dashboard.error')}
        >
          {(dashboard) => <DashboardBody dashboard={dashboard} hidden={hidden} />}
        </QueryBoundary>
      </div>
      {showActivity &&
        (hidden ? (
          <aside className={styles.activity} aria-label={t('dashboard.activity.title')}>
            <Veil />
          </aside>
        ) : (
          <ActivityColumn companyId={company.id} />
        ))}
    </section>
  );
}

/** Velo neutro en el lugar de las cifras ocultas. */
function Veil() {
  const { t } = useTranslation();
  return (
    <div className={styles.veil}>
      <Icon name="hide" size={20} />
      <p>
        <strong>{t('dashboard.privacy.hidden')}</strong>
      </p>
      <p>{t('dashboard.privacy.hiddenText')}</p>
    </div>
  );
}

function DashboardBody({ dashboard, hidden }: { dashboard: Dashboard; hidden: boolean }) {
  const { t } = useTranslation();
  const { year, currency } = dashboard;
  if (year === null) {
    return (
      <Notice variant="warning">
        {t('dashboard.noYear')} <Link to="/periods">{t('dashboard.noYearLink')}</Link>
      </Notice>
    );
  }
  return (
    <>
      {hidden ? (
        <Veil />
      ) : (
        <>
          <DashboardKpis
            analysis={year.analysis}
            today={dashboard.today}
            kpis={year.kpis}
            currency={currency}
          />
          <div className={styles.charts}>
            <MonthlyChart months={year.monthly} currency={currency} />
            <ExpensesChart expenses={year.expensesByNature} currency={currency} />
          </div>
        </>
      )}
      <div className={styles.bottom}>
        <PeriodStrip yearId={year.id} yearEnd={year.endDate} periods={year.periods.items} />
        <LatestEntries entries={year.latestEntries} hidden={hidden} />
        <DashboardTasks yearId={year.id} status={year.tasks} />
      </div>
    </>
  );
}
