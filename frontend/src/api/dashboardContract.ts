/**
 * Contrato del dashboard de Inicio (función C, docs/dashboard.md). Único módulo que
 * conoce sus nombres de campo.
 *
 * `GET /api/dashboard/` (sin parámetros; 403 sin acceso), backend/apps/accounting/
 * dashboard_views.py:
 *   { currency, last_posting_number, last_registration_number, generated_at, today,
 *     fiscal_year: { id, start_date, end_date } | null,
 *     kpis: { result: { amount, class_8_net, provisional },
 *             revenue, expenses: { amount, provisional },
 *             receivables: { amount, customer_advances, … }, payables: { amount,
 *             supplier_advances, … }, treasury: { amount, treasury_credits, net_treasury,
 *             … } } | null,
 *     monthly: [{ month: "AAAA-MM", revenue, expenses, future }] | null,
 *     expenses_by_nature: { groups: [{ code, name, amount }], others, others_count,
 *                           total } | null,
 *     periods: { items: [{ id, label, start_date, end_date,
 *                status, close_deadline, close_overdue }] } | null,
 *     latest_entries: [{ id, number, registration_number, fiscal_year: { id, start_date,
 *                      end_date }, date, description, reversal_of, reversal_of_number }]
 *                     | null,
 *     tasks: resumen de close-status (sin items, page, pages ni difference) | null }
 *   Sin ejercicio en curso, todos los bloques llegan a null (y solo entonces).
 *   Importes en texto con los decimales de la moneda base: nunca pasan por `number`.
 *
 * `GET /api/dashboard/activity/?before=<id>` (solo administradores, P-C1),
 * backend/apps/core/dashboard_activity.py:
 *   { results: [{ id, user: { id, full_name, email | null }, action, object_type, object_id,
 *                 reference, status, created_at }], next_before }
 *
 * Las comprobaciones de cuadre (resultado = productos − cargas + clase 8, la serie mensual
 * suma los KPI 2 y 3, los grupos y el «Resto» suman las cargas, tesorería neta) son las de
 * docs/dashboard.md §4 y §7.3, con aritmética decimal: si no cuadran, el contrato está roto.
 */
import { parseStatus, type Status } from '../closing/closeStatus';
import { compareDecimals, subtractDecimals, sumDecimals } from '../format/decimalMath';
import { isZeroAmount } from '../format/decimalText';
import {
  CURRENCY_CODE,
  ContractError,
  isRecord,
  PERIOD_STATUSES,
  type PeriodStatus,
  requireArray,
  requireBoolean,
  requireDate,
  requireDecimal,
  requireInteger,
  requireRecord,
  requireString,
} from './contract';
import { parseSnapshot, positiveId, type ReportSnapshot } from './entryContract';
import { isIsoInstant } from './usersContract';

/** Últimos asientos que envía el servidor (`LATEST_ENTRIES`). */
export const DASHBOARD_LATEST_ENTRIES = 5;
/** Barras de «Gastos por naturaleza» antes del «Resto» (`EXPENSE_GROUPS_SHOWN`). */
export const DASHBOARD_EXPENSE_GROUPS = 6;
/** Página de la columna de actividad (`ACTIVITY_PAGE_SIZE`). */
export const ACTIVITY_PAGE_SIZE = 20;

/** Marca de una cifra: la interfaz la rotula («Provisional»). */
export interface KpiFlags {
  provisional: boolean;
}

export interface DashboardKpis {
  result: KpiFlags & { amount: string; class8Net: string };
  revenue: KpiFlags & { amount: string };
  expenses: KpiFlags & { amount: string };
  receivables: KpiFlags & { amount: string; customerAdvances: string };
  payables: KpiFlags & { amount: string; supplierAdvances: string };
  treasury: KpiFlags & { amount: string; treasuryCredits: string; netTreasury: string };
}

export interface MonthAmounts {
  /** Primer día del mes, ISO («2026-03-01»). */
  month: string;
  revenue: string;
  expenses: string;
  /** Mes posterior al de hoy: a cero y atenuado. */
  future: boolean;
}

export interface ExpenseGroup {
  /** Grupo de nivel 2 («62»). */
  code: string;
  /** Nombre de la cuenta del grupo; vacío si no existe en el plan. */
  name: string;
  amount: string;
}

export interface ExpensesByNature {
  groups: ExpenseGroup[];
  /** «Resto» (grupos a partir del 7.º y cuentas de la clase 6 sin grupo de 2 dígitos);
   * null si no hay ninguno. */
  others: string | null;
  othersCount: number;
  total: string;
}

export interface DashboardPeriod {
  id: string;
  label: string;
  startDate: string;
  endDate: string;
  status: PeriodStatus;
  closeDeadline: string;
  closeOverdue: boolean;
}

export interface DashboardEntry {
  id: string;
  number: string;
  /** Número de registro: vuelve a 1 en cada ejercicio. */
  registrationNumber: number;
  fiscalYear: { id: string; startDate: string; endDate: string };
  date: string;
  description: string;
  reversalOfId: string | null;
  reversalOfNumber: string | null;
}

export type DashboardWindow = 'year' | 'quarter' | 'month';
export interface DashboardAnalysis {
  window: DashboardWindow;
  startDate: string;
  previous: ({ startDate: string; endDate: string } & Record<keyof DashboardKpis, string>) | null;
}

function parseAnalysis(
  body: Record<string, unknown>,
  first: string,
  today: string,
  window: DashboardWindow,
): DashboardAnalysis {
  if (body['analysis'] === undefined && window === 'year')
    return { window, startDate: first, previous: null };
  const raw = requireRecord(body, 'analysis');
  check(raw['window'] === window);
  const startDate = requireDate(raw, 'start_date');
  check(first <= startDate && startDate <= today && (window !== 'year' || first === startDate));
  if (raw['previous'] === null) return { window, startDate, previous: null };
  const p = requireRecord(raw, 'previous');
  const previous = {
    startDate: requireDate(p, 'start_date'),
    endDate: requireDate(p, 'end_date'),
    result: requireDecimal(p, 'result'),
    revenue: requireDecimal(p, 'revenue'),
    expenses: requireDecimal(p, 'expenses'),
    receivables: requireDecimal(p, 'receivables'),
    payables: requireDecimal(p, 'payables'),
    treasury: requireDecimal(p, 'treasury'),
  };
  check(previous.startDate <= previous.endDate && previous.endDate < startDate);
  return { window, startDate, previous };
}

/** Cifras del ejercicio en curso. */
export interface DashboardYear {
  analysis: DashboardAnalysis;
  id: string;
  startDate: string;
  endDate: string;
  kpis: DashboardKpis;
  monthly: MonthAmounts[];
  expensesByNature: ExpensesByNature;
  periods: { items: DashboardPeriod[] };
  latestEntries: DashboardEntry[];
  tasks: Status;
}

export interface Dashboard {
  currency: string;
  snapshot: ReportSnapshot;
  /** Hoy en el servidor (Malabo). */
  today: string;
  /** null: no hay ejercicio en curso (aviso sin cifras). */
  year: DashboardYear | null;
}

function check(ok: boolean): asserts ok {
  if (!ok) throw new ContractError('Datos incoherentes en el dashboard');
}

const BLOCKS = [
  'kpis',
  'monthly',
  'expenses_by_nature',
  'periods',
  'latest_entries',
  'tasks',
] as const;

function flags(raw: Record<string, unknown>): KpiFlags {
  return {
    provisional: requireBoolean(raw, 'provisional'),
  };
}

function kpi(kpis: Record<string, unknown>, key: string) {
  const raw = requireRecord(kpis, key);
  return { raw, base: { amount: requireDecimal(raw, 'amount'), ...flags(raw) } };
}

const same = (a: string, b: string) => compareDecimals(a, b) === 0;

function parseKpis(raw: Record<string, unknown>): DashboardKpis {
  const result = kpi(raw, 'result');
  const receivables = kpi(raw, 'receivables');
  const payables = kpi(raw, 'payables');
  const treasury = kpi(raw, 'treasury');
  const kpis: DashboardKpis = {
    result: { ...result.base, class8Net: requireDecimal(result.raw, 'class_8_net') },
    revenue: kpi(raw, 'revenue').base,
    expenses: kpi(raw, 'expenses').base,
    receivables: {
      ...receivables.base,
      customerAdvances: requireDecimal(receivables.raw, 'customer_advances'),
    },
    payables: {
      ...payables.base,
      supplierAdvances: requireDecimal(payables.raw, 'supplier_advances'),
    },
    treasury: {
      ...treasury.base,
      treasuryCredits: requireDecimal(treasury.raw, 'treasury_credits'),
      netTreasury: requireDecimal(treasury.raw, 'net_treasury'),
    },
  };
  // KPI 1 = KPI 2 − KPI 3 + neto de la clase 8; tesorería neta = tesorería − créditos (56).
  check(
    same(
      kpis.result.amount,
      sumDecimals([
        subtractDecimals(kpis.revenue.amount, kpis.expenses.amount),
        kpis.result.class8Net,
      ]),
    ),
  );
  check(
    same(
      kpis.treasury.netTreasury,
      subtractDecimals(kpis.treasury.amount, kpis.treasury.treasuryCredits),
    ),
  );
  return kpis;
}

/** «AAAA-MM» del primer día de un mes ISO. */
function monthOf(isoDate: string): string {
  return isoDate.slice(0, 7);
}

/** Meses de `start` a `end` (ambos «AAAA-MM-DD»), como `_months` del backend. */
function monthsBetween(start: string, end: string): string[] {
  const months: string[] = [];
  let year = Number(start.slice(0, 4));
  let month = Number(start.slice(5, 7));
  const last = monthOf(end);
  for (let guard = 0; guard < 240; guard += 1) {
    const current = `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}`;
    months.push(current);
    if (current >= last) break;
    month += 1;
    if (month > 12) {
      month = 1;
      year += 1;
    }
  }
  return months;
}

function parseMonthly(
  raw: unknown[],
  year: { startDate: string; endDate: string },
  today: string,
  kpis: DashboardKpis,
): MonthAmounts[] {
  const expected = monthsBetween(year.startDate, year.endDate);
  check(raw.length === expected.length);
  const months = raw.map((item, index) => {
    check(isRecord(item));
    const month = requireString(item, 'month');
    check(month === expected[index]);
    const row: MonthAmounts = {
      month: `${month}-01`,
      revenue: requireDecimal(item, 'revenue'),
      expenses: requireDecimal(item, 'expenses'),
      future: requireBoolean(item, 'future'),
    };
    check(row.future === month > monthOf(today));
    check(!row.future || (isZeroAmount(row.revenue) && isZeroAmount(row.expenses)));
    return row;
  });
  // La suma de los meses es la de los KPI 2 y 3 (docs/dashboard.md §4.7).
  check(same(sumDecimals(months.map((m) => m.revenue)), kpis.revenue.amount));
  check(same(sumDecimals(months.map((m) => m.expenses)), kpis.expenses.amount));
  return months;
}

function parseExpenses(raw: Record<string, unknown>, kpis: DashboardKpis): ExpensesByNature {
  const codes = new Set<string>();
  const groups = requireArray(raw, 'groups').map((item) => {
    check(isRecord(item));
    const code = requireString(item, 'code');
    // Siempre grupo de nivel 2: una cuenta «6» sin grupo va al «Resto» (nunca barra «6»).
    check(/^6\d$/.test(code) && !codes.has(code));
    codes.add(code);
    return { code, name: requireString(item, 'name'), amount: requireDecimal(item, 'amount') };
  });
  const others = raw['others'] === null ? null : requireDecimal(raw, 'others');
  const othersCount = requireInteger(raw, 'others_count');
  const total = requireDecimal(raw, 'total');
  check(groups.length <= DASHBOARD_EXPENSE_GROUPS && othersCount >= 0);
  check((others === null) === (othersCount === 0));
  // Con menos de 6 grupos también puede haber «Resto»: el de las cuentas de la clase 6
  // sin grupo de 2 dígitos (la cuenta «6»), que cuenta como un elemento.
  // Grupos más «Resto» = KPI 3 (docs/dashboard.md §4.8).
  check(same(total, kpis.expenses.amount));
  check(same(sumDecimals([...groups.map((g) => g.amount), others ?? '0']), total));
  return { groups, others, othersCount, total };
}

function isPeriodStatus(value: unknown): value is PeriodStatus {
  return typeof value === 'string' && (PERIOD_STATUSES as readonly string[]).includes(value);
}

function parsePeriods(
  raw: Record<string, unknown>,
  year: { startDate: string; endDate: string },
): DashboardYear['periods'] {
  const ids = new Set<string>();
  let previousEnd = '';
  const items = requireArray(raw, 'items').map((item) => {
    check(isRecord(item));
    const status = item['status'];
    check(isPeriodStatus(status));
    const period: DashboardPeriod = {
      id: positiveId(item, 'id'),
      label: requireString(item, 'label'),
      startDate: requireDate(item, 'start_date'),
      endDate: requireDate(item, 'end_date'),
      status,
      closeDeadline: requireDate(item, 'close_deadline'),
      closeOverdue: requireBoolean(item, 'close_overdue'),
    };
    check(
      !ids.has(period.id) &&
        period.startDate <= period.endDate &&
        period.startDate > previousEnd &&
        period.startDate >= year.startDate &&
        period.endDate <= year.endDate &&
        // Un periodo cerrado nunca está vencido (D-055).
        !(period.closeOverdue && status === 'closed'),
    );
    ids.add(period.id);
    previousEnd = period.endDate;
    return period;
  });
  return { items };
}

function nonEmpty(record: Record<string, unknown>, key: string): string {
  const value = requireString(record, key);
  check(value.trim() !== '');
  return value;
}

function parseEntry(raw: unknown): DashboardEntry {
  check(isRecord(raw));
  const fiscalYear = requireRecord(raw, 'fiscal_year');
  const reversalOfId = raw['reversal_of'] === null ? null : positiveId(raw, 'reversal_of');
  const reversalOfNumber =
    raw['reversal_of_number'] === null ? null : nonEmpty(raw, 'reversal_of_number');
  check((reversalOfId === null) === (reversalOfNumber === null));
  const entry: DashboardEntry = {
    id: positiveId(raw, 'id'),
    number: nonEmpty(raw, 'number'),
    registrationNumber: requireInteger(raw, 'registration_number'),
    fiscalYear: {
      id: positiveId(fiscalYear, 'id'),
      startDate: requireDate(fiscalYear, 'start_date'),
      endDate: requireDate(fiscalYear, 'end_date'),
    },
    date: requireDate(raw, 'date'),
    description: requireString(raw, 'description'),
    reversalOfId,
    reversalOfNumber,
  };
  check(
    entry.registrationNumber > 0 &&
      entry.fiscalYear.startDate <= entry.date &&
      entry.date <= entry.fiscalYear.endDate,
  );
  return entry;
}

export function parseDashboard(
  body: unknown,
  currency: string,
  window: DashboardWindow = 'year',
): Dashboard {
  check(isRecord(body));
  const bodyCurrency = requireString(body, 'currency');
  check(CURRENCY_CODE.test(bodyCurrency) && bodyCurrency === currency);
  const snapshot = parseSnapshot(body);
  const today = requireDate(body, 'today');
  const base = { currency: bodyCurrency, snapshot, today };
  if (body['fiscal_year'] === null) {
    // Sin ejercicio en curso: ninguna cifra.
    check(BLOCKS.every((key) => body[key] === null));
    return { ...base, year: null };
  }
  const rawYear = requireRecord(body, 'fiscal_year');
  const year = {
    id: positiveId(rawYear, 'id'),
    startDate: requireDate(rawYear, 'start_date'),
    endDate: requireDate(rawYear, 'end_date'),
  };
  // El ejercicio en curso contiene hoy (P-C4).
  check(year.startDate <= today && today <= year.endDate);
  const analysis = parseAnalysis(body, year.startDate, today, window);
  const kpis = parseKpis(requireRecord(body, 'kpis'));
  const latestEntries = requireArray(body, 'latest_entries').map(parseEntry);
  check(latestEntries.length <= DASHBOARD_LATEST_ENTRIES);
  check(new Set(latestEntries.map((e) => e.id)).size === latestEntries.length);
  return {
    ...base,
    year: {
      ...year,
      kpis,
      analysis,
      monthly: parseMonthly(
        requireArray(body, 'monthly'),
        window === 'year' ? year : { startDate: analysis.startDate, endDate: today },
        today,
        kpis,
      ),
      expensesByNature: parseExpenses(requireRecord(body, 'expenses_by_nature'), kpis),
      periods: parsePeriods(requireRecord(body, 'periods'), year),
      latestEntries,
      tasks: parseStatus(body['tasks'], year.id, { summary: true }),
    },
  };
}

// ------------------------------------------------------------------- actividad

/** Tipos de documento de la columna de actividad (`ACTIVITY_TYPES` del backend). */
export const ACTIVITY_OBJECT_TYPES = [
  'journal_entry',
  'sales_invoice',
  'purchase_invoice',
  'party',
  'account',
  'journal',
  'fiscal_year',
  'period',
  // Nómina (D-248).
  'employee',
  'incident',
  'advance',
  'advance_movement',
  'vacation',
  'payroll_month',
  'payroll_approval',
  'salary_reversal',
  'payroll_settings',
] as const;
export type ActivityObjectType = (typeof ACTIVITY_OBJECT_TYPES)[number];

/** Acciones de la auditoría que puede mostrar la columna. */
export const ACTIVITY_ACTIONS = [
  'create',
  'update',
  'delete',
  'reverse',
  'issue',
  'register',
] as const;
export type ActivityAction = (typeof ACTIVITY_ACTIONS)[number];

/** Acciones de cada tipo (lista blanca del backend): otra combinación rompe el contrato. */
export const ACTIVITY_ALLOWED: Record<ActivityObjectType, readonly ActivityAction[]> = {
  journal_entry: ['create', 'reverse'],
  sales_invoice: ['create', 'update', 'delete', 'issue'],
  purchase_invoice: ['create', 'update', 'delete', 'register'],
  party: ['create', 'update'],
  account: ['create', 'update'],
  journal: ['create', 'update'],
  fiscal_year: ['create'],
  period: ['update'],
  employee: ['create', 'delete'],
  incident: ['create', 'update'],
  advance: ['create'],
  advance_movement: ['create'],
  vacation: ['create'],
  payroll_month: ['create'],
  payroll_approval: ['create', 'update'],
  salary_reversal: ['create'],
  payroll_settings: ['create'],
};

/** Matiz del texto que admite cada tipo (`_status` del backend); los demás, null. */
export const ACTIVITY_STATUSES: Partial<Record<ActivityObjectType, readonly string[]>> = {
  period: PERIOD_STATUSES,
  employee: ['created', 'conditions', 'register', 'renew', 'terminate', 'rehire'],
  incident: ['pending', 'approved', 'rejected', 'cancelled'],
  advance: ['advance', 'loan'],
  advance_movement: ['repay', 'correct', 'cancel'],
};

/** Tipos cuya referencia es un mes (AAAA-MM). */
export const ACTIVITY_MONTH_TYPES: readonly ActivityObjectType[] = [
  'period',
  'payroll_month',
  'payroll_approval',
  'payroll_settings',
];

export interface ActivityItem {
  id: string;
  /** `email`: null si ya no es miembro activo de la empresa (solo el nombre). */
  user: { id: string; fullName: string; email: string | null };
  action: ActivityAction;
  objectType: ActivityObjectType;
  /** Id del documento; null si no es numérico. */
  objectId: string | null;
  /** Número, código, fechas o mes del documento; null si el registro no lo lleva. */
  reference: string | null;
  /** Estado nuevo de un periodo o matiz de un cambio de nómina; null en los demás tipos. */
  status: string | null;
  /** Instante ISO del registro. */
  createdAt: string;
}

export interface ActivityPage {
  results: ActivityItem[];
  /** Cursor de «Cargar más» (id del último registro); null si no hay más. */
  nextBefore: string | null;
}

function isOneOf<T extends string>(list: readonly T[], value: unknown): value is T {
  return typeof value === 'string' && (list as readonly string[]).includes(value);
}

function parseActivityItem(raw: unknown): ActivityItem {
  check(isRecord(raw));
  const user = requireRecord(raw, 'user');
  const action = raw['action'];
  const objectType = raw['object_type'];
  check(isOneOf(ACTIVITY_ACTIONS, action) && isOneOf(ACTIVITY_OBJECT_TYPES, objectType));
  check(ACTIVITY_ALLOWED[objectType].includes(action));
  const status = raw['status'];
  const statuses = ACTIVITY_STATUSES[objectType];
  check(
    status === null ||
      (typeof status === 'string' && statuses !== undefined && statuses.includes(status)),
  );
  // Con matiz obligatorio: la ficha creada o cambiada, la incidencia, el anticipo y su movimiento.
  check(
    status !== null ||
      objectType === 'period' ||
      statuses === undefined ||
      (objectType === 'employee' && action === 'delete'),
  );
  const createdAt = requireString(raw, 'created_at');
  check(isIsoInstant(createdAt));
  const reference = raw['reference'] === null ? null : nonEmpty(raw, 'reference');
  return {
    id: positiveId(raw, 'id'),
    user: {
      id: positiveId(user, 'id'),
      fullName: requireString(user, 'full_name'),
      email: user['email'] === null ? null : nonEmpty(user, 'email'),
    },
    action,
    objectType,
    objectId: raw['object_id'] === null ? null : positiveId(raw, 'object_id'),
    reference,
    status,
    createdAt,
  };
}

export function parseActivityPage(body: unknown): ActivityPage {
  check(isRecord(body));
  const results = requireArray(body, 'results').map(parseActivityItem);
  check(results.length <= ACTIVITY_PAGE_SIZE);
  check(new Set(results.map((item) => item.id)).size === results.length);
  const nextBefore = body['next_before'] === null ? null : positiveId(body, 'next_before');
  // El cursor es el id del último registro de la página.
  check(nextBefore === null || nextBefore === results[results.length - 1]?.id);
  return { results, nextBefore };
}

/** Cursor válido para `?before=` (id positivo, sin ceros a la izquierda). */
export function activityParams(before: string | null): string {
  if (before === null) return '';
  check(/^[1-9]\d*$/.test(before));
  return '?' + new URLSearchParams({ before }).toString();
}
