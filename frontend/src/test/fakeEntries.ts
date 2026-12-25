/**
 * Backend falso de asientos para las pruebas: diarios, `entries/` (lista, detalle, alta y
 * reversión) y los informes `general-journal/` y `centralization/`, por empresa (según el
 * Host), con la forma de los serializers reales (backend/apps/accounting/serializers.py,
 * views.py y report_views.py), sus parámetros estrictos y las reglas y mensajes de
 * `services.py` y `reports.py` que usan las pantallas: roles (antes de buscar el asiento),
 * campos desconocidos, fecha no futura y en periodo abierto, diario activo, justificante
 * obligatorio y no reservado a facturas, cuentas que admiten movimientos, tercero
 * obligatorio o prohibido y activo, un solo lado por línea, decimales de la moneda base,
 * cuadre, restricciones de la reversión e `Idempotency-Key`.
 * Migración 0021: la reversión es un storno (mismas líneas y columnas, importes en
 * negativo) y el número de registro vuelve a 1 en cada ejercicio (`fiscal_year`); la foto
 * fija de los informes usa el número de contabilización global (`posting_number`), que
 * no se publica en los asientos.
 * `fakeEntriesFidelity.test.ts` comprueba cada regla y que los mensajes siguen en Python.
 *
 * Usa las cuentas y los ejercicios de un `FakeAccounting` y los terceros de un
 * `FakeParties` (si se da). Los importes se suman con BigInt sobre texto decimal (solo en
 * pruebas). No reproduce los mensajes de DRF de tipos erróneos (número en lugar de texto,
 * fecha mal escrita en el cuerpo), la validación de caracteres de control, la moneda
 * extranjera en el alta (la interfaz no la envía) ni las reglas de cuentas y terceros
 * desactivados de la reversión.
 */
import { apiConfig } from '../api/config';
import { todayIn } from '../format/today';
import type { FakeAccounting, RawAccount } from './fakeAccounting';
import { companyIdForHost, hostScoped, json, type RecordedRequest } from './fakeApi';
import type { FakeParties, RawParty } from './fakeParties';

type Role = 'admin' | 'accountant' | 'viewer';
type Handler = (request: RecordedRequest) => Response;
type FieldErrors = Record<string, unknown>;

export interface RawJournal {
  id: number;
  code: string;
  name: string;
  is_active: boolean;
  created_at: string;
}

/** Línea tal como la da LineOutputSerializer (Debe y Haber con 2 decimales). */
export interface RawEntryLine {
  line_no: number;
  account: number;
  account_code: string;
  account_name: string;
  debit: string;
  credit: string;
  description: string;
  currency: string | null;
  amount_currency: string | null;
  exchange_rate: string | null;
  party: number | null;
  party_code: string | null;
  party_name: string | null;
}

export interface RawEntry {
  id: number;
  number: string;
  /** Por ejercicio (vuelve a 1 en cada uno). */
  registration_number: number;
  /** Id del ejercicio que contiene la fecha. */
  fiscal_year: number;
  /** Solo del falso (no se publica): número de contabilización global de la empresa. */
  posting_number: number;
  journal: number;
  journal_code: string;
  year: number;
  sequence_number: number;
  date: string;
  description: string;
  document_reference: string;
  document_date: string | null;
  line_count: number;
  reversal_of: number | null;
  reversal_of_number: string | null;
  reversed_by: number | null;
  reversed_by_number: string | null;
  created_at: string;
  created_by_email: string;
  lines: RawEntryLine[];
  /** Solo del falso: número de la factura emitida que generó el asiento. */
  invoice_number?: string | null;
}

let nextId = 9000;
const newId = () => (nextId += 1);

export function journal(
  id: number,
  code: string,
  name: string,
  options: Partial<Omit<RawJournal, 'id' | 'code' | 'name'>> = {},
): RawJournal {
  return { id, code, name, is_active: true, created_at: '2026-01-01T08:00:00Z', ...options };
}

/** Diarios de ejemplo: OD, VE (ventas) y BQ (banco, desactivado). */
export function sampleJournals(): RawJournal[] {
  return [
    journal(1, 'BQ', 'Banco', { is_active: false }),
    journal(2, 'OD', 'Operaciones diversas'),
    journal(3, 'VE', 'Ventas'),
  ];
}

/** models.format_entry_number */
export function entryNumber(code: string, year: number, sequence: number): string {
  return `${code}-${String(year)}-${String(sequence).padStart(6, '0')}`;
}

/** Línea de asiento en moneda base (Debe y Haber con 2 decimales, como DecimalField). */
export function entryLine(
  lineNo: number,
  account: Pick<RawAccount, 'id' | 'code' | 'name'>,
  debit: string,
  credit: string,
  options: Partial<RawEntryLine> = {},
): RawEntryLine {
  return {
    line_no: lineNo,
    account: account.id,
    account_code: account.code,
    account_name: account.name,
    debit: twoDecimals(debit),
    credit: twoDecimals(credit),
    description: '',
    currency: null,
    amount_currency: null,
    exchange_rate: null,
    party: null,
    party_code: null,
    party_name: null,
    ...options,
  };
}

/**
 * Asiento con su número calculado; `registration` y `posting` por defecto = `id`, en el
 * ejercicio 1.
 */
export function rawEntry(
  id: number,
  journalRow: Pick<RawJournal, 'id' | 'code'>,
  sequence: number,
  date: string,
  lines: RawEntryLine[],
  options: Partial<RawEntry> = {},
): RawEntry {
  const year = Number(date.slice(0, 4));
  return {
    id,
    number: entryNumber(journalRow.code, year, sequence),
    registration_number: id,
    fiscal_year: 1,
    posting_number: id,
    journal: journalRow.id,
    journal_code: journalRow.code,
    year,
    sequence_number: sequence,
    date,
    description: `Asiento ${String(id)}`,
    document_reference: `DOC-${String(id)}`,
    document_date: null,
    line_count: lines.length,
    reversal_of: null,
    reversal_of_number: null,
    reversed_by: null,
    reversed_by_number: null,
    created_at: `${date}T09:00:00Z`,
    created_by_email: 'ana@example.com',
    lines,
    invoice_number: null,
    ...options,
  };
}

// --------------------------------------------------------------- decimales (BigInt)

const CURRENCY_DECIMALS: Record<string, number> = { XAF: 0, EUR: 2, USD: 2 };

function scaleOf(value: string): number {
  return value.split('.')[1]?.length ?? 0;
}

function toUnits(value: string, places: number): bigint {
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value);
  if (!match) throw new Error(`Importe no válido en el falso: ${value}`);
  const [, sign = '', integer = '0', fraction = ''] = match;
  const units = BigInt(integer + fraction.padEnd(places, '0').slice(0, places));
  return sign === '-' ? -units : units;
}

function fromUnits(units: bigint, places: number): string {
  const negative = units < 0n;
  const digits = (negative ? -units : units).toString().padStart(places + 1, '0');
  const integer = digits.slice(0, digits.length - places);
  const text = places > 0 ? `${integer}.${digits.slice(-places)}` : integer;
  return negative ? `-${text}` : text;
}

function twoDecimals(value: string): string {
  return fromUnits(toUnits(value, 2), 2);
}

/** Suma como Decimal de Python: la escala del resultado es la mayor de los sumandos. */
function decimalSum(values: readonly string[]): string {
  const places = Math.max(0, ...values.map(scaleOf));
  return fromUnits(
    values.reduce((sum, value) => sum + toUnits(value, places), 0n),
    places,
  );
}

/** Distinto de cero (con o sin signo). */
const isPositive = (value: string) => /[1-9]/.test(value);

/** Cambia el signo (storno); el cero se queda como está. */
function negate(value: string): string {
  if (!isPositive(value)) return value;
  return value.startsWith('-') ? value.slice(1) : `-${value}`;
}

// ---------------------------------------------------------------------- mensajes

const roleDenied = () => json({ detail: 'Tu rol no permite esta acción.' }, 403);
const notFound = () => json({ detail: 'No encontrado.' }, 404);
const DRF_REQUIRED = 'Este campo es requerido.';
const UNKNOWN_FIELD = 'Campo no admitido.';
const DATE_INVALID = 'Fecha no válida: usa el formato AAAA-MM-DD (p. ej. 2026-03-31).';
const PAGE_INVALID = 'El número de página debe ser un entero.';
const PAGE_SIZE_INVALID = 'El tamaño de página debe ser un entero.';
const AMOUNT_INVALID = 'Importe no válido: solo dígitos, como máximo 18 enteros y 2 decimales.';
const AMOUNT_NOT_STRING = 'Envía el importe como texto (p. ej. "1000.50"), no como número.';
const IDEMPOTENCY_REUSED =
  'La clave Idempotency-Key ya se usó en las últimas 24 horas con una petición distinta. Para una operación nueva, usa una clave nueva.';
const IDEMPOTENCY_INVALID =
  'La cabecera Idempotency-Key debe tener de 1 a 255 caracteres ASCII visibles, sin espacios.';
const AMOUNT_RE = /^[0-9]{1,18}(\.[0-9]{1,2})?$/;
/** serializers.NEGATIVE_RE: importe negativo bien formado (signo ASCII o U+2212). */
const NEGATIVE_RE = /^[-\u2212][0-9]{1,18}(\.[0-9]{1,10})?$/;
const AMOUNT_NEGATIVE =
  'Los importes negativos no se admiten al registrar un asiento: solo los genera la corrección (storno) de un asiento. Para anular un asiento, usa «Revertir».';
const INVOICE_LOOKALIKE = /^fv[\s\-_./]*\d{4}[\s\-_./]*\d{6,}$/;
const LEGACY_DOCUMENT_REFERENCE = 'Sin justificante (asiento anterior a los diarios)';
const MAX_ENTRY_LINES = 500;
const DOCUMENT_REFERENCE_MAX_LENGTH = 100;

class EntryError extends Error {}

function omit(raw: RawEntry, keys: readonly (keyof RawEntry)[]): Partial<RawEntry> {
  return Object.fromEntries(
    Object.entries(raw).filter(([key]) => !(keys as readonly string[]).includes(key)),
  );
}

function bodyOf(request: RecordedRequest): Record<string, unknown> {
  return request.body ? (JSON.parse(request.body) as Record<string, unknown>) : {};
}

/** StrictQueryParamsMixin: repetidos y desconocidos -> 400. */
function strictParams(url: string, known: readonly string[]): Response | URLSearchParams {
  const params = new URL(url, 'http://test').searchParams;
  const keys = [...params.keys()];
  const repeated = [...new Set(keys.filter((key, index) => keys.indexOf(key) !== index))].sort();
  if (repeated.length > 0) {
    return json(Object.fromEntries(repeated.map((key) => [key, ['Parámetro repetido.']])), 400);
  }
  const unknown = keys.filter((key) => !known.includes(key)).sort();
  if (unknown.length > 0) {
    return json(Object.fromEntries(unknown.map((key) => [key, ['Parámetro no admitido.']])), 400);
  }
  return params;
}

function isIsoDate(value: unknown): value is string {
  if (typeof value !== 'string' || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(value)) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

function queryDate(errors: FieldErrors, params: URLSearchParams, key: string): string | null {
  const value = params.get(key);
  if (value === null) return null;
  if (!isIsoDate(value)) {
    errors[key] = [DATE_INVALID];
    return null;
  }
  return value;
}

function queryInteger(
  errors: FieldErrors,
  params: URLSearchParams,
  key: string,
  invalid: string,
  max: number,
  fallback: number,
): number {
  const value = params.get(key);
  if (value === null) return fallback;
  if (!/^[0-9]{1,19}$/.test(value)) {
    errors[key] = [invalid];
    return fallback;
  }
  const number = Number(value);
  if (number < 1) errors[key] = ['Asegúrese de que este valor es mayor o igual a 1.'];
  else if (number > max)
    errors[key] = [`Asegúrese de que este valor es menor o igual a ${String(max)}.`];
  return number;
}

/** «Hoy» del servidor (Africa/Malabo), con el reloj (falso o no) de la prueba. */
function serverToday(): string {
  return todayIn(apiConfig.businessTimeZone);
}

function periodText(start: string, end: string): string {
  return `del ${start} al ${end}`;
}

/** Party.__str__: «código razón social» o solo la razón social. */
function partyText(raw: RawParty): string {
  return raw.code ? `${raw.code} ${raw.name}` : raw.name;
}

interface LineIn {
  account: RawAccount;
  debit: string;
  credit: string;
  description: string;
  party: RawParty | null;
  currency: string | null;
  amount_currency: string | null;
  exchange_rate: string | null;
}

// ---------------------------------------------------------------------------- falso

export class FakeEntries {
  readonly journals = new Map<string, RawJournal[]>();
  readonly entries = new Map<string, RawEntry[]>();
  readonly roles = new Map<string, Role>();
  readonly currencies = new Map<string, string>();
  /** Respuestas guardadas por `Idempotency-Key` (empresa + ruta + clave). */
  readonly idempotency = new Map<string, { body: string; response: unknown }>();
  pageSize = 50;
  /** Tamaño de página por defecto del libro diario (reports.GENERAL_JOURNAL_PAGE_SIZE). */
  reportPageSize = 50;
  private readonly accounting: FakeAccounting;
  private readonly parties: FakeParties | null;

  constructor(init: {
    accounting: FakeAccounting;
    parties?: FakeParties;
    journals?: Record<string, RawJournal[]>;
    entries?: Record<string, RawEntry[]>;
    roles?: Record<string, Role>;
    currencies?: Record<string, string>;
  }) {
    this.accounting = init.accounting;
    this.parties = init.parties ?? null;
    for (const [company, list] of Object.entries(init.journals ?? {})) {
      this.journals.set(company, list);
    }
    for (const [company, list] of Object.entries(init.entries ?? {})) {
      this.entries.set(company, list);
    }
    for (const [company, role] of Object.entries(init.roles ?? {})) this.roles.set(company, role);
    for (const [company, code] of Object.entries(init.currencies ?? {})) {
      this.currencies.set(company, code);
    }
  }

  private company(request: RecordedRequest): string {
    return companyIdForHost(request.host) ?? '';
  }

  private role(company: string): Role {
    return this.roles.get(company) ?? 'admin';
  }

  private currency(company: string): string {
    return this.currencies.get(company) ?? 'XAF';
  }

  private journalsOf(company: string): RawJournal[] {
    return this.journals.get(company) ?? [];
  }

  entriesOf(company: string): RawEntry[] {
    let list = this.entries.get(company);
    if (!list) {
      list = [];
      this.entries.set(company, list);
    }
    return list;
  }

  private accountsOf(company: string): RawAccount[] {
    return this.accounting.accounts.get(company) ?? [];
  }

  private partiesOf(company: string): RawParty[] {
    return this.parties?.parties.get(company) ?? [];
  }

  routes(): Record<string, Handler> {
    return hostScoped({
      '/accounting/journals/': (request) => this.listJournals(request),
      '/accounting/entries/': (request) =>
        request.method === 'POST' ? this.create(request) : this.list(request),
      '/accounting/entries/*/': (request) => this.detail(request),
      '/accounting/entries/*/*/': (request) => this.reverse(request),
      '/accounting/reports/general-journal/': (request) => this.generalJournal(request),
      '/accounting/reports/centralization/': (request) => this.centralization(request),
    });
  }

  // ------------------------------------------------------------------- lectura

  private page<T>(path: string, list: T[], params: URLSearchParams) {
    const page = Number(params.get('page') ?? '1');
    const pages = Math.max(1, Math.ceil(list.length / this.pageSize));
    if (page > pages) return null;
    const link = (target: number) => {
      const next = new URLSearchParams(params);
      next.set('page', String(target));
      return `http://test/api${path}?${next.toString()}`;
    };
    const start = (page - 1) * this.pageSize;
    return {
      count: list.length,
      next: page < pages ? link(page + 1) : null,
      previous: page > 1 ? link(page - 1) : null,
      results: list.slice(start, start + this.pageSize),
    };
  }

  private listJournals(request: RecordedRequest) {
    if (request.method !== 'GET') return roleDenied();
    const params = new URL(request.url, 'http://test').searchParams;
    const sorted = [...this.journalsOf(this.company(request))].sort((a, b) =>
      a.code < b.code ? -1 : 1,
    );
    const page = this.page(apiConfig.endpoints.journals, sorted, params);
    if (!page) return json({ detail: 'Página inválida.' }, 404);
    return json({
      ...page,
      results: page.results.map(({ id, code, name, is_active, created_at }) => ({
        id,
        code,
        name,
        is_active,
        created_at,
      })),
    });
  }

  /** EntrySerializer (lista): sin líneas ni email. */
  summary(raw: RawEntry) {
    return omit(raw, ['lines', 'created_by_email', 'invoice_number', 'posting_number']);
  }

  /** EntryDetailSerializer: el lector no recibe `created_by_email` (D-093). */
  serialize(raw: RawEntry, role: Role) {
    return omit(
      raw,
      role === 'viewer'
        ? ['invoice_number', 'created_by_email', 'posting_number']
        : ['invoice_number', 'posting_number'],
    );
  }

  private list(request: RecordedRequest) {
    const company = this.company(request);
    const params = strictParams(request.url, [
      'journal',
      'order',
      'date_from',
      'date_to',
      'search',
      'page',
    ]);
    if (params instanceof Response) return params;
    const errors: FieldErrors = {};
    const journalText = params.get('journal');
    if (journalText !== null && !/^[0-9]{1,19}$/.test(journalText)) {
      errors['journal'] = ['Introduzca un número entero válido.'];
    }
    const order = params.get('order') ?? 'number';
    if (!['number', 'registration', 'date'].includes(order)) {
      errors['order'] = ['Orden no válido: usa number, registration o date.'];
    }
    const from = queryDate(errors, params, 'date_from');
    const to = queryDate(errors, params, 'date_to');
    queryInteger(errors, params, 'page', PAGE_INVALID, Number.MAX_SAFE_INTEGER, 1);
    if (Object.keys(errors).length === 0 && from !== null && to !== null && from > to) {
      errors['non_field_errors'] = ['date_from no puede ser posterior a date_to.'];
    }
    if (Object.keys(errors).length > 0) return json(errors, 400);
    let list = [...this.entriesOf(company)];
    if (journalText !== null) list = list.filter((raw) => String(raw.journal) === journalText);
    if (from !== null) list = list.filter((raw) => raw.date >= from);
    if (to !== null) list = list.filter((raw) => raw.date <= to);
    const term = params.get('search')?.trim().toLowerCase();
    if (term)
      list = list.filter((row) =>
        [row.number, row.description, row.document_reference].some((text) =>
          text.toLowerCase().includes(term),
        ),
      );
    const byRegistration = this.registrationOrder(company);
    const compare = (a: RawEntry, b: RawEntry): number => {
      if (order === 'registration') return byRegistration(a, b);
      if (order === 'date') {
        return a.date === b.date
          ? a.registration_number - b.registration_number
          : a.date < b.date
            ? -1
            : 1;
      }
      if (a.year !== b.year) return a.year - b.year;
      if (a.journal_code !== b.journal_code) return a.journal_code < b.journal_code ? -1 : 1;
      return a.sequence_number - b.sequence_number;
    };
    list.sort(compare);
    const page = this.page(apiConfig.endpoints.entries, list, params);
    if (!page) return json({ detail: 'Página inválida.' }, 404);
    return json({ ...page, results: page.results.map((raw) => this.summary(raw)) });
  }

  /** Orden de registro (0021): inicio del ejercicio y número de registro. */
  private registrationOrder(company: string) {
    const years = this.accounting.fiscalYears.get(company) ?? [];
    const start = (raw: RawEntry) =>
      years.find((year) => year.id === raw.fiscal_year)?.start_date ?? '';
    return (a: RawEntry, b: RawEntry): number =>
      start(a) === start(b)
        ? a.registration_number - b.registration_number
        : start(a) < start(b)
          ? -1
          : 1;
  }

  private pathParts(request: RecordedRequest): string[] {
    return (request.url.split('?')[0] ?? '').replace(/^\/api/, '').split('/');
  }

  /** Como la URL de DRF (`[^/.]+`) y `get_object`: "007" es el asiento 7. */
  private find(company: string, idText: string | undefined): RawEntry | undefined {
    if (idText === undefined || !/^[0-9]+$/.test(idText)) return undefined;
    return this.entriesOf(company).find((raw) => raw.id === Number(idText));
  }

  private detail(request: RecordedRequest) {
    const company = this.company(request);
    if (request.method !== 'GET') return roleDenied();
    const target = this.find(company, this.pathParts(request)[3]);
    if (!target) return notFound();
    return json(this.serialize(target, this.role(company)));
  }

  // ------------------------------------------------------------------ escritura

  /**
   * idempotency.run: clave con formato válido; la misma clave con el mismo contenido
   * repite la respuesta (201); con otro contenido, 422. Un error no gasta la clave.
   */
  private idempotent(
    request: RecordedRequest,
    endpoint: string,
    handler: () => Response,
  ): Response {
    const key = request.headers['idempotency-key'];
    if (key === undefined) return handler();
    if (!/^[!-~]{1,255}$/.test(key)) return json({ detail: IDEMPOTENCY_INVALID }, 400);
    const company = this.company(request);
    const body = bodyOf(request);
    const canonical = JSON.stringify(body, Object.keys(body).sort());
    const id = `${company}:${endpoint}:${key}`;
    const saved = this.idempotency.get(id);
    if (saved) {
      if (saved.body !== canonical) return json({ detail: IDEMPOTENCY_REUSED }, 422);
      return json(saved.response, 201, { 'Idempotent-Replayed': 'true' });
    }
    this.lastCreated = null;
    const response = handler();
    if (response.status === 201)
      this.idempotency.set(id, { body: canonical, response: this.lastCreated });
    return response;
  }

  /** Cuerpo del último 201 (lo guarda la idempotencia). */
  private lastCreated: unknown = null;

  private create(request: RecordedRequest) {
    const company = this.company(request);
    const role = this.role(company);
    if (role === 'viewer') return roleDenied();
    return this.idempotent(request, apiConfig.endpoints.entries, () => {
      const body = bodyOf(request);
      const parsed = this.entrySerializer(company, body);
      if (parsed instanceof Response) return parsed;
      try {
        const created = this.post(company, parsed);
        this.lastCreated = this.serialize(created, role);
        return json(this.lastCreated, 201);
      } catch (error) {
        if (error instanceof EntryError) return json({ detail: error.message }, 400);
        throw error;
      }
    });
  }

  /** EntryCreateSerializer: campos, formas y existencia de diario, cuentas y terceros. */
  private entrySerializer(company: string, body: Record<string, unknown>): Response | PostInput {
    const known = [
      'journal',
      'date',
      'description',
      'document_reference',
      'document_date',
      'lines',
    ];
    const unknown = Object.keys(body).filter((key) => !known.includes(key));
    if (unknown.length > 0) {
      return json(Object.fromEntries(unknown.map((key) => [key, [UNKNOWN_FIELD]])), 400);
    }
    const errors: FieldErrors = {};
    for (const field of ['journal', 'date', 'description', 'document_reference', 'lines']) {
      if (!(field in body)) errors[field] = [DRF_REQUIRED];
    }
    let journalRow: RawJournal | undefined;
    if ('journal' in body) {
      journalRow = this.journalsOf(company).find((row) => row.id === body['journal']);
      if (!journalRow) errors['journal'] = ['El diario no existe.'];
    }
    for (const field of ['date', 'document_date'] as const) {
      const value = body[field];
      if (field in body && !(field === 'document_date' && value === null) && !isIsoDate(value)) {
        errors[field] = [
          'Fecha con formato erróneo. Use uno de los siguientes formatos en su lugar: YYYY-MM-DD.',
        ];
      }
    }
    for (const [field, max] of [
      ['description', 255],
      ['document_reference', DOCUMENT_REFERENCE_MAX_LENGTH],
    ] as const) {
      const value = body[field];
      if (!(field in body)) continue;
      if (typeof value !== 'string' || value.trim() === '') {
        errors[field] = ['Este campo no puede estar en blanco.'];
      } else if (Array.from(value.trim()).length > max) {
        errors[field] = [`Asegúrese de que este campo no tenga más de ${String(max)} caracteres.`];
      }
    }
    const lines: LineIn[] = [];
    if ('lines' in body) {
      const rawLines = body['lines'];
      if (!Array.isArray(rawLines)) {
        errors['lines'] = [
          'Se esperaba una lista de elementos pero se recibió un dato del tipo "dict".',
        ];
      } else if (rawLines.length < 2) {
        errors['lines'] = ['Un asiento necesita al menos dos líneas.'];
      } else if (rawLines.length > MAX_ENTRY_LINES) {
        errors['lines'] = [`Un asiento admite como máximo ${String(MAX_ENTRY_LINES)} líneas.`];
      } else {
        const lineErrors: Record<string, Record<string, string[]>> = {};
        rawLines.forEach((raw: unknown, index) => {
          const result = this.lineSerializer(company, raw);
          if ('errors' in result) lineErrors[String(index)] = result.errors;
          else lines.push(result.line);
        });
        if (Object.keys(lineErrors).length > 0) errors['lines'] = lineErrors;
      }
    }
    if (Object.keys(errors).length > 0) return json(errors, 400);
    return {
      journal: journalRow as RawJournal,
      date: body['date'] as string,
      description: body['description'] as string,
      document_reference: body['document_reference'] as string,
      document_date: (body['document_date'] as string | null | undefined) ?? null,
      lines,
    };
  }

  private lineSerializer(
    company: string,
    raw: unknown,
  ): { line: LineIn } | { errors: Record<string, string[]> } {
    const errors: Record<string, string[]> = {};
    const line = (typeof raw === 'object' && raw !== null ? raw : {}) as Record<string, unknown>;
    const known = [
      'account',
      'debit',
      'credit',
      'description',
      'currency',
      'amount_currency',
      'exchange_rate',
      'party',
    ];
    const unknown = Object.keys(line).filter((key) => !known.includes(key));
    if (unknown.length > 0) {
      return { errors: Object.fromEntries(unknown.map((key) => [key, [UNKNOWN_FIELD]])) };
    }
    if (!('account' in line)) errors['account'] = [DRF_REQUIRED];
    const amounts: Record<'debit' | 'credit', string> = { debit: '0', credit: '0' };
    for (const side of ['debit', 'credit'] as const) {
      const value = line[side];
      if (value === undefined) continue;
      if (typeof value !== 'string') errors[side] = [AMOUNT_NOT_STRING];
      else if (NEGATIVE_RE.test(value)) errors[side] = [AMOUNT_NEGATIVE];
      else if (!AMOUNT_RE.test(value)) errors[side] = [AMOUNT_INVALID];
      else amounts[side] = value;
    }
    const account = this.accountsOf(company).find((item) => item.id === line['account']);
    if ('account' in line && !account) errors['account'] = ['La cuenta no existe.'];
    const partyId = line['party'] ?? null;
    const party =
      partyId === null
        ? null
        : (this.partiesOf(company).find((item) => item.id === partyId) ?? null);
    if (partyId !== null && party === null) errors['party'] = ['El tercero no existe.'];
    if (Object.keys(errors).length > 0) return { errors };
    return {
      line: {
        account: account as RawAccount,
        debit: amounts.debit,
        credit: amounts.credit,
        description: typeof line['description'] === 'string' ? line['description'] : '',
        party,
        currency: (line['currency'] as string | null | undefined) ?? null,
        amount_currency: (line['amount_currency'] as string | null | undefined) ?? null,
        exchange_rate: (line['exchange_rate'] as string | null | undefined) ?? null,
      },
    };
  }

  /** services._check_entry_date */
  private checkEntryDate(date: string): string {
    const today = serverToday();
    if (date > today) {
      throw new EntryError(
        `La fecha del asiento (${date}) no puede ser posterior a hoy (${today}).`,
      );
    }
    return today;
  }

  /** services._lock_open_period, con los ejercicios del FakeAccounting. */
  private checkOpenPeriod(company: string, date: string) {
    const periods = (this.accounting.fiscalYears.get(company) ?? [])
      .flatMap((year) => year.periods)
      .filter((period) => period.start_date <= date)
      .sort((a, b) => (a.start_date < b.start_date ? 1 : -1));
    const period = periods[0];
    if (!period || period.end_date < date) {
      throw new EntryError(
        `No se puede contabilizar con fecha ${date}: ningún ejercicio contable de la empresa cubre esa fecha. Un administrador debe crear el ejercicio antes.`,
      );
    }
    const text = periodText(period.start_date, period.end_date);
    if (period.status === 'locked') {
      throw new EntryError(
        `No se puede contabilizar con fecha ${date}: el periodo ${text} está bloqueado. Un administrador puede desbloquearlo.`,
      );
    }
    if (period.status !== 'open') {
      throw new EntryError(
        `No se puede contabilizar con fecha ${date}: el periodo ${text} está cerrado y el cierre es definitivo.`,
      );
    }
  }

  /** services._post_entry con _validate_header, _validate_entry y _validate_line. */
  private post(company: string, input: PostInput, reversalOf: RawEntry | null = null): RawEntry {
    this.checkEntryDate(input.date);
    this.checkOpenPeriod(company, input.date);
    const journalRow = input.journal;
    const description = input.description.trim();
    const reference = input.document_reference.trim();
    // _validate_header
    if (!journalRow.is_active && reversalOf === null) {
      throw new EntryError(`El diario ${journalRow.code} está desactivado.`);
    }
    const today = this.checkEntryDate(input.date);
    if (reference === '') throw new EntryError('La referencia del justificante es obligatoria.');
    if (reference.length > DOCUMENT_REFERENCE_MAX_LENGTH) {
      throw new EntryError(
        `La referencia del justificante admite como máximo ${String(DOCUMENT_REFERENCE_MAX_LENGTH)} caracteres.`,
      );
    }
    if (reference === LEGACY_DOCUMENT_REFERENCE) {
      throw new EntryError(
        'Esa referencia de justificante está reservada a los asientos migrados: indica el justificante real.',
      );
    }
    if (INVOICE_LOOKALIKE.test(reference.normalize('NFKC').toLowerCase().trim())) {
      throw new EntryError(
        `El justificante ${reference} se parece a un número de factura de venta (FV-AAAA-NNNNNN), forma reservada a los asientos que genera la emisión de facturas: usa otra referencia. Si es la factura de un tercero, añade un prefijo (p. ej. «PROV FV…»).`,
      );
    }
    if (input.document_date !== null && input.document_date > today) {
      throw new EntryError(
        `La fecha del justificante (${input.document_date}) no puede ser posterior a hoy (${today}).`,
      );
    }
    // _validate_entry
    if (description === '') throw new EntryError('El concepto del asiento es obligatorio.');
    const lines = input.lines;
    if (lines.length < 2) throw new EntryError('Un asiento necesita al menos dos líneas.');
    const base = this.currency(company);
    const accounts = this.accountsOf(company);
    const isReversal = reversalOf !== null;
    lines.forEach((line, index) => {
      const n = String(index + 1);
      const { account, party } = line;
      if (!account.is_active && !isReversal) {
        throw new EntryError(`Línea ${n}: la cuenta ${account.code} está desactivada.`);
      }
      if (accounts.some((item) => item.parent === account.id)) {
        throw new EntryError(
          `Línea ${n}: la cuenta ${account.code} tiene subcuentas; usa una subcuenta.`,
        );
      }
      if (!account.allows_posting) {
        throw new EntryError(
          `Línea ${n}: la cuenta ${account.code} es solo de agrupación y no admite movimientos; usa una subcuenta.`,
        );
      }
      if (account.requires_party && party === null) {
        throw new EntryError(
          `Línea ${n}: la cuenta ${account.code} exige un tercero (cliente, proveedor...).`,
        );
      }
      if (!account.requires_party && party !== null) {
        throw new EntryError(`Línea ${n}: la cuenta ${account.code} no admite tercero.`);
      }
      if (party !== null && !party.is_active && !isReversal) {
        throw new EntryError(`Línea ${n}: el tercero ${partyText(party)} está desactivado.`);
      }
      const decimals = CURRENCY_DECIMALS[base] ?? 2;
      for (const [label, amount] of [
        ['Debe', line.debit],
        ['Haber', line.credit],
      ] as const) {
        const fraction = amount.split('.')[1] ?? '';
        if (/[1-9]/.test(fraction.slice(decimals))) {
          throw new EntryError(
            `Línea ${n}: ${label} admite como máximo ${String(decimals)} decimales en ${base}.`,
          );
        }
      }
      if (isPositive(line.debit) === isPositive(line.credit)) {
        throw new EntryError(`Línea ${n}: indica un importe en el Debe o en el Haber, no ambos.`);
      }
    });
    const totalDebit = decimalSum(lines.map((line) => line.debit));
    const totalCredit = decimalSum(lines.map((line) => line.credit));
    if (toUnits(totalDebit, 2) !== toUnits(totalCredit, 2)) {
      throw new EntryError(`El asiento no cuadra: Debe ${totalDebit} y Haber ${totalCredit}.`);
    }

    const list = this.entriesOf(company);
    const year = Number(input.date.slice(0, 4));
    const sequence =
      Math.max(
        0,
        ...list
          .filter((raw) => raw.journal === journalRow.id && raw.year === year)
          .map((raw) => raw.sequence_number),
      ) + 1;
    // 0021: número de registro por ejercicio y número de contabilización global.
    const fiscalYear = (this.accounting.fiscalYears.get(company) ?? []).find(
      (year) => year.start_date <= input.date && input.date <= year.end_date,
    );
    if (!fiscalYear) throw new Error('El falso no encuentra el ejercicio del asiento');
    const registration =
      Math.max(
        0,
        ...list
          .filter((raw) => raw.fiscal_year === fiscalYear.id)
          .map((raw) => raw.registration_number),
      ) + 1;
    const posting = Math.max(0, ...list.map((raw) => raw.posting_number)) + 1;
    const created = rawEntry(
      newId(),
      journalRow,
      sequence,
      input.date,
      lines.map((line, index) =>
        entryLine(index + 1, line.account, line.debit, line.credit, {
          description: line.description.trim(),
          currency: line.currency,
          amount_currency: line.amount_currency,
          exchange_rate: line.exchange_rate,
          party: line.party?.id ?? null,
          party_code: line.party ? line.party.code : null,
          party_name: line.party?.name ?? null,
        }),
      ),
      {
        registration_number: registration,
        fiscal_year: fiscalYear.id,
        posting_number: posting,
        description,
        document_reference: reference,
        document_date: input.document_date,
        reversal_of: reversalOf?.id ?? null,
        reversal_of_number: reversalOf?.number ?? null,
        created_at: new Date().toISOString(),
      },
    );
    list.push(created);
    if (reversalOf) {
      reversalOf.reversed_by = created.id;
      reversalOf.reversed_by_number = created.number;
    }
    return created;
  }

  private reverse(request: RecordedRequest) {
    const company = this.company(request);
    const [, , , idText, action] = this.pathParts(request);
    if (request.method !== 'POST' || action !== 'reverse') return notFound();
    // CompanyRolePermission deniega antes de buscar el asiento (403, no 404).
    const role = this.role(company);
    if (role === 'viewer') return roleDenied();
    const original = this.find(company, idText);
    if (!original) return notFound();
    const endpoint = `${apiConfig.endpoints.entries}${String(original.id)}/reverse/`;
    return this.idempotent(request, endpoint, () => {
      const body = bodyOf(request);
      const known = ['date', 'description', 'document_reference', 'document_date'];
      const unknown = Object.keys(body).filter((key) => !known.includes(key));
      if (unknown.length > 0) {
        return json(Object.fromEntries(unknown.map((key) => [key, [UNKNOWN_FIELD]])), 400);
      }
      const errors: FieldErrors = {};
      if (!('date' in body)) errors['date'] = [DRF_REQUIRED];
      if (!('document_reference' in body)) errors['document_reference'] = [DRF_REQUIRED];
      else if (
        typeof body['document_reference'] !== 'string' ||
        body['document_reference'].trim() === ''
      ) {
        errors['document_reference'] = ['Este campo no puede estar en blanco.'];
      }
      if (Object.keys(errors).length > 0) return json(errors, 400);
      try {
        const created = this.reverseEntry(company, original, {
          date: body['date'] as string,
          document_reference: body['document_reference'] as string,
          document_date: (body['document_date'] as string | null | undefined) ?? null,
          description: typeof body['description'] === 'string' ? body['description'] : '',
        });
        this.lastCreated = this.serialize(created, role);
        return json(this.lastCreated, 201);
      } catch (error) {
        if (error instanceof EntryError) return json({ detail: error.message }, 400);
        throw error;
      }
    });
  }

  /** services.reverse_entry */
  private reverseEntry(
    company: string,
    original: RawEntry,
    input: {
      date: string;
      document_reference: string;
      document_date: string | null;
      description: string;
    },
  ): RawEntry {
    if (original.reversal_of !== null) {
      throw new EntryError(
        `El asiento ${original.number} ya es una reversión; no se puede revertir.`,
      );
    }
    if (original.reversed_by !== null) {
      throw new EntryError(`El asiento ${original.number} ya está revertido.`);
    }
    if (original.invoice_number) {
      throw new EntryError(
        `El asiento ${original.number} es el de la factura ${original.invoice_number}: no se revierte. Una factura emitida se corrige con un abono.`,
      );
    }
    if (input.date < original.date) {
      throw new EntryError('La reversión no puede tener fecha anterior al asiento original.');
    }
    // Sin storno en otro ejercicio (decisión provisional del 17-12-2026, POR VERIFICAR).
    const year = (this.accounting.fiscalYears.get(company) ?? []).find(
      (item) => item.id === original.fiscal_year,
    );
    if (year && input.date > year.end_date) {
      const [y, m, d] = year.end_date.split('-');
      throw new EntryError(
        `El asiento ${original.number} es del ejercicio que terminó el ${String(d)}/${String(m)}/${String(y)}: no se puede corregir con un storno en otro ejercicio. Registra un asiento de corrección contra la cuenta 12 (errores de ejercicios anteriores).`,
      );
    }
    const journalRow = this.journalsOf(company).find((row) => row.id === original.journal);
    const accounts = this.accountsOf(company);
    const parties = this.partiesOf(company);
    const description = input.description.trim() || `Reversión del asiento ${original.number}`;
    return this.post(
      company,
      {
        journal: journalRow as RawJournal,
        date: input.date,
        description,
        document_reference: input.document_reference,
        document_date: input.document_date,
        // Storno (0021): mismas líneas y columnas, importes en negativo (también el de
        // moneda extranjera), mismo tercero, moneda y tipo de cambio.
        lines: original.lines.map((line) => ({
          account: accounts.find((item) => item.id === line.account) as RawAccount,
          debit: negate(line.debit),
          credit: negate(line.credit),
          description: line.description,
          party: line.party === null ? null : (parties.find((p) => p.id === line.party) ?? null),
          currency: line.currency,
          amount_currency: line.amount_currency === null ? null : negate(line.amount_currency),
          exchange_rate: line.exchange_rate,
        })),
      },
      original,
    );
  }

  // ------------------------------------------------------------------- informes

  /** reports.resolve_period: por defecto, del 1 de enero de hoy a hoy. */
  private reportPeriod(errors: FieldErrors, params: URLSearchParams) {
    const from = queryDate(errors, params, 'date_from');
    const to = queryDate(errors, params, 'date_to');
    const dateTo = to ?? serverToday();
    return { dateFrom: from ?? `${dateTo.slice(0, 4)}-01-01`, dateTo };
  }

  private static readonly PERIOD_REVERSED = () =>
    json(
      { detail: 'La fecha inicial (date_from) no puede ser posterior a la final (date_to).' },
      400,
    );

  /** report_views._snapshot: número de contabilización y su alias (mismo valor). */
  private snapshot(company: string) {
    const last = Math.max(0, ...this.entriesOf(company).map((raw) => raw.posting_number));
    return {
      last_posting_number: last,
      last_registration_number: last,
      generated_at: new Date().toISOString(),
    };
  }

  /**
   * reports.format_amount: decimales de la moneda base, sin «-0». Como el backend
   * (`traps[Inexact]`), falla si hubiera que redondear: nunca recorta cifras distintas de 0.
   */
  private money(company: string, value: string): string {
    const places = CURRENCY_DECIMALS[this.currency(company)] ?? 2;
    const fraction = /\.(\d+)$/.exec(value)?.[1] ?? '';
    if (/[1-9]/.test(fraction.slice(places))) {
      throw new Error(`format_amount: ${value} no cabe en ${places} decimales (Inexact)`);
    }
    return fromUnits(toUnits(value, places), places);
  }

  private generalJournal(request: RecordedRequest) {
    if (request.method !== 'GET') return roleDenied();
    const company = this.company(request);
    const params = strictParams(request.url, [
      'date_from',
      'date_to',
      'order',
      'page',
      'page_size',
    ]);
    if (params instanceof Response) return params;
    const errors: FieldErrors = {};
    const order = params.get('order') ?? 'date';
    if (!['date', 'registration'].includes(order)) {
      errors['order'] = ['Orden no válido: usa date o registration.'];
    }
    const page = queryInteger(errors, params, 'page', PAGE_INVALID, 10 ** 9, 1);
    const pageSize = queryInteger(
      errors,
      params,
      'page_size',
      PAGE_SIZE_INVALID,
      100,
      this.reportPageSize,
    );
    const { dateFrom, dateTo } = this.reportPeriod(errors, params);
    if (Object.keys(errors).length > 0) return json(errors, 400);
    if (dateFrom > dateTo) return FakeEntries.PERIOD_REVERSED();
    const byRegistration = this.registrationOrder(company);
    const inPeriod = this.entriesOf(company)
      .filter((raw) => raw.date >= dateFrom && raw.date <= dateTo)
      .sort((a, b) =>
        order === 'registration' || a.date === b.date
          ? byRegistration(a, b)
          : a.date < b.date
            ? -1
            : 1,
      );
    const numPages = Math.max(1, Math.ceil(inPeriod.length / pageSize));
    if (page > numPages) {
      return json({ detail: `La página ${String(page)} no existe: hay ${String(numPages)}.` }, 404);
    }
    const allLines = inPeriod.flatMap((raw) => raw.lines);
    return json({
      date_from: dateFrom,
      date_to: dateTo,
      currency: this.currency(company),
      ...this.snapshot(company),
      order,
      count: inPeriod.length,
      page,
      page_size: pageSize,
      num_pages: numPages,
      totals: {
        debit: this.money(company, decimalSum(allLines.map((line) => line.debit))),
        credit: this.money(company, decimalSum(allLines.map((line) => line.credit))),
      },
      results: inPeriod.slice((page - 1) * pageSize, page * pageSize).map((raw) => ({
        id: raw.id,
        registration_number: raw.registration_number,
        fiscal_year: raw.fiscal_year,
        number: raw.number,
        journal: raw.journal,
        journal_code: raw.journal_code,
        date: raw.date,
        description: raw.description,
        document_reference: raw.document_reference,
        document_date: raw.document_date,
        reversal_of: raw.reversal_of,
        reversal_of_number: raw.reversal_of_number,
        lines: raw.lines.map((line) => ({
          line_no: line.line_no,
          account: line.account,
          account_code: line.account_code,
          account_name: line.account_name,
          debit: this.money(company, line.debit),
          credit: this.money(company, line.credit),
          description: line.description,
        })),
      })),
    });
  }

  private centralization(request: RecordedRequest) {
    if (request.method !== 'GET') return roleDenied();
    const company = this.company(request);
    const params = strictParams(request.url, ['date_from', 'date_to']);
    if (params instanceof Response) return params;
    const errors: FieldErrors = {};
    const { dateFrom, dateTo } = this.reportPeriod(errors, params);
    if (Object.keys(errors).length > 0) return json(errors, 400);
    if (dateFrom > dateTo) return FakeEntries.PERIOD_REVERSED();
    const journals = this.journalsOf(company);
    type Row = { journal: RawJournal; debits: string[]; credits: string[] };
    const months = new Map<string, Map<number, Row>>();
    const totals = new Map<number, Row>();
    for (const raw of this.entriesOf(company)) {
      if (raw.date < dateFrom || raw.date > dateTo) continue;
      const journalRow = journals.find((row) => row.id === raw.journal);
      if (!journalRow) continue;
      const month = raw.date.slice(0, 7);
      const byJournal = months.get(month) ?? new Map<number, Row>();
      months.set(month, byJournal);
      for (const target of [byJournal, totals]) {
        const row = target.get(journalRow.id) ?? { journal: journalRow, debits: [], credits: [] };
        target.set(journalRow.id, row);
        for (const line of raw.lines) {
          row.debits.push(line.debit);
          row.credits.push(line.credit);
        }
      }
    }
    const rowOut = (row: Row) => ({
      journal: row.journal.id,
      journal_code: row.journal.code,
      journal_name: row.journal.name,
      journal_is_active: row.journal.is_active,
      debit: this.money(company, decimalSum(row.debits)),
      credit: this.money(company, decimalSum(row.credits)),
    });
    const sortRows = (rows: Iterable<Row>) =>
      [...rows].sort((a, b) => (a.journal.code < b.journal.code ? -1 : 1));
    const pair = (rows: Row[]) => ({
      debit: this.money(company, decimalSum(rows.flatMap((row) => row.debits))),
      credit: this.money(company, decimalSum(rows.flatMap((row) => row.credits))),
    });
    return json({
      date_from: dateFrom,
      date_to: dateTo,
      currency: this.currency(company),
      ...this.snapshot(company),
      months: [...months.keys()].sort().map((key) => {
        const rows = sortRows(months.get(key)?.values() ?? []);
        const year = Number(key.slice(0, 4));
        const month = Number(key.slice(5, 7));
        const lastDay = new Date(Date.UTC(year, month, 0)).toISOString().slice(0, 10);
        return {
          year,
          month,
          partial: `${key}-01` < dateFrom || lastDay > dateTo,
          journals: rows.map(rowOut),
          totals: pair(rows),
        };
      }),
      journals: sortRows(totals.values()).map(rowOut),
      totals: pair([...totals.values()]),
    });
  }
}

interface PostInput {
  journal: RawJournal;
  date: string;
  description: string;
  document_reference: string;
  document_date: string | null;
  lines: LineIn[];
}
