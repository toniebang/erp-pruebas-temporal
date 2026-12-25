/**
 * Respuestas de `GET /api/dashboard/` y `GET /api/dashboard/activity/` con la forma de
 * backend/apps/accounting/dashboard_views.py y backend/apps/core/dashboard_activity.py.
 *
 * Ejercicio de 12 meses del 01/07/2026 al 30/06/2027, hoy 19/12/2026: de enero a junio de
 * 2027 son meses futuros (a cero). Las cifras cuadran como exige el contrato:
 * resultado 23.000.000 = productos 50.000.000 − cargas 30.000.000 + clase 8 3.000.000.
 * Sin dependencias de Vitest: también lo usan las pruebas e2e.
 */
export const DASHBOARD_YEAR_ID = 42;

const MONTHS: readonly (readonly [string, string, string])[] = [
  ['2026-07', '5000000', '4000000'],
  ['2026-08', '8000000', '5000000'],
  ['2026-09', '7000000', '6000000'],
  ['2026-10', '10000000', '5000000'],
  ['2026-11', '12000000', '6000000'],
  ['2026-12', '8000000', '4000000'],
  ['2027-01', '0', '0'],
  ['2027-02', '0', '0'],
  ['2027-03', '0', '0'],
  ['2027-04', '0', '0'],
  ['2027-05', '0', '0'],
  ['2027-06', '0', '0'],
];

function lastDay(month: string): string {
  const [year, m] = month.split('-').map(Number);
  const day = new Date(Date.UTC(year ?? 2026, m ?? 1, 0)).getUTCDate();
  return `${month}-${String(day).padStart(2, '0')}`;
}

export function closeStatusBody(yearId = DASHBOARD_YEAR_ID) {
  return {
    fiscal_year: yearId,
    tasks: [
      {
        key: 'sales',
        status: 'pending',
        count: 2,
        items: [
          { id: 7, label: 'Cliente Uno' },
          { id: 8, label: 'Cliente Dos' },
        ],
        page: 1,
        pages: 1,
      },
      ...['purchases', 'parties', 'chronology'].map((key) => ({
        key,
        status: 'done',
        count: 0,
        items: [],
        page: 1,
        pages: 1,
      })),
      { key: 'issued', status: 'pending', count: 1, difference: '2500' },
      { key: 'received', status: 'done', count: 0, difference: '0' },
      { key: 'periods', status: 'pending', count: 12, available: 5 },
      ...['depreciation', 'accruals', 'closingEntries', 'statements'].map((key) => ({
        key,
        status: 'manual',
      })),
    ],
  };
}

/** Detalle de close-status que el dashboard no envía (`TASK_DETAIL_KEYS` del backend). */
const TASK_DETAIL_KEYS = ['items', 'page', 'pages', 'difference'];

/** Tareas del dashboard: el resumen de close-status, sin listas ni diferencias (B1). */
export function dashboardTasksBody(yearId = DASHBOARD_YEAR_ID) {
  const status = closeStatusBody(yearId);
  return {
    fiscal_year: status.fiscal_year,
    tasks: status.tasks.map((task) =>
      Object.fromEntries(Object.entries(task).filter(([key]) => !TASK_DETAIL_KEYS.includes(key))),
    ),
  };
}

export function dashboardBody() {
  return {
    currency: 'XAF',
    last_posting_number: 31,
    last_registration_number: 31,
    generated_at: '2026-12-19T10:15:00+01:00',
    today: '2026-12-19',
    fiscal_year: { id: DASHBOARD_YEAR_ID, start_date: '2026-07-01', end_date: '2027-06-30' },
    kpis: {
      result: {
        amount: '23000000',
        class_8_net: '3000000',
        provisional: true,
      },
      revenue: { amount: '50000000', provisional: false },
      expenses: { amount: '30000000', provisional: false },
      receivables: {
        amount: '12000000',
        customer_advances: '500000',
        provisional: true,
      },
      payables: {
        amount: '8000000',
        supplier_advances: '0',
        provisional: true,
      },
      treasury: {
        amount: '7000000',
        treasury_credits: '2000000',
        net_treasury: '5000000',
        provisional: false,
      },
    },
    monthly: MONTHS.map(([month, revenue, expenses]) => ({
      month,
      revenue,
      expenses,
      future: month > '2026-12',
    })),
    expenses_by_nature: {
      groups: [
        { code: '60', name: 'Compras y variaciones de existencias', amount: '10000000' },
        { code: '66', name: 'Cargas de personal', amount: '7000000' },
        { code: '62', name: 'Servicios exteriores A', amount: '5000000' },
        { code: '63', name: 'Servicios exteriores B', amount: '3000000' },
        { code: '64', name: 'Impuestos y tasas', amount: '2000000' },
        { code: '65', name: 'Otras cargas', amount: '1500000' },
      ],
      others: '1500000',
      others_count: 2,
      total: '30000000',
    },
    periods: {
      items: MONTHS.map(([month], index) => ({
        id: 100 + index,
        label: month,
        start_date: `${month}-01`,
        end_date: lastDay(month),
        status: index === 0 ? 'closed' : index === 2 ? 'locked' : 'open',
        close_deadline: index === 1 ? '2026-12-15' : '2027-12-31',
        close_overdue: index === 1,
      })),
    },
    latest_entries: [
      {
        id: 31,
        number: 'OD-2026-000031',
        registration_number: 14,
        fiscal_year: { id: DASHBOARD_YEAR_ID, start_date: '2026-07-01', end_date: '2027-06-30' },
        date: '2026-12-18',
        description: 'Storno de la factura mal registrada',
        reversal_of: 30,
        reversal_of_number: 'OD-2026-000030',
      },
      {
        id: 30,
        number: 'OD-2026-000030',
        registration_number: 13,
        fiscal_year: { id: DASHBOARD_YEAR_ID, start_date: '2026-07-01', end_date: '2027-06-30' },
        date: '2026-12-17',
        description: 'Alquiler de diciembre',
        reversal_of: null,
        reversal_of_number: null,
      },
    ],
    tasks: dashboardTasksBody(),
  };
}

/** Sin ejercicio en curso: todos los bloques a null. */
export function dashboardWithoutYear() {
  return {
    currency: 'XAF',
    last_posting_number: 0,
    last_registration_number: 0,
    generated_at: '2026-12-19T10:15:00+01:00',
    today: '2026-12-19',
    fiscal_year: null,
    kpis: null,
    monthly: null,
    expenses_by_nature: null,
    periods: null,
    latest_entries: null,
    tasks: null,
  };
}

export function activityItem(id: number, overrides: Record<string, unknown> = {}) {
  return {
    id,
    user: { id: 8, full_name: 'Luis Ondo', email: 'luis@example.com' },
    action: 'issue',
    object_type: 'sales_invoice',
    object_id: 500 + id,
    reference: `FV-2026-${String(id).padStart(6, '0')}`,
    status: null,
    created_at: '2026-12-19T09:10:00+01:00',
    ...overrides,
  };
}
