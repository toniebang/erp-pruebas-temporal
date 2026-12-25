import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import {
  ACTIVITY_MONTH_TYPES,
  type ActivityAction,
  type ActivityItem as Item,
  type ActivityObjectType,
} from '../api/dashboardContract';
import { Button } from '../components/Button';
import { QueryBoundary } from '../components/QueryBoundary';
import { SafeText } from '../components/SafeText';
import { useDashboardActivity } from '../data/dashboardQueries';
import { entryPath } from '../entries/links';
import { useFormat } from '../format/useFormat';
import { partyPath } from '../parties/links';
import { purchaseInvoicePath } from '../purchases/links';
import { salesInvoicePath } from '../sales/links';
import styles from './Dashboard.module.css';

/** Texto de cada acción por tipo de documento (la lista blanca del backend). */
const ACTION_TEXT = {
  journal_entry: {
    create: 'dashboard.activity.actions.journal_entry.create',
    reverse: 'dashboard.activity.actions.journal_entry.reverse',
  },
  sales_invoice: {
    create: 'dashboard.activity.actions.sales_invoice.create',
    update: 'dashboard.activity.actions.sales_invoice.update',
    delete: 'dashboard.activity.actions.sales_invoice.delete',
    issue: 'dashboard.activity.actions.sales_invoice.issue',
  },
  purchase_invoice: {
    create: 'dashboard.activity.actions.purchase_invoice.create',
    update: 'dashboard.activity.actions.purchase_invoice.update',
    delete: 'dashboard.activity.actions.purchase_invoice.delete',
    register: 'dashboard.activity.actions.purchase_invoice.register',
  },
  party: {
    create: 'dashboard.activity.actions.party.create',
    update: 'dashboard.activity.actions.party.update',
  },
  account: {
    create: 'dashboard.activity.actions.account.create',
    update: 'dashboard.activity.actions.account.update',
  },
  journal: {
    create: 'dashboard.activity.actions.journal.create',
    update: 'dashboard.activity.actions.journal.update',
  },
  fiscal_year: { create: 'dashboard.activity.actions.fiscal_year.create' },
  period: {},
  // Nómina: el texto depende también del matiz (`payrollText`).
  employee: {},
  incident: {},
  advance: {},
  advance_movement: {},
  vacation: {},
  payroll_month: {},
  payroll_approval: {},
  salary_reversal: {},
  payroll_settings: {},
} as const satisfies Record<ActivityObjectType, Partial<Record<ActivityAction, string>>>;

type ActionTextKey = {
  [K in keyof typeof ACTION_TEXT]: (typeof ACTION_TEXT)[K][keyof (typeof ACTION_TEXT)[K]];
}[keyof typeof ACTION_TEXT];

/** Pantalla de nómina de cada tipo (D-248). */
const PAYROLL_PATH: Partial<Record<ActivityObjectType, string>> = {
  employee: '/payroll/employees',
  vacation: '/payroll/employees',
  incident: '/payroll/incidents',
  advance: '/payroll/advances',
  advance_movement: '/payroll/advances',
  payroll_month: '/payroll/monthly',
  payroll_approval: '/payroll/monthly',
  salary_reversal: '/payroll/monthly',
  payroll_settings: '/payroll/monthly',
};

/** Textos de nómina por «tipo.acción» o «tipo.matiz». */
const PAYROLL_TEXT = {
  'employee.created': 'dashboard.activity.payroll.employee.created',
  'employee.conditions': 'dashboard.activity.payroll.employee.conditions',
  'employee.register': 'dashboard.activity.payroll.employee.register',
  'employee.renew': 'dashboard.activity.payroll.employee.renew',
  'employee.terminate': 'dashboard.activity.payroll.employee.terminate',
  'employee.rehire': 'dashboard.activity.payroll.employee.rehire',
  'employee.void': 'dashboard.activity.payroll.employee.void',
  'incident.create': 'dashboard.activity.payroll.incident.create',
  'incident.createApproved': 'dashboard.activity.payroll.incident.createApproved',
  'incident.pending': 'dashboard.activity.payroll.incident.pending',
  'incident.approved': 'dashboard.activity.payroll.incident.approved',
  'incident.rejected': 'dashboard.activity.payroll.incident.rejected',
  'incident.cancelled': 'dashboard.activity.payroll.incident.cancelled',
  'advance.advance': 'dashboard.activity.payroll.advance.advance',
  'advance.loan': 'dashboard.activity.payroll.advance.loan',
  'advance_movement.repay': 'dashboard.activity.payroll.advance_movement.repay',
  'advance_movement.correct': 'dashboard.activity.payroll.advance_movement.correct',
  'advance_movement.cancel': 'dashboard.activity.payroll.advance_movement.cancel',
  'vacation.create': 'dashboard.activity.payroll.vacation.create',
  'payroll_month.create': 'dashboard.activity.payroll.payroll_month.create',
  'payroll_approval.create': 'dashboard.activity.payroll.payroll_approval.create',
  'payroll_approval.update': 'dashboard.activity.payroll.payroll_approval.update',
  'salary_reversal.create': 'dashboard.activity.payroll.salary_reversal.create',
  'payroll_settings.create': 'dashboard.activity.payroll.payroll_settings.create',
} as const;
type PayrollTextKey = (typeof PAYROLL_TEXT)[keyof typeof PAYROLL_TEXT];

const PERIOD_TEXT = {
  open: 'dashboard.activity.period.open',
  locked: 'dashboard.activity.period.locked',
  closed: 'dashboard.activity.period.closed',
  unknown: 'dashboard.activity.period.unknown',
} as const;
type PeriodTextKey = (typeof PERIOD_TEXT)[keyof typeof PERIOD_TEXT];

/** Clave del texto de un cambio de nómina: por acción y, si lo hay, por matiz. */
function payrollTextKey(item: Item): PayrollTextKey | null {
  const name = payrollTextName(item);
  return name === null
    ? null
    : ((PAYROLL_TEXT as Record<string, PayrollTextKey | undefined>)[name] ?? null);
}

function payrollTextName(item: Item): string | null {
  if (!(item.objectType in PAYROLL_PATH)) return null;
  if (item.objectType === 'employee')
    return item.action === 'delete' ? 'employee.void' : `employee.${item.status ?? 'conditions'}`;
  if (item.objectType === 'incident')
    return item.action === 'create'
      ? item.status === 'approved'
        ? 'incident.createApproved'
        : 'incident.create'
      : `incident.${item.status ?? 'pending'}`;
  if (item.objectType === 'advance' || item.objectType === 'advance_movement')
    return `${item.objectType}.${item.status ?? 'advance'}`;
  return `${item.objectType}.${item.action}`;
}

/** Pantalla del documento, si se puede abrir (un borrador borrado ya no existe). */
function documentPath(item: Item): string | null {
  if (item.action === 'delete') return null;
  const payroll = PAYROLL_PATH[item.objectType];
  if (payroll) return payroll;
  if (item.objectType === 'fiscal_year' || item.objectType === 'period') return '/periods';
  if (item.objectId === null) return null;
  switch (item.objectType) {
    case 'journal_entry':
      return entryPath(item.objectId);
    case 'sales_invoice':
      return salesInvoicePath(item.objectId);
    case 'purchase_invoice':
      return purchaseInvoicePath(item.objectId);
    case 'party':
      return partyPath(item.objectId);
    default:
      return null;
  }
}

/** Un movimiento: quién, qué hizo y sobre qué documento, y cuándo (docs/dashboard.md §4.12). */
export function ActivityEntry({ item }: { item: Item }) {
  const { t } = useTranslation();
  const format = useFormat();
  const actionKey = (
    ACTION_TEXT[item.objectType] as Partial<Record<ActivityAction, ActionTextKey>>
  )[item.action];
  const payrollKey = payrollTextKey(item);
  const what = payrollKey
    ? t(payrollKey)
    : item.objectType === 'period' || actionKey === undefined
      ? t(
          (PERIOD_TEXT as Record<string, PeriodTextKey | undefined>)[item.status ?? ''] ??
            PERIOD_TEXT.unknown,
        )
      : t(actionKey);
  const reference =
    item.reference === null
      ? null
      : item.objectType === 'fiscal_year'
        ? item.reference
            .split('/')
            .map((date) => (/^\d{4}-\d{2}-\d{2}$/.test(date) ? format.date(date) : date))
            .join(' – ')
        : ACTIVITY_MONTH_TYPES.includes(item.objectType) && /^\d{4}-\d{2}$/.test(item.reference)
          ? format.month(`${item.reference}-01`)
          : item.reference;
  const path = documentPath(item);
  // Sin nombre: el email (solo de miembros activos) o, de un antiguo miembro, «Antiguo
  // usuario» (el servidor no envía su email).
  const name =
    item.user.fullName.trim() !== ''
      ? item.user.fullName
      : (item.user.email ?? t('dashboard.activity.formerUser'));
  return (
    <li className={styles.activityItem}>
      <span className={styles.activityWho}>
        <SafeText text={name} />
      </span>
      <span>
        {what}
        {reference !== null && (
          <>
            {' '}
            {path ? (
              <Link to={path} className={styles.code}>
                <SafeText text={reference} />
              </Link>
            ) : (
              <span className={styles.code}>
                <SafeText text={reference} />
              </span>
            )}
          </>
        )}
        {reference === null && path && (
          <>
            {' · '}
            <Link to={path}>{t('dashboard.activity.open')}</Link>
          </>
        )}
      </span>
      <time className={styles.rowHint} dateTime={item.createdAt}>
        {format.dateTime(item.createdAt)}
      </time>
    </li>
  );
}

/**
 * Columna «Actividad del equipo» (D-187), solo para administradores (P-C1): los últimos
 * movimientos de los demás usuarios, de 20 en 20 con «Cargar más».
 */
export function ActivityColumn({ companyId }: { companyId: string }) {
  const { t } = useTranslation();
  const titleId = useId();
  const query = useDashboardActivity(companyId, true);
  return (
    <aside className={styles.activity} aria-labelledby={titleId}>
      <h2 id={titleId} className={styles.blockTitle}>
        {t('dashboard.activity.title')}
      </h2>
      <p className={styles.muted}>{t('dashboard.activity.intro')}</p>
      <QueryBoundary
        query={query}
        loadingText={t('dashboard.activity.loading')}
        errorTitle={t('dashboard.activity.error')}
      >
        {(data) => {
          const items = data.pages.flatMap((page) => page.results);
          return items.length === 0 ? (
            <p className={styles.muted}>{t('dashboard.activity.empty')}</p>
          ) : (
            <>
              <ul role="list" className={styles.activityList}>
                {items.map((item) => (
                  <ActivityEntry key={item.id} item={item} />
                ))}
              </ul>
              {query.hasNextPage && (
                <Button
                  onClick={() => void query.fetchNextPage()}
                  disabled={query.isFetchingNextPage}
                >
                  {query.isFetchingNextPage
                    ? t('dashboard.activity.loadingMore')
                    : t('dashboard.activity.more')}
                </Button>
              )}
              {query.isFetchNextPageError && (
                <p className={styles.error} role="alert">
                  {t('dashboard.activity.moreError')}
                </p>
              )}
            </>
          );
        }}
      </QueryBoundary>
      <p className={styles.footnote}>{t('dashboard.activity.privacy')}</p>
    </aside>
  );
}
