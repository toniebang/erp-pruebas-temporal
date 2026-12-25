/**
 * Backend falso de facturas de compra para las pruebas (función 6b): `purchase-invoices/`
 * (lista con filtros estrictos, detalle, crear, `edit/`, `register/`, borrar),
 * `purchase-settings/` (lectura) y `reports/received-invoices/`, por empresa (según el
 * Host), con la forma de purchase_serializers.py / purchase_views.py y los mensajes de
 * purchase_services.py que usan las pantallas: roles, campos desconocidos, obligatorios
 * al crear, proveedor activo y marcado como proveedor, fecha del proveedor no futura,
 * descripción obligatoria, cuenta de gasto admitida, avisos de borrador (número repetido,
 * base que no cuadra), registro (sin líneas, base distinta, configuración, número
 * repetido entre registradas, aviso del IVA siempre primero) e `Idempotency-Key`.
 * Concurrencia optimista (`fakeVersion.ts`): `version` en lista y detalle; edit/,
 * register/ y DELETE exigen `expected_version`; distinta de la guardada, 409
 * `version_conflict`. Editar y registrar suben la versión.
 * `fakePurchasesFidelity.test.ts` comprueba que los mensajes siguen en Python.
 *
 * Usa las cuentas de un `FakeAccounting` y los terceros de un `FakeParties`. Importes con
 * BigInt (solo en pruebas). No reproduce los mensajes de DRF de tipos erróneos ni la
 * normalización Unicode completa del número del proveedor (solo mayúsculas y
 * alfanuméricos ASCII).
 */
import { apiConfig } from '../api/config';
import { todayIn } from '../format/today';
import { lineAmount, sumDecimals, subtractDecimals } from '../format/decimalMath';
import type { FakeAccounting } from './fakeAccounting';
import { companyIdForHost, hostScoped, json, type RecordedRequest } from './fakeApi';
import type { FakeParties } from './fakeParties';
import { takeExpectedVersion, versionConflict } from './fakeVersion';

type Role = 'admin' | 'accountant' | 'viewer';
type Handler = (request: RecordedRequest) => Response;

export const NO_ROLE_MESSAGE = 'Tu rol no permite esta acción.';
export const VAT_NOT_REGISTERED_WARNING =
  'Esta factura de compra se ha registrado sin el IVA soportado: el sistema aún no ' +
  'gestiona el IVA (función 7), así que el registro no es apto para uso real hasta ' +
  'entonces. Indica como importe de la factura la base sin IVA de la factura del ' +
  'proveedor y no metas el IVA como una línea de gasto. Las facturas de compra no deben ' +
  'usarse en producción hasta la función 7.';
export const duplicateDraftWarning = (pk: number | string, number: string) =>
  `Hay otro borrador (id ${String(pk)}) del mismo proveedor con el número «${number}».`;
export const duplicateRegisteredWarning = (number: string, supplierNumber: string) =>
  `El proveedor ya tiene registrada la factura ${number} con el número «${supplierNumber}»: ` +
  'esta no se podrá registrar con el mismo número.';
export const totalMismatchWarning = (supplierTotal: string, total: string, difference: string) =>
  `La base sin IVA de la factura del proveedor (${supplierTotal}) no coincide con la suma ` +
  `de las líneas (${total}); diferencia: ${difference}. No se podrá registrar hasta que ` +
  'coincidan.';
export const MISSING_JOURNAL =
  'Falta configurar el diario de compras en la configuración de compras.';
export const NO_LINES = 'La factura de compra no tiene líneas: no se puede registrar.';
export const REQUIRED = 'Este campo es obligatorio.';
export const UNKNOWN_FIELD = 'Campo no admitido.';
export const NOT_SUPPLIER = (name: string) =>
  `El tercero ${name} no está marcado como proveedor: márcalo antes de registrarle facturas.`;
export const SUPPLIER_INACTIVE = (name: string) => `El proveedor ${name} está desactivado.`;
export const SUPPLIER_DATE_FUTURE = (date: string, today: string) =>
  `La fecha de la factura del proveedor (${date}) no puede ser posterior a hoy (${today}).`;
export const DESCRIPTION_REQUIRED = (n: number) =>
  `Línea ${String(n)}: la descripción es obligatorio.`;
export const duplicateRegisteredError = (supplierNumber: string, number: string) =>
  `El proveedor ya tiene registrada una factura con el número «${supplierNumber}» ` +
  `(factura ${number}): no se registra dos veces la misma factura. Si es otra factura ` +
  'distinta, revisa el número del proveedor.';

export interface RawPurchaseLine {
  line_no: number;
  description: string;
  quantity: string;
  unit_price: string;
  discount_percent: string;
  account: number;
  account_code: string;
  account_name: string;
  amount: string;
}

export interface RawPurchaseInvoice {
  id: number;
  version: number;
  status: 'draft' | 'registered';
  number: string | null;
  supplier_invoice_number: string;
  supplier_invoice_date: string;
  registration_date: string | null;
  due_date: string | null;
  supplier: number;
  supplier_name: string;
  supplier_tax_id: string;
  supplier_data_is_snapshot: boolean;
  currency: string;
  total: string;
  supplier_total: string;
  journal_entry: number | null;
  journal_entry_number: string | null;
  created_at: string;
  registered_at: string | null;
  notes: string;
  fiscal_year: number | null;
  supplier_address: string;
  supplier_city: string;
  supplier_country: string;
  supplier_kind: string;
  created_by_email: string;
  registered_by_email: string | null;
  lines: RawPurchaseLine[];
}

export interface RawPurchasingSettings {
  purchase_journal: number | null;
  purchase_journal_code: string | null;
  payable_account: number | null;
  payable_account_code: string | null;
  default_expense_account: number | null;
  default_expense_account_code: string | null;
  extra_expense_prefixes: string[];
  expense_rule: string;
  payable_rule: string;
  updated_at: string | null;
  updated_by_email?: string | null;
}

/** Configuración completa: diario CO, 401 Proveedores y 601 por defecto. */
export function fullSettings(): RawPurchasingSettings {
  return {
    purchase_journal: 4,
    purchase_journal_code: 'CO',
    payable_account: 20,
    payable_account_code: '401',
    default_expense_account: 21,
    default_expense_account_code: '601',
    extra_expense_prefixes: [],
    expense_rule: '60, 61, 62, 63 (salvo 603, 609, 619, 68, 69, 60x9)',
    payable_rule: '40 (salvo 402, 408, 409 y sus subcuentas)',
    updated_at: '2026-12-01T10:00:00Z',
  };
}

export function emptySettings(): RawPurchasingSettings {
  return {
    ...fullSettings(),
    purchase_journal: null,
    purchase_journal_code: null,
    payable_account: null,
    payable_account_code: null,
    default_expense_account: null,
    default_expense_account_code: null,
    updated_at: null,
  };
}

const DECIMALS: Record<string, number> = { XAF: 0, EUR: 2, USD: 2 };
const VIEWER_HIDDEN = ['supplier_address', 'notes', 'created_by_email', 'registered_by_email'];
/** Campos que solo da el detalle (PurchaseInvoiceDetailSerializer). */
const LIST_HIDDEN = [
  'notes',
  'fiscal_year',
  'supplier_address',
  'supplier_city',
  'supplier_country',
  'supplier_kind',
  'created_by_email',
  'registered_by_email',
  'lines',
];
const WRITE_FIELDS = [
  'supplier',
  'supplier_invoice_number',
  'supplier_invoice_date',
  'registration_date',
  'due_date',
  'notes',
  'supplier_total',
  'lines',
];
const LINE_FIELDS = ['description', 'quantity', 'unit_price', 'discount_percent', 'account'];

function money(value: string, currency: string): string {
  const decimals = DECIMALS[currency] ?? 2;
  const [integer = '0', fraction = ''] = value.split('.');
  return decimals === 0 ? integer : `${integer}.${fraction.padEnd(decimals, '0')}`;
}

/** `_plain` / `_num`: sin ceros finales. */
function plain(value: string): string {
  const [integer = '0', fraction = ''] = value.split('.');
  const frac = fraction.replace(/0+$/, '');
  return frac === '' ? integer : `${integer}.${frac}`;
}

function bodyOf(request: RecordedRequest): Record<string, unknown> {
  return request.body ? (JSON.parse(request.body) as Record<string, unknown>) : {};
}

function normalized(value: string): string {
  return value.toUpperCase().replace(/[^A-Z0-9]/g, '');
}

let nextId = 700;

export class FakePurchases {
  readonly invoices = new Map<string, RawPurchaseInvoice[]>();
  readonly settings = new Map<string, RawPurchasingSettings>();
  readonly roles = new Map<string, Role>();
  readonly idempotency = new Map<string, { body: string; response: unknown; status: number }>();
  pageSize = 50;
  private nextEntry = 300;

  constructor(
    private readonly accounting: FakeAccounting,
    private readonly parties: FakeParties,
    init: {
      invoices?: Record<string, RawPurchaseInvoice[]>;
      settings?: Record<string, RawPurchasingSettings>;
      roles?: Record<string, Role>;
    } = {},
  ) {
    for (const [c, list] of Object.entries(init.invoices ?? {})) this.invoices.set(c, list);
    for (const [c, value] of Object.entries(init.settings ?? {})) this.settings.set(c, value);
    for (const [c, role] of Object.entries(init.roles ?? {})) this.roles.set(c, role);
  }

  routes(): Record<string, Handler> {
    const base = apiConfig.endpoints.purchaseInvoices;
    return hostScoped({
      [base]: (r) => (r.method === 'POST' ? this.create(r) : this.list(r)),
      [`${base}*/`]: (r) => (r.method === 'DELETE' ? this.remove(r) : this.detail(r)),
      [`${base}*/edit-lock/`]: () => json({ ttl: 120 }),
      [`${base}*/*/`]: (r) => this.action(r),
      [apiConfig.endpoints.purchaseSettings]: (r) => json(this.settingsOf(this.company(r))),
      [apiConfig.endpoints.receivedInvoices]: (r) => this.book(r),
    });
  }

  private company(request: RecordedRequest): string {
    return companyIdForHost(request.host) ?? '';
  }

  private role(company: string): Role {
    return this.roles.get(company) ?? 'admin';
  }

  private listOf(company: string): RawPurchaseInvoice[] {
    let list = this.invoices.get(company);
    if (!list) {
      list = [];
      this.invoices.set(company, list);
    }
    return list;
  }

  settingsOf(company: string): RawPurchasingSettings {
    return this.settings.get(company) ?? emptySettings();
  }

  private currency(company: string): string {
    return company === '2' ? 'EUR' : 'XAF';
  }

  serialize(raw: RawPurchaseInvoice, role: Role, list = false): Record<string, unknown> {
    const hidden = list ? LIST_HIDDEN : role === 'viewer' ? VIEWER_HIDDEN : [];
    const out: Record<string, unknown> = Object.fromEntries(
      Object.entries(raw).filter(([key]) => !hidden.includes(key)),
    );
    if (list && role !== 'viewer')
      out['recorded_by'] = raw.registered_by_email ?? raw.created_by_email;
    return out;
  }

  private find(request: RecordedRequest): RawPurchaseInvoice | undefined {
    const id = Number(new URL(request.url, 'http://t').pathname.split('/').filter(Boolean)[3]);
    return this.listOf(this.company(request)).find((item) => item.id === id);
  }

  private list(request: RecordedRequest) {
    const company = this.company(request);
    const params = new URL(request.url, 'http://t').searchParams;
    const known = ['search', 'status', 'supplier', 'date_from', 'date_to', 'page'];
    const unknown = [...params.keys()].filter((key) => !known.includes(key));
    if (unknown.length > 0) {
      return json(Object.fromEntries(unknown.map((k) => [k, ['Parámetro no admitido.']])), 400);
    }
    let items = [...this.listOf(company)];
    const search = params.get('search')?.toLowerCase();
    if (search)
      items = items.filter((item) =>
        [item.number, item.supplier_invoice_number, item.supplier_name].some((value) =>
          value?.toLowerCase().includes(search),
        ),
      );
    const status = params.get('status');
    if (status) items = items.filter((item) => item.status === status);
    const supplier = params.get('supplier');
    if (supplier) items = items.filter((item) => String(item.supplier) === supplier);
    const from = params.get('date_from');
    const to = params.get('date_to');
    if (from)
      items = items.filter((i) => i.registration_date !== null && i.registration_date >= from);
    if (to) items = items.filter((i) => i.registration_date !== null && i.registration_date <= to);
    items.sort((a, b) => {
      if (a.registration_date === b.registration_date) return b.id - a.id;
      if (a.registration_date === null) return -1;
      if (b.registration_date === null) return 1;
      return a.registration_date < b.registration_date ? 1 : -1;
    });
    const page = Number(params.get('page') ?? '1');
    const start = (page - 1) * this.pageSize;
    if (start > 0 && start >= items.length) return json({ detail: 'Página no válida.' }, 404);
    const role = this.role(company);
    return json({
      count: items.length,
      next: start + this.pageSize < items.length ? 'next' : null,
      previous: page > 1 ? 'prev' : null,
      results: items.slice(start, start + this.pageSize).map((i) => this.serialize(i, role, true)),
    });
  }

  private detail(request: RecordedRequest) {
    const invoice = this.find(request);
    if (!invoice) return json({ detail: 'No encontrado.' }, 404);
    const company = this.company(request);
    return json({
      ...this.serialize(invoice, this.role(company)),
      ...(invoice.status === 'draft' ? this.draftNotices(company, invoice) : {}),
    });
  }

  /** `Idempotency-Key`: mismo cuerpo, misma respuesta; otro cuerpo, 422. */
  private idempotent(request: RecordedRequest, run: () => Response): Response {
    const key = request.headers[apiConfig.idempotencyHeader.toLowerCase()];
    if (!key) return run();
    const id = `${this.company(request)}:${request.url}:${key}`;
    const saved = this.idempotency.get(id);
    if (saved) {
      if (saved.body !== (request.body ?? '')) {
        return json({ detail: 'Esa clave de idempotencia ya se usó con otro contenido.' }, 422);
      }
      return json(saved.response, saved.status);
    }
    const response = run();
    if (response.status < 400) {
      const clone = response.clone();
      void clone.json().then((body: unknown) => {
        this.idempotency.set(id, {
          body: request.body ?? '',
          response: body,
          status: response.status,
        });
      });
    }
    return response;
  }

  private checkSupplier(company: string, id: unknown): string | RawPartyLike {
    const party = (this.parties.parties.get(company) ?? []).find((p) => p.id === id);
    if (!party) return 'El proveedor no existe.';
    if (!party.is_active) return SUPPLIER_INACTIVE(party.name);
    if (!party.is_supplier) return NOT_SUPPLIER(party.name);
    return party;
  }

  /** Valida cabecera y líneas (lo que comparten crear y editar). */
  private apply(
    company: string,
    invoice: RawPurchaseInvoice,
    body: Record<string, unknown>,
  ): Response | null {
    const unknown = Object.keys(body).filter((key) => !WRITE_FIELDS.includes(key));
    if (unknown.length > 0) {
      return json(Object.fromEntries(unknown.map((k) => [k, [UNKNOWN_FIELD]])), 400);
    }
    if ('supplier' in body) {
      const supplier = this.checkSupplier(company, body['supplier']);
      if (typeof supplier === 'string') return json({ detail: supplier }, 400);
      invoice.supplier = supplier.id;
      invoice.supplier_name = supplier.name;
      invoice.supplier_tax_id = supplier.tax_id;
      invoice.supplier_city = supplier.city;
      invoice.supplier_country = supplier.country;
      invoice.supplier_kind = supplier.kind;
      invoice.supplier_address = supplier.address;
    }
    for (const key of ['supplier_invoice_number', 'supplier_invoice_date', 'notes'] as const) {
      if (typeof body[key] === 'string') invoice[key] = body[key].trim();
    }
    for (const key of ['registration_date', 'due_date'] as const) {
      if (key in body) invoice[key] = (body[key] as string | null) ?? null;
    }
    const today = todayIn(apiConfig.businessTimeZone);
    if (invoice.supplier_invoice_date > today) {
      return json({ detail: SUPPLIER_DATE_FUTURE(invoice.supplier_invoice_date, today) }, 400);
    }
    if (typeof body['supplier_total'] === 'string') {
      invoice.supplier_total = money(body['supplier_total'], invoice.currency);
    }
    if (Array.isArray(body['lines'])) {
      const settings = this.settingsOf(company);
      const accounts = this.accounting.accounts.get(company) ?? [];
      const lines: RawPurchaseLine[] = [];
      for (const [index, raw] of (body['lines'] as Record<string, unknown>[]).entries()) {
        const extra = Object.keys(raw).filter((key) => !LINE_FIELDS.includes(key));
        if (extra.length > 0) {
          return json(
            { lines: { [index]: Object.fromEntries(extra.map((k) => [k, [UNKNOWN_FIELD]])) } },
            400,
          );
        }
        const description = (
          typeof raw['description'] === 'string' ? raw['description'] : ''
        ).trim();
        if (description === '') return json({ detail: DESCRIPTION_REQUIRED(index + 1) }, 400);
        const accountId =
          (raw['account'] as number | undefined) ?? settings.default_expense_account;
        const account = accounts.find((item) => item.id === accountId);
        if (!account) {
          return json(
            {
              detail: `Línea ${String(index + 1)}: indica la cuenta de gasto o configura una cuenta de gasto por defecto en la configuración de compras.`,
            },
            400,
          );
        }
        const discount =
          typeof raw['discount_percent'] === 'string' ? raw['discount_percent'] : '0';
        lines.push({
          line_no: index + 1,
          description,
          quantity: plain(String(raw['quantity'])),
          unit_price: plain(String(raw['unit_price'])),
          discount_percent: plain(discount),
          account: account.id,
          account_code: account.code,
          account_name: account.name,
          amount: money(
            lineAmount(
              String(raw['quantity']),
              String(raw['unit_price']),
              discount,
              DECIMALS[invoice.currency] ?? 2,
            ),
            invoice.currency,
          ),
        });
      }
      invoice.lines = lines;
      invoice.total = money(sumDecimals(lines.map((line) => line.amount)), invoice.currency);
    }
    return null;
  }

  private draftNotices(company: string, invoice: RawPurchaseInvoice) {
    const codes: string[] = [];
    const warnings: string[] = [];
    const others = this.listOf(company)
      .filter(
        (other) =>
          other.id !== invoice.id &&
          other.supplier === invoice.supplier &&
          normalized(other.supplier_invoice_number) === normalized(invoice.supplier_invoice_number),
      )
      .sort((a, b) => (a.status === b.status ? a.id - b.id : a.status < b.status ? -1 : 1));
    for (const other of others) {
      codes.push(other.status === 'registered' ? 'duplicate_registered' : 'duplicate_draft');
      warnings.push(
        other.status === 'registered'
          ? duplicateRegisteredWarning(other.number ?? '', other.supplier_invoice_number)
          : duplicateDraftWarning(other.id, other.supplier_invoice_number),
      );
    }
    if (invoice.supplier_total !== invoice.total) {
      codes.push('supplier_total_mismatch');
      warnings.push(
        totalMismatchWarning(
          plain(invoice.supplier_total),
          plain(invoice.total),
          plain(subtractDecimals(invoice.supplier_total, invoice.total)),
        ),
      );
    }
    return { warnings, warning_codes: codes };
  }

  private create(request: RecordedRequest) {
    const company = this.company(request);
    if (this.role(company) === 'viewer') return json({ detail: NO_ROLE_MESSAGE }, 403);
    return this.idempotent(request, () => {
      const body = bodyOf(request);
      const missing = [
        'supplier',
        'supplier_invoice_number',
        'supplier_invoice_date',
        'supplier_total',
      ].filter((key) => !(key in body));
      if (missing.length > 0) {
        return json(Object.fromEntries(missing.map((key) => [key, [REQUIRED]])), 400);
      }
      nextId += 1;
      const currency = this.currency(company);
      const invoice: RawPurchaseInvoice = {
        id: nextId,
        version: 1,
        status: 'draft',
        number: null,
        supplier_invoice_number: '',
        supplier_invoice_date: '',
        registration_date: null,
        due_date: null,
        supplier: 0,
        supplier_name: '',
        supplier_tax_id: '',
        supplier_data_is_snapshot: false,
        currency,
        total: money('0', currency),
        supplier_total: money('0', currency),
        journal_entry: null,
        journal_entry_number: null,
        created_at: '2026-12-11T10:00:00Z',
        registered_at: null,
        notes: '',
        fiscal_year: null,
        supplier_address: '',
        supplier_city: '',
        supplier_country: 'GQ',
        supplier_kind: 'company',
        created_by_email: 'ana@example.com',
        registered_by_email: null,
        lines: [],
      };
      const error = this.apply(company, invoice, body);
      if (error) return error;
      this.listOf(company).push(invoice);
      return json(
        {
          ...this.serialize(invoice, this.role(company)),
          ...this.draftNotices(company, invoice),
        },
        201,
      );
    });
  }

  private remove(request: RecordedRequest) {
    const company = this.company(request);
    if (this.role(company) === 'viewer') return json({ detail: NO_ROLE_MESSAGE }, 403);
    const invoice = this.find(request);
    if (!invoice) return json({ detail: 'No encontrado.' }, 404);
    const version = takeExpectedVersion(bodyOf(request), { required: true });
    if (version.error) return version.error;
    if (invoice.status !== 'draft')
      return json({ detail: this.registeredError(invoice, 'borrar') }, 400);
    const conflict = versionConflict(version.expected, invoice.version);
    if (conflict) return conflict;
    const list = this.listOf(company);
    list.splice(list.indexOf(invoice), 1);
    return new Response(null, { status: 204 });
  }

  private registeredError(invoice: RawPurchaseInvoice, action: string): string {
    return (
      `La factura de compra ${invoice.number ?? ''} está registrada: no se puede ${action}. ` +
      'Una factura de compra registrada se corregirá con un documento rectificativo.'
    );
  }

  private action(request: RecordedRequest) {
    const company = this.company(request);
    if (this.role(company) === 'viewer') return json({ detail: NO_ROLE_MESSAGE }, 403);
    const invoice = this.find(request);
    if (!invoice) return json({ detail: 'No encontrado.' }, 404);
    const action = new URL(request.url, 'http://t').pathname.split('/').filter(Boolean)[4];
    if (action === 'edit') {
      const body = bodyOf(request);
      const version = takeExpectedVersion(body, { required: true });
      if (version.error) return version.error;
      if (Object.keys(body).length === 0) {
        return json({ non_field_errors: ['Indica al menos un campo que cambiar.'] }, 400);
      }
      if (invoice.status !== 'draft') {
        return json({ detail: this.registeredError(invoice, 'modificar') }, 400);
      }
      const conflict = versionConflict(version.expected, invoice.version);
      if (conflict) return conflict;
      const copy: RawPurchaseInvoice = structuredClone(invoice);
      const error = this.apply(company, copy, body);
      if (error) return error;
      copy.version += 1;
      Object.assign(invoice, copy);
      return json({
        ...this.serialize(invoice, this.role(company)),
        ...this.draftNotices(company, invoice),
      });
    }
    if (action === 'register')
      return this.idempotent(request, () => this.register(company, invoice, bodyOf(request)));
    return json({ detail: 'No encontrado.' }, 404);
  }

  private register(
    company: string,
    invoice: RawPurchaseInvoice,
    body: Record<string, unknown>,
  ): Response {
    const version = takeExpectedVersion(body, { required: true });
    if (version.error) return version.error;
    if (invoice.status !== 'draft') {
      return json({ detail: this.registeredError(invoice, 'volver a registrar') }, 400);
    }
    const conflict = versionConflict(version.expected, invoice.version);
    if (conflict) return conflict;
    const settings = this.settingsOf(company);
    if (settings.purchase_journal === null) return json({ detail: MISSING_JOURNAL }, 400);
    if (invoice.lines.length === 0) return json({ detail: NO_LINES }, 400);
    if (invoice.supplier_total !== invoice.total) {
      const diff = plain(subtractDecimals(invoice.supplier_total, invoice.total));
      return json(
        {
          detail:
            `La base sin IVA de la factura del proveedor (${plain(invoice.supplier_total)}) ` +
            `no coincide con la suma de las líneas (${plain(invoice.total)}); diferencia: ${diff}. ` +
            'Corrige las líneas o la base antes de registrar.',
        },
        400,
      );
    }
    const list = this.listOf(company);
    const duplicate = list.find(
      (other) =>
        other.status === 'registered' &&
        other.supplier === invoice.supplier &&
        normalized(other.supplier_invoice_number) === normalized(invoice.supplier_invoice_number),
    );
    if (duplicate) {
      return json(
        {
          detail: duplicateRegisteredError(invoice.supplier_invoice_number, duplicate.number ?? ''),
        },
        400,
      );
    }
    const registered = list.filter((other) => other.status === 'registered').length;
    this.nextEntry += 1;
    invoice.status = 'registered';
    invoice.version += 1;
    invoice.number = `FC-2026-${String(registered + 1).padStart(6, '0')}`;
    invoice.registration_date ??= todayIn(apiConfig.businessTimeZone);
    invoice.due_date ??= invoice.supplier_invoice_date;
    invoice.supplier_data_is_snapshot = true;
    invoice.journal_entry = this.nextEntry;
    invoice.journal_entry_number = `${settings.purchase_journal_code ?? 'CO'}-2026-${String(registered + 1).padStart(6, '0')}`;
    invoice.registered_at = '2026-12-11T11:00:00Z';
    invoice.registered_by_email = 'ana@example.com';
    invoice.fiscal_year = 1;
    return json({
      ...this.serialize(invoice, this.role(company)),
      warnings: [VAT_NOT_REGISTERED_WARNING],
    });
  }

  /** Libro de recibidas: las registradas del periodo, con el control de cuadre en cero. */
  private book(request: RecordedRequest) {
    const company = this.company(request);
    const params = new URL(request.url, 'http://t').searchParams;
    const today = todayIn(apiConfig.businessTimeZone);
    const from = params.get('date_from') ?? `${today.slice(0, 4)}-01-01`;
    const to = params.get('date_to') ?? today;
    const currency = this.currency(company);
    const rows = this.listOf(company).filter(
      (i) =>
        i.status === 'registered' &&
        i.registration_date !== null &&
        i.registration_date >= from &&
        i.registration_date <= to,
    );
    const total = money(sumDecimals(rows.map((row) => row.total)), currency);
    return json({
      notice: 'Informe interno de control de las facturas recibidas.',
      date_from: from,
      date_to: to,
      currency,
      last_posting_number: 12,
      last_registration_number: 12,
      generated_at: '2026-12-11T12:00:00Z',
      count: rows.length,
      page: 1,
      page_size: 100,
      num_pages: 1,
      totals: { count: rows.length, base: total, total },
      out_of_date_order: { count: 0, notice: null },
      ledger_check: {
        book_total: total,
        invoice_entries_credit: total,
        difference: money('0', currency),
        balanced: true,
        journal_code: this.settingsOf(company).purchase_journal_code,
        manual_movements: {
          journal_codes: [],
          count: 0,
          debit_total: money('0', currency),
          credit_total: money('0', currency),
          net: money('0', currency),
          truncated: false,
          results: [],
        },
      },
      results: rows.map((row) => ({
        id: row.id,
        number: row.number,
        supplier_invoice_number: row.supplier_invoice_number,
        supplier_invoice_date: row.supplier_invoice_date,
        registration_date: row.registration_date,
        due_date: row.due_date,
        supplier: row.supplier,
        supplier_name: row.supplier_name,
        supplier_tax_id: row.supplier_tax_id,
        base: row.total,
        total: row.total,
        supplier_total: row.supplier_total,
        journal_entry: row.journal_entry,
        journal_entry_number: row.journal_entry_number,
        out_of_date_order: false,
      })),
    });
  }
}

interface RawPartyLike {
  id: number;
  name: string;
  tax_id: string;
  city: string;
  country: string;
  kind: string;
  address: string;
}
