/**
 * Backend falso de facturas de venta (F6): `invoices/` (lista con filtros estrictos
 * `status`, `customer`, `date_from`, `date_to`, `page`), detalle y `pdf/` (solo
 * `?inline=`), por empresa (según el Host), con la forma de
 * backend/apps/invoicing/serializers.py y views.py: el lector no recibe dirección del
 * cliente, observaciones ni emails; el PDF lleva `Content-Disposition` y, si faltan datos,
 * `X-Customer-Data-Missing` y `X-Issuer-Data-Missing`. Orden de la lista: borradores sin
 * fecha primero y luego fecha de emisión descendente.
 *
 * Parte 2 (con `FakeAccounting` y `FakeParties`): crear (`Idempotency-Key`), `edit/`
 * (solo campos que cambian), borrar (204), `issue/` (cuerpo vacío, `Idempotency-Key`;
 * número FV, asiento VE y avisos con `vat_not_included` siempre primero) y `settings/`,
 * con los mensajes de services.py. Solo admin y contador escriben (el lector, 403).
 * Concurrencia optimista (`fakeVersion.ts`): `version` en lista y detalle; edit/, issue/ y
 * DELETE exigen `expected_version`; distinta de la guardada, 409
 * `version_conflict`. Editar y emitir suben la versión. Para simular a otra persona,
 * cambia `version` (o el contenido) de la factura guardada.
 * Importes con BigInt (solo en pruebas). No reproduce ejercicios ni periodos cerrados.
 */
import { apiConfig } from '../api/config';
import { lineAmount, sumDecimals } from '../format/decimalMath';
import { todayIn } from '../format/today';
import type { FakeAccounting } from './fakeAccounting';
import { companyIdForHost, hostScoped, json, type RecordedRequest } from './fakeApi';
import type { FakeParties } from './fakeParties';
import { takeExpectedVersion, versionConflict } from './fakeVersion';

type Role = 'admin' | 'accountant' | 'viewer';
type Handler = (request: RecordedRequest) => Response;

export interface RawSalesLine {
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

export interface RawDeliveryNotice {
  code: string;
  message: string;
  days: number | null;
  max_days: number;
}

export interface RawSalesInvoice {
  id: number;
  version: number;
  status: 'draft' | 'issued';
  number: string | null;
  issue_date: string | null;
  due_date: string | null;
  customer: number;
  customer_name: string;
  customer_tax_id: string;
  customer_data_is_snapshot: boolean;
  currency: string;
  total: string;
  journal_entry: number | null;
  journal_entry_number: string | null;
  created_at: string;
  issued_at: string | null;
  delivery_date: string | null;
  delivery_notice: RawDeliveryNotice | null;
  language: string;
  notes: string;
  fiscal_year: number | null;
  customer_address: string;
  customer_city: string;
  customer_country: string;
  customer_kind: string;
  created_by_email: string;
  issued_by_email: string | null;
  lines: RawSalesLine[];
}

/** Lo que devuelve `pdf/` de una factura: cabeceras de datos que faltan. */
export interface FakePdf {
  missingCustomer?: string;
  missingIssuer?: string;
  filename?: string;
}

export interface RawInvoicingSettings {
  sales_journal: number | null;
  sales_journal_code: string | null;
  receivable_account: number | null;
  receivable_account_code: string | null;
  default_revenue_account: number | null;
  default_revenue_account_code: string | null;
  extra_revenue_prefixes: string[];
  revenue_rule: string;
  updated_at: string | null;
  updated_by_email?: string | null;
}

/** Configuración completa: diario VE, 411 Clientes y 706 por defecto. */
export function fullInvoicingSettings(): RawInvoicingSettings {
  return {
    sales_journal: 5,
    sales_journal_code: 'VE',
    receivable_account: 3,
    receivable_account_code: '411',
    default_revenue_account: 40,
    default_revenue_account_code: '706',
    extra_revenue_prefixes: [],
    revenue_rule: '70 (salvo 709, 70x9) y los prefijos adicionales',
    updated_at: '2026-12-01T10:00:00Z',
    updated_by_email: 'ana@example.com',
  };
}

export function emptyInvoicingSettings(): RawInvoicingSettings {
  return {
    ...fullInvoicingSettings(),
    sales_journal: null,
    sales_journal_code: null,
    receivable_account: null,
    receivable_account_code: null,
    default_revenue_account: null,
    default_revenue_account_code: null,
    updated_at: null,
    updated_by_email: null,
  };
}

// Mensajes de backend/apps/invoicing/services.py (los que usan las pruebas).
export const NO_ROLE_MESSAGE = 'Tu rol no permite esta acción.';
export const VAT_NOT_INCLUDED_WARNING =
  'Esta factura no incluye el IVA, que la Orden Ministerial 04/2025 obliga a reflejar en ' +
  'las facturas de venta si la empresa está sujeta al IVA: no es apta para uso real hasta ' +
  'que el sistema incorpore el IVA (función 7).';
export const draftDueDatePastWarning = (due: string) =>
  `El vencimiento (${due}) ya es anterior a hoy y el borrador no tiene fecha de emisión: ` +
  'si se emite hoy, la emisión se rechazará. Revisa el vencimiento o indica la fecha de ' +
  'emisión.';
export const missingCustomerTaxIdWarning = (name: string) =>
  `El cliente ${name} es una persona jurídica sin NIF. La factura se ha emitido, pero ` +
  'puede que el NIF del cliente sea obligatorio (POR VERIFICAR con el contador).';
export const lateInvoiceWarning = (issue: string, delivery: string, days: number) =>
  `La factura tiene fecha ${issue} y la entrega fue el ${delivery}: han pasado ` +
  `${String(days)} días, más de los 15 que indica el contador como plazo máximo (POR ` +
  'VERIFICAR la norma). La factura no se bloquea.';
export const DELIVERY_DATE_MISSING_WARNING =
  'La factura no indica la fecha de entrega del bien o de fin del servicio, que el ' +
  'contador indica que debe figurar junto a la fecha de emisión (POR VERIFICAR la norma).';
export const beforeIssueError = (due: string, issue: string) =>
  `El vencimiento (${due}) no puede ser anterior a la fecha de emisión (${issue}).`;
export const alreadyIssuedError = (number: string, action: string) =>
  `La factura ${number} está emitida: no se puede ${action}. Una factura emitida solo se ` +
  'corrige con un abono.';
export const MISSING_JOURNAL =
  'Falta configurar el diario de ventas en la configuración de facturación.';
export const MISSING_RECEIVABLE =
  'Falta configurar la cuenta de clientes en la configuración de facturación.';
export const NO_LINES = 'La factura no tiene líneas: no se puede emitir.';
export const NOT_POSITIVE = 'El total de la factura debe ser mayor que cero para emitirla.';
export const NOT_CUSTOMER = (name: string) =>
  `El tercero ${name} no está marcado como cliente: márcalo antes de facturarle.`;
export const CUSTOMER_INACTIVE = (name: string) => `El cliente ${name} está desactivado.`;
export const REQUIRED = 'Este campo es obligatorio.';
export const UNKNOWN_FIELD = 'Campo no admitido.';
export const NO_CHANGES = 'Indica al menos un campo que cambiar.';
export const MAX_DAYS_DELIVERY_TO_INVOICE = 15;

const WRITE_FIELDS = [
  'customer',
  'issue_date',
  'due_date',
  'delivery_date',
  'notes',
  'language',
  'lines',
];
const LINE_FIELDS = ['description', 'quantity', 'unit_price', 'discount_percent', 'account'];
const CURRENCY_DECIMALS: Record<string, number> = { XAF: 0, EUR: 2, USD: 2 };

function bodyOf(request: RecordedRequest): Record<string, unknown> {
  return request.body ? (JSON.parse(request.body) as Record<string, unknown>) : {};
}

/** `_num`: sin ceros finales. */
function plain(value: string): string {
  const [integer = '0', fraction = ''] = value.split('.');
  const frac = fraction.replace(/0+$/, '');
  return frac === '' ? integer : `${integer}.${frac}`;
}

function money(value: string, currency: string): string {
  const decimals = CURRENCY_DECIMALS[currency] ?? 2;
  const [integer = '0', fraction = ''] = value.split('.');
  return decimals === 0 ? integer : `${integer}.${fraction.padEnd(decimals, '0')}`;
}

function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86400000);
}

function addDays(date: string, days: number): string {
  return new Date(Date.parse(`${date}T00:00:00Z`) + days * 86400000).toISOString().slice(0, 10);
}

const domainError = (detail: string, code: string, field?: string) =>
  json(field ? { detail, code, field } : { detail, code }, 400);

let nextId = 900;

/** serializers.VIEWER_HIDDEN_FIELDS */
const VIEWER_HIDDEN = ['customer_address', 'notes', 'created_by_email', 'issued_by_email'];
/** Campos que solo da el detalle (InvoiceDetailSerializer). */
const LIST_HIDDEN = [
  'delivery_date',
  'delivery_notice',
  'language',
  'notes',
  'fiscal_year',
  'customer_address',
  'customer_city',
  'customer_country',
  'customer_kind',
  'created_by_email',
  'issued_by_email',
  'lines',
];
const LIST_PARAMS = ['status', 'customer', 'date_from', 'date_to', 'page'];
const DATE = /^\d{4}-\d{2}-\d{2}$/;

export class FakeSales {
  readonly invoices = new Map<string, RawSalesInvoice[]>();
  readonly roles = new Map<string, Role>();
  readonly pdfs = new Map<string, FakePdf>();
  readonly settings = new Map<string, RawInvoicingSettings>();
  readonly idempotency = new Map<string, { body: string; response: unknown; status: number }>();
  pageSize = 50;
  private nextEntry = 400;

  constructor(
    init: {
      invoices?: Record<string, RawSalesInvoice[]>;
      roles?: Record<string, Role>;
      settings?: Record<string, RawInvoicingSettings>;
      accounting?: FakeAccounting;
      parties?: FakeParties;
    } = {},
  ) {
    for (const [c, list] of Object.entries(init.invoices ?? {})) this.invoices.set(c, list);
    for (const [c, role] of Object.entries(init.roles ?? {})) this.roles.set(c, role);
    for (const [c, value] of Object.entries(init.settings ?? {})) this.settings.set(c, value);
    this.accounting = init.accounting;
    this.parties = init.parties;
  }

  private readonly accounting: FakeAccounting | undefined;
  private readonly parties: FakeParties | undefined;

  routes(): Record<string, Handler> {
    const base = apiConfig.endpoints.salesInvoices;
    const onlyGet =
      (handler: Handler): Handler =>
      (r) =>
        r.method === 'GET' ? handler(r) : json({ detail: 'Método no permitido.' }, 405);
    return hostScoped({
      [base]: (r) =>
        r.method === 'POST'
          ? this.create(r)
          : r.method === 'GET'
            ? this.list(r)
            : json({ detail: 'Método no permitido.' }, 405),
      [`${base}*/`]: (r) =>
        r.method === 'DELETE'
          ? this.remove(r)
          : r.method === 'GET'
            ? this.detail(r)
            : json({ detail: 'Método no permitido.' }, 405),
      [`${base}*/pdf/`]: onlyGet((r) => this.pdf(r)),
      [`${base}*/edit-lock/`]: () => json({ ttl: 120 }),
      [`${base}*/edit/`]: (r) =>
        r.method === 'POST' ? this.edit(r) : json({ detail: 'Método no permitido.' }, 405),
      [`${base}*/issue/`]: (r) =>
        r.method === 'POST' ? this.issue(r) : json({ detail: 'Método no permitido.' }, 405),
      [apiConfig.endpoints.invoicingSettings]: onlyGet((r) => this.settingsResponse(r)),
    });
  }

  settingsOf(company: string): RawInvoicingSettings {
    return this.settings.get(company) ?? emptyInvoicingSettings();
  }

  private settingsResponse(request: RecordedRequest) {
    const company = this.company(request);
    const data: Partial<RawInvoicingSettings> = { ...this.settingsOf(company) };
    if (this.role(company) === 'viewer') delete data.updated_by_email;
    return json(data);
  }

  private mutableList(company: string): RawSalesInvoice[] {
    let list = this.invoices.get(company);
    if (!list) {
      list = [];
      this.invoices.set(company, list);
    }
    return list;
  }

  private currency(company: string): string {
    return company === '2' ? 'EUR' : 'XAF';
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

  /** `delivery_notice` (models/services.delivery_notice). */
  private deliveryNotice(invoice: RawSalesInvoice): RawDeliveryNotice | null {
    if (invoice.delivery_date === null) {
      return {
        code: 'delivery_date_missing',
        message: DELIVERY_DATE_MISSING_WARNING,
        days: null,
        max_days: MAX_DAYS_DELIVERY_TO_INVOICE,
      };
    }
    const issue = invoice.issue_date ?? todayIn(apiConfig.businessTimeZone);
    const days = daysBetween(invoice.delivery_date, issue);
    if (days <= MAX_DAYS_DELIVERY_TO_INVOICE) return null;
    return {
      code: 'late_invoice',
      message: lateInvoiceWarning(issue, invoice.delivery_date, days),
      days,
      max_days: MAX_DAYS_DELIVERY_TO_INVOICE,
    };
  }

  /** services.draft_notices */
  private draftNotices(invoice: RawSalesInvoice) {
    const today = todayIn(apiConfig.businessTimeZone);
    if (invoice.issue_date === null && invoice.due_date !== null && invoice.due_date < today) {
      return {
        warnings: [draftDueDatePastWarning(invoice.due_date)],
        warning_codes: ['draft_due_date_past'],
      };
    }
    return { warnings: [], warning_codes: [] };
  }

  /** Valida y aplica cabecera y líneas (lo que comparten crear y editar). */
  private apply(company: string, invoice: RawSalesInvoice, body: Record<string, unknown>) {
    const unknown = Object.keys(body).filter((key) => !WRITE_FIELDS.includes(key));
    if (unknown.length > 0) {
      return json(Object.fromEntries(unknown.map((k) => [k, [UNKNOWN_FIELD]])), 400);
    }
    if ('customer' in body) {
      const party = (this.parties?.parties.get(company) ?? []).find(
        (item) => item.id === body['customer'],
      );
      if (!party)
        return domainError('El cliente no existe en esta empresa.', 'not_found', 'customer');
      if (!party.is_active)
        return domainError(CUSTOMER_INACTIVE(party.name), 'inactive_customer', 'customer');
      if (!party.is_customer)
        return domainError(NOT_CUSTOMER(party.name), 'not_customer', 'customer');
      invoice.customer = party.id;
      invoice.customer_name = party.name;
      invoice.customer_tax_id = party.tax_id;
      invoice.customer_address = party.address;
      invoice.customer_city = party.city;
      invoice.customer_country = party.country;
      invoice.customer_kind = party.kind;
    }
    for (const key of ['issue_date', 'due_date', 'delivery_date'] as const) {
      if (!(key in body)) continue;
      const value = body[key];
      if (value !== null && (typeof value !== 'string' || !DATE.test(value))) {
        return json({ [key]: ['Fecha con formato erróneo.'] }, 400);
      }
      invoice[key] = value;
    }
    if (typeof body['notes'] === 'string') invoice.notes = body['notes'].trim();
    if ('language' in body) {
      if (!['es', 'fr', 'en'].includes(String(body['language']))) {
        return json({ language: ['Elija una opción válida.'] }, 400);
      }
      invoice.language = String(body['language']);
    }
    if (
      invoice.issue_date !== null &&
      invoice.due_date !== null &&
      invoice.due_date < invoice.issue_date
    ) {
      return domainError(
        beforeIssueError(invoice.due_date, invoice.issue_date),
        'before_issue',
        'due_date',
      );
    }
    if (Array.isArray(body['lines'])) {
      const settings = this.settingsOf(company);
      const accounts = this.accounting?.accounts.get(company) ?? [];
      const lines: RawSalesLine[] = [];
      for (const [index, raw] of (body['lines'] as Record<string, unknown>[]).entries()) {
        const n = index + 1;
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
        if (description === '') {
          return domainError(
            `Línea ${String(n)}: la descripción es obligatorio.`,
            'required',
            `lines.${String(index)}.description`,
          );
        }
        const accountId =
          (raw['account'] as number | null | undefined) ?? settings.default_revenue_account;
        const account = accounts.find((item) => item.id === accountId);
        if (!account) {
          return domainError(
            `Línea ${String(n)}: indica la cuenta de ingresos o configura una cuenta de ingresos por defecto en la configuración de facturación.`,
            'revenue_required',
            `lines.${String(index)}.account`,
          );
        }
        const quantity = String(raw['quantity']);
        const unitPrice = String(raw['unit_price']);
        const discount =
          typeof raw['discount_percent'] === 'string' ? raw['discount_percent'] : '0';
        lines.push({
          line_no: n,
          description,
          quantity: plain(quantity),
          unit_price: plain(unitPrice),
          discount_percent: plain(discount),
          account: account.id,
          account_code: account.code,
          account_name: account.name,
          amount: money(
            lineAmount(quantity, unitPrice, discount, CURRENCY_DECIMALS[invoice.currency] ?? 2),
            invoice.currency,
          ),
        });
      }
      invoice.lines = lines;
      invoice.total = money(sumDecimals(lines.map((line) => line.amount)), invoice.currency);
    }
    invoice.delivery_notice = this.deliveryNotice(invoice);
    return null;
  }

  private writeResponse(company: string, invoice: RawSalesInvoice, extra: object, status = 200) {
    return json({ ...this.serialize(invoice, this.role(company)), ...extra }, status);
  }

  private create(request: RecordedRequest) {
    const company = this.company(request);
    if (this.role(company) === 'viewer') return json({ detail: NO_ROLE_MESSAGE }, 403);
    return this.idempotent(request, () => {
      const body = bodyOf(request);
      if (!('customer' in body)) return json({ customer: [REQUIRED] }, 400);
      nextId += 1;
      const currency = this.currency(company);
      const invoice: RawSalesInvoice = {
        id: nextId,
        version: 1,
        status: 'draft',
        number: null,
        issue_date: null,
        due_date: null,
        customer: 0,
        customer_name: '',
        customer_tax_id: '',
        customer_data_is_snapshot: false,
        currency,
        total: money('0', currency),
        journal_entry: null,
        journal_entry_number: null,
        created_at: '2026-12-17T10:00:00Z',
        issued_at: null,
        delivery_date: null,
        delivery_notice: null,
        language: 'es',
        notes: '',
        fiscal_year: null,
        customer_address: '',
        customer_city: '',
        customer_country: 'GQ',
        customer_kind: 'company',
        created_by_email: 'ana@example.com',
        issued_by_email: null,
        lines: [],
      };
      const error = this.apply(company, invoice, body);
      if (error) return error;
      this.mutableList(company).push(invoice);
      return this.writeResponse(company, invoice, this.draftNotices(invoice), 201);
    });
  }

  private edit(request: RecordedRequest) {
    const company = this.company(request);
    if (this.role(company) === 'viewer') return json({ detail: NO_ROLE_MESSAGE }, 403);
    const invoice = this.find(request);
    if (!invoice) return json({ detail: 'No encontrado.' }, 404);
    const body = bodyOf(request);
    const version = takeExpectedVersion(body, { required: true });
    if (version.error) return version.error;
    if (Object.keys(body).length === 0) return json({ non_field_errors: [NO_CHANGES] }, 400);
    if (invoice.status !== 'draft') {
      return domainError(alreadyIssuedError(invoice.number ?? '', 'modificar'), 'already_issued');
    }
    const conflict = versionConflict(version.expected, invoice.version);
    if (conflict) return conflict;
    const copy: RawSalesInvoice = structuredClone(invoice);
    const error = this.apply(company, copy, body);
    if (error) return error;
    copy.version += 1;
    Object.assign(invoice, copy);
    return this.writeResponse(company, invoice, this.draftNotices(invoice));
  }

  private remove(request: RecordedRequest) {
    const company = this.company(request);
    if (this.role(company) === 'viewer') return json({ detail: NO_ROLE_MESSAGE }, 403);
    const invoice = this.find(request);
    if (!invoice) return json({ detail: 'No encontrado.' }, 404);
    const body = bodyOf(request);
    const version = takeExpectedVersion(body, { required: true });
    if (version.error) return version.error;
    if (Object.keys(body).length > 0) {
      return json(Object.fromEntries(Object.keys(body).map((k) => [k, [UNKNOWN_FIELD]])), 400);
    }
    if (invoice.status !== 'draft') {
      return domainError(alreadyIssuedError(invoice.number ?? '', 'borrar'), 'already_issued');
    }
    const conflict = versionConflict(version.expected, invoice.version);
    if (conflict) return conflict;
    const list = this.mutableList(company);
    list.splice(list.indexOf(invoice), 1);
    return new Response(null, { status: 204 });
  }

  private issue(request: RecordedRequest) {
    const company = this.company(request);
    if (this.role(company) === 'viewer') return json({ detail: NO_ROLE_MESSAGE }, 403);
    const invoice = this.find(request);
    if (!invoice) return json({ detail: 'No encontrado.' }, 404);
    return this.idempotent(request, () => {
      const body = bodyOf(request);
      const version = takeExpectedVersion(body, { required: true });
      // 4a-bis: confirmación de la fecha de hoy para un borrador de periodo cerrado.
      const confirmed = body['confirmed_issue_date'];
      delete body['confirmed_issue_date'];
      if (Object.keys(body).length > 0) {
        return json(Object.fromEntries(Object.keys(body).map((k) => [k, [UNKNOWN_FIELD]])), 400);
      }
      if (version.error) return version.error;
      if (invoice.status !== 'draft') {
        return domainError(
          alreadyIssuedError(invoice.number ?? '', 'volver a emitir'),
          'already_issued',
        );
      }
      const conflict = versionConflict(version.expected, invoice.version);
      if (conflict) return conflict;
      const settings = this.settingsOf(company);
      if (settings.sales_journal === null) {
        return domainError(MISSING_JOURNAL, 'journal_required', 'sales_journal');
      }
      if (settings.receivable_account === null) {
        return domainError(MISSING_RECEIVABLE, 'receivable_required', 'receivable_account');
      }
      if (invoice.lines.length === 0) return domainError(NO_LINES, 'required', 'lines');
      if (/^0(\.0+)?$/.test(invoice.total)) {
        return domainError(NOT_POSITIVE, 'positive_required', 'lines');
      }
      const today = todayIn(apiConfig.businessTimeZone);
      if (confirmed !== undefined && confirmed !== today) {
        return domainError(
          'La fecha propuesta ya no es válida. Revisa la fecha de emisión.',
          'invalid_date',
          'issue_date',
        );
      }
      const issueDate =
        (typeof confirmed === 'string' ? confirmed : null) ?? invoice.issue_date ?? today;
      if (issueDate > today) {
        return domainError(
          `La fecha de emisión (${issueDate}) no puede ser posterior a hoy (${today}).`,
          'future_date',
          'issue_date',
        );
      }
      const party = (this.parties?.parties.get(company) ?? []).find(
        (p) => p.id === invoice.customer,
      );
      const dueDate = invoice.due_date ?? addDays(issueDate, party?.payment_term_days ?? 0);
      if (dueDate < issueDate) {
        return domainError(beforeIssueError(dueDate, issueDate), 'before_issue', 'due_date');
      }
      const list = this.mutableList(company);
      const issued = list.filter((other) => other.status === 'issued').length;
      const sequence = String(issued + 1).padStart(6, '0');
      this.nextEntry += 1;
      invoice.status = 'issued';
      invoice.version += 1;
      invoice.number = `FV-${issueDate.slice(0, 4)}-${sequence}`;
      invoice.issue_date = issueDate;
      invoice.due_date = dueDate;
      invoice.customer_data_is_snapshot = true;
      invoice.journal_entry = this.nextEntry;
      invoice.journal_entry_number = `${settings.sales_journal_code ?? 'VE'}-${issueDate.slice(0, 4)}-${sequence}`;
      invoice.issued_at = '2026-12-17T11:00:00Z';
      invoice.issued_by_email = 'ana@example.com';
      invoice.fiscal_year = 1;
      invoice.delivery_notice = this.deliveryNotice(invoice);
      const warnings = [VAT_NOT_INCLUDED_WARNING];
      const codes = ['vat_not_included'];
      if (invoice.customer_kind === 'company' && invoice.customer_tax_id === '') {
        warnings.push(missingCustomerTaxIdWarning(invoice.customer_name));
        codes.push('missing_customer_tax_id');
      }
      if (invoice.delivery_notice) {
        warnings.push(invoice.delivery_notice.message);
        codes.push(invoice.delivery_notice.code);
      }
      return this.writeResponse(company, invoice, { warnings, warning_codes: codes });
    });
  }

  private company(request: RecordedRequest): string {
    return companyIdForHost(request.host) ?? '';
  }

  private role(company: string): Role {
    return this.roles.get(company) ?? 'admin';
  }

  private listOf(company: string): RawSalesInvoice[] {
    return this.invoices.get(company) ?? [];
  }

  serialize(raw: RawSalesInvoice, role: Role, list = false): Record<string, unknown> {
    const hidden = list ? LIST_HIDDEN : role === 'viewer' ? VIEWER_HIDDEN : [];
    const out: Record<string, unknown> = Object.fromEntries(
      Object.entries(raw).filter(([key]) => !hidden.includes(key)),
    );
    if (list && role !== 'viewer') out['recorded_by'] = raw.issued_by_email ?? raw.created_by_email;
    return out;
  }

  private find(request: RecordedRequest): RawSalesInvoice | undefined {
    const segment = new URL(request.url, 'http://t').pathname.split('/').filter(Boolean)[3];
    if (!segment || !/^[1-9]\d*$/.test(segment)) return undefined;
    return this.listOf(this.company(request)).find((item) => item.id === Number(segment));
  }

  private list(request: RecordedRequest) {
    const company = this.company(request);
    const params = new URL(request.url, 'http://t').searchParams;
    const unknown = [...params.keys()].filter((key) => !LIST_PARAMS.includes(key));
    if (unknown.length > 0) {
      return json(Object.fromEntries(unknown.map((k) => [k, ['Parámetro no admitido.']])), 400);
    }
    const status = params.get('status');
    if (status !== null && status !== 'draft' && status !== 'issued') {
      return json({ status: ['Estado no válido: usa draft o issued.'] }, 400);
    }
    const from = params.get('date_from');
    const to = params.get('date_to');
    for (const [key, value] of [
      ['date_from', from],
      ['date_to', to],
    ] as const) {
      if (value !== null && !DATE.test(value)) return json({ [key]: ['Fecha no válida.'] }, 400);
    }
    let items = [...this.listOf(company)];
    if (status) items = items.filter((item) => item.status === status);
    const customer = params.get('customer');
    if (customer) items = items.filter((item) => String(item.customer) === customer);
    if (from) items = items.filter((i) => i.issue_date !== null && i.issue_date >= from);
    if (to) items = items.filter((i) => i.issue_date !== null && i.issue_date <= to);
    items.sort((a, b) => {
      if (a.issue_date === b.issue_date) return b.id - a.id;
      if (a.issue_date === null) return -1;
      if (b.issue_date === null) return 1;
      return a.issue_date < b.issue_date ? 1 : -1;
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
    if (new URL(request.url, 'http://t').search !== '') {
      return json({ detail: 'Parámetro no admitido.' }, 400);
    }
    const invoice = this.find(request);
    if (!invoice) return json({ detail: 'No encontrado.' }, 404);
    return json(this.serialize(invoice, this.role(this.company(request))));
  }

  private pdf(request: RecordedRequest) {
    const params = new URL(request.url, 'http://t').searchParams;
    const unknown = [...params.keys()].filter((key) => key !== 'inline');
    if (unknown.length > 0) {
      return json(Object.fromEntries(unknown.map((k) => [k, ['Parámetro no admitido.']])), 400);
    }
    const invoice = this.find(request);
    if (!invoice) return json({ detail: 'No encontrado.' }, 404);
    const setup = this.pdfs.get(`${this.company(request)}:${String(invoice.id)}`) ?? {};
    const filename =
      setup.filename ??
      (invoice.number ? `${invoice.number}.pdf` : `borrador-${String(invoice.id)}.pdf`);
    const headers: Record<string, string> = {
      'Content-Type': 'application/pdf',
      'Content-Disposition': `${params.get('inline') === '1' ? 'inline' : 'attachment'}; filename="${filename}"`,
    };
    if (setup.missingCustomer) headers['X-Customer-Data-Missing'] = setup.missingCustomer;
    if (setup.missingIssuer) headers['X-Issuer-Data-Missing'] = setup.missingIssuer;
    return new Response('%PDF-1.4 falso', {
      status: 200,
      headers,
    });
  }
}
