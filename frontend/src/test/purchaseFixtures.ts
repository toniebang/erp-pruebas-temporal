/**
 * Datos de las pruebas de facturas de compra: plan con cuentas de gasto y de proveedores,
 * los terceros de ejemplo (2 «Distribuciones Bata SL» es el proveedor), la configuración
 * de compras completa (CO, 401, 601) y, en Alfa (1, XAF, admin), un borrador y una
 * factura registrada. Beta (2, EUR) es lectora y Gamma (3, XAF) contadora.
 */
import { account, FakeAccounting, type RawAccount, sampleChart } from './fakeAccounting';
import { createFakeFetch, json, meFor, type TestCompanyId } from './fakeApi';
import { FakeParties, sampleParties } from './fakeParties';
import {
  FakePurchases,
  fullSettings,
  type RawPurchaseInvoice,
  type RawPurchasingSettings,
} from './fakePurchases';
import { renderApp } from './renderApp';

type Role = 'admin' | 'accountant' | 'viewer';

export function purchaseChart(): RawAccount[] {
  return [
    ...sampleChart(),
    account(19, '40', 'Proveedores y cuentas asociadas', { parent: 1 }),
    account(20, '401', 'Proveedores', { parent: 19, allows_posting: true, requires_party: true }),
    account(30, '6', 'Cuentas de gastos'),
    account(31, '60', 'Compras', { parent: 30 }),
    account(21, '601', 'Compras de mercaderías', { parent: 31, allows_posting: true }),
    account(22, '605', 'Otras compras', { parent: 31, allows_posting: true }),
    account(23, '603', 'Variación de existencias', { parent: 31, allows_posting: true }),
    account(24, '628', 'Gastos de telecomunicaciones', { parent: 30, allows_posting: true }),
    account(25, '681', 'Dotaciones a la amortización', { parent: 30, allows_posting: true }),
  ];
}

const line = (n: number, accountId: number, code: string, name: string, amount: string) => ({
  line_no: n,
  description: `Mercadería ${String(n)}`,
  quantity: '1',
  unit_price: amount,
  discount_percent: '0',
  account: accountId,
  account_code: code,
  account_name: name,
  amount,
});

/** Borrador (id 501) de Distribuciones Bata: 2 líneas que suman 150.000 = base. */
export function draftInvoice(overrides: Partial<RawPurchaseInvoice> = {}): RawPurchaseInvoice {
  return {
    id: 501,
    version: 2,
    status: 'draft',
    number: null,
    supplier_invoice_number: 'DB-2026-77',
    supplier_invoice_date: '2026-12-05',
    registration_date: null,
    due_date: null,
    supplier: 2,
    supplier_name: 'Distribuciones Bata SL',
    supplier_tax_id: 'GQ654321',
    supplier_data_is_snapshot: false,
    currency: 'XAF',
    total: '150000',
    supplier_total: '150000',
    journal_entry: null,
    journal_entry_number: null,
    created_at: '2026-12-05T09:00:00Z',
    registered_at: null,
    notes: 'Pedido urgente',
    fiscal_year: null,
    supplier_address: 'Avenida de Bata 1',
    supplier_city: 'Bata',
    supplier_country: 'GQ',
    supplier_kind: 'company',
    created_by_email: 'ana@example.com',
    registered_by_email: null,
    lines: [
      line(1, 21, '601', 'Compras de mercaderías', '100000'),
      line(2, 24, '628', 'Gastos de telecomunicaciones', '50000'),
    ],
    ...overrides,
  };
}

/** Registrada (id 500) FC-2026-000001. */
export function registeredInvoice(): RawPurchaseInvoice {
  return draftInvoice({
    id: 500,
    status: 'registered',
    number: 'FC-2026-000001',
    supplier_invoice_number: 'DB-2026-10',
    registration_date: '2026-11-20',
    due_date: '2026-12-20',
    supplier_data_is_snapshot: true,
    journal_entry: 77,
    journal_entry_number: 'CO-2026-000001',
    registered_at: '2026-11-20T10:00:00Z',
    registered_by_email: 'ana@example.com',
    fiscal_year: 1,
    lines: [line(1, 21, '601', 'Compras de mercaderías', '150000')],
  });
}

export interface PurchasesWorld {
  accounting: FakeAccounting;
  parties: FakeParties;
  purchases: FakePurchases;
}

export function purchasesWorld(
  options: {
    roles?: Record<string, Role>;
    invoices?: RawPurchaseInvoice[];
    settings?: RawPurchasingSettings;
  } = {},
): PurchasesWorld {
  const roles = options.roles ?? { '1': 'admin', '2': 'viewer', '3': 'accountant' };
  const accounting = new FakeAccounting({
    accounts: { '1': purchaseChart(), '2': purchaseChart(), '3': purchaseChart() },
    roles,
  });
  const parties = new FakeParties({
    parties: { '1': sampleParties(), '2': sampleParties(), '3': sampleParties() },
    roles,
  });
  const invoices = options.invoices ?? [registeredInvoice(), draftInvoice()];
  const purchases = new FakePurchases(accounting, parties, {
    invoices: {
      '1': invoices,
      '2': structuredClone(invoices),
      '3': structuredClone(invoices),
    },
    settings: {
      '1': options.settings ?? fullSettings(),
      '2': options.settings ?? fullSettings(),
      '3': options.settings ?? fullSettings(),
    },
    roles,
  });
  return { accounting, parties, purchases };
}

export function purchaseRoutes(world: PurchasesWorld) {
  return { ...world.accounting.routes(), ...world.parties.routes(), ...world.purchases.routes() };
}

/** Aplicación abierta en `path` con el falso de compras. */
export function renderPurchases(
  world: PurchasesWorld,
  path: string,
  company: TestCompanyId = '1',
  extra: Parameters<typeof createFakeFetch>[0] = {},
) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor(company)),
      ...purchaseRoutes(world),
      ...extra,
    },
    path,
    { company },
  );
}
