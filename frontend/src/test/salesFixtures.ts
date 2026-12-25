/**
 * Datos de las pruebas de facturas de venta: en Alfa (1, XAF, admin) una factura emitida
 * (500, FV-2026-000001, entregada a tiempo), una emitida tarde (502, 20 días tras la
 * entrega) y un borrador sin fecha ni entrega (501). Beta (2) es lectora y Gamma (3)
 * contadora, con las mismas facturas. El cliente es «Construcciones Malabo SA» (1).
 * Plan con cuentas de ingresos (70, 701, 706 por defecto, 709 excluida) y configuración
 * de facturación completa (diario VE, 411 Clientes).
 */
import { account, FakeAccounting, type RawAccount, sampleChart } from './fakeAccounting';
import { createFakeFetch, json, meFor, type TestCompanyId } from './fakeApi';
import { FakeParties, sampleParties } from './fakeParties';
import {
  FakeSales,
  fullInvoicingSettings,
  type RawInvoicingSettings,
  type RawSalesInvoice,
  type RawSalesLine,
} from './fakeSales';
import { renderApp } from './renderApp';

type Role = 'admin' | 'accountant' | 'viewer';

export const line = (n: number, amount: string, overrides: Partial<RawSalesLine> = {}) => ({
  line_no: n,
  description: `Servicio ${String(n)}`,
  quantity: '1',
  unit_price: amount,
  discount_percent: '0',
  account: 40,
  account_code: '706',
  account_name: 'Prestaciones de servicios',
  amount,
  ...overrides,
});

/** Borrador (501) sin fecha de emisión ni de entrega: 2 líneas que suman 150.000. */
export function draftSale(overrides: Partial<RawSalesInvoice> = {}): RawSalesInvoice {
  return {
    id: 501,
    version: 3,
    status: 'draft',
    number: null,
    issue_date: null,
    due_date: null,
    customer: 1,
    customer_name: 'Construcciones Malabo SA',
    customer_tax_id: 'GQ123456',
    customer_data_is_snapshot: false,
    currency: 'XAF',
    total: '150000',
    journal_entry: null,
    journal_entry_number: null,
    created_at: '2026-12-05T09:00:00Z',
    issued_at: null,
    delivery_date: null,
    delivery_notice: {
      code: 'delivery_date_missing',
      message: 'Falta la fecha de entrega (servidor).',
      days: null,
      max_days: 15,
    },
    language: 'fr',
    notes: 'Cliente preferente',
    fiscal_year: null,
    customer_address: 'Calle de la Independencia 4',
    customer_city: 'Malabo',
    customer_country: 'GQ',
    customer_kind: 'company',
    created_by_email: 'ana@example.com',
    issued_by_email: null,
    lines: [line(1, '100000'), line(2, '50000')],
    ...overrides,
  };
}

/** Emitida (500) FV-2026-000001, entregada el mismo día: sin aviso de entrega. */
export function issuedSale(overrides: Partial<RawSalesInvoice> = {}): RawSalesInvoice {
  return draftSale({
    id: 500,
    status: 'issued',
    number: 'FV-2026-000001',
    issue_date: '2026-11-20',
    due_date: '2026-12-20',
    customer_data_is_snapshot: true,
    journal_entry: 77,
    journal_entry_number: 'VE-2026-000001',
    issued_at: '2026-11-20T10:00:00Z',
    issued_by_email: 'ana@example.com',
    fiscal_year: 1,
    delivery_date: '2026-11-20',
    delivery_notice: null,
    language: 'es',
    total: '1837500',
    lines: [line(1, '1837500')],
    ...overrides,
  });
}

/** Emitida (502) FV-2026-000002 veinte días después de la entrega. */
export function lateSale(): RawSalesInvoice {
  return issuedSale({
    id: 502,
    number: 'FV-2026-000002',
    issue_date: '2026-12-01',
    due_date: '2026-12-31',
    journal_entry: 78,
    journal_entry_number: 'VE-2026-000002',
    delivery_date: '2026-11-11',
    delivery_notice: {
      code: 'late_invoice',
      message: 'La factura tiene fecha 2026-12-01 y la entrega fue el 2026-11-11.',
      days: 20,
      max_days: 15,
    },
    language: 'en',
    total: '75000',
    lines: [line(1, '75000')],
  });
}

export interface SalesWorld {
  accounting: FakeAccounting;
  parties: FakeParties;
  sales: FakeSales;
}

/** `sampleChart` más la clase 7: 70 > 701 y 706 (con movimientos) y 709 (excluida). */
export function salesChart(): RawAccount[] {
  return [
    ...sampleChart(),
    account(30, '7', 'Cuentas de ingresos'),
    account(31, '70', 'Ventas', { parent: 30 }),
    account(39, '701', 'Ventas de mercancías', { parent: 31, allows_posting: true }),
    account(40, '706', 'Prestaciones de servicios', { parent: 31, allows_posting: true }),
    account(41, '709', 'Rebajas concedidas', { parent: 31, allows_posting: true }),
  ];
}

export function salesWorld(
  options: {
    roles?: Record<string, Role>;
    invoices?: RawSalesInvoice[];
    settings?: RawInvoicingSettings;
  } = {},
): SalesWorld {
  const roles = options.roles ?? { '1': 'admin', '2': 'viewer', '3': 'accountant' };
  const accounting = new FakeAccounting({
    accounts: { '1': salesChart(), '2': salesChart(), '3': salesChart() },
    roles,
  });
  const parties = new FakeParties({
    parties: { '1': sampleParties(), '2': sampleParties(), '3': sampleParties() },
    roles,
  });
  const invoices = options.invoices ?? [issuedSale(), draftSale(), lateSale()];
  const settings = options.settings ?? fullInvoicingSettings();
  const sales = new FakeSales({
    invoices: { '1': invoices, '2': structuredClone(invoices), '3': structuredClone(invoices) },
    roles,
    settings: {
      '1': settings,
      '2': structuredClone(settings),
      '3': structuredClone(settings),
    },
    accounting,
    parties,
  });
  return { accounting, parties, sales };
}

/** Aplicación abierta en `path` con el falso de ventas. */
export function renderSales(
  world: SalesWorld,
  path: string,
  company: TestCompanyId = '1',
  extra: Parameters<typeof createFakeFetch>[0] = {},
) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor(company)),
      ...world.accounting.routes(),
      ...world.parties.routes(),
      ...world.sales.routes(),
      ...extra,
    },
    path,
    { company },
  );
}
