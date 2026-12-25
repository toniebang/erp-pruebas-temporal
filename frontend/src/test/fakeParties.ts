/**
 * Backend falso de terceros para las pruebas: `/api/parties/` y los informes
 * `party-ledger/` y `party-balance/`, por empresa (según el Host), con la forma de los
 * serializers reales (backend/apps/parties/serializers.py y
 * backend/apps/accounting/report_views.py), sus parámetros estrictos y las reglas y
 * mensajes de `apps/parties/services.py` que usan las pantallas: roles (comprobados
 * antes de buscar el tercero), ficha reducida del lector (D-065), campos obligatorios y
 * longitudes, código y NIF normalizados y únicos, país ISO, email, plazo de pago,
 * edición solo de lo indicado, desactivar solo con saldo cero e `Idempotency-Key`.
 * `fakePartiesFidelity.test.ts` comprueba cada regla.
 *
 * Los importes se suman con BigInt sobre texto decimal (solo en pruebas). Las longitudes
 * se cuentan como Python (puntos de código) y `search` rechaza los caracteres de control
 * e invisibles (`no_control_chars`). No reproduce esa validación en los campos del alta
 * ni el filtro `account` (id) de `party-ledger/`.
 */
import { apiConfig } from '../api/config';
import { todayIn } from '../format/today';
import { COUNTRY_CODES } from '../parties/countries';
import { companyIdForHost, hostScoped, json, type RecordedRequest } from './fakeApi';

type Role = 'admin' | 'accountant' | 'viewer';
type Handler = (request: RecordedRequest) => Response;
type FieldErrors = Record<string, string[]>;

export interface RawParty {
  id: number;
  code: string;
  name: string;
  trade_name: string;
  kind: 'company' | 'individual';
  is_customer: boolean;
  is_supplier: boolean;
  tax_id: string;
  country: string;
  legal_form: string;
  trade_register_number: string;
  /** Código ANIF (texto libre, formato POR VERIFICAR); lo reciben todos los roles. */
  anif_code: string;
  address: string;
  city: string;
  email: string;
  phone: string;
  notes: string;
  payment_term_days: number | null;
  is_active: boolean;
  created_at: string;
  created_by_email: string;
}

/** Línea de asiento con tercero (solo los datos que leen los informes). */
export interface RawPartyLine {
  party: number;
  entry: number;
  entry_number: string;
  /** Por ejercicio (0021). */
  registration_number: number;
  fiscal_year: number;
  journal_code: string;
  date: string;
  document_reference: string;
  entry_description: string;
  reversal_of_number: string | null;
  line_no: number;
  account: number;
  account_code: string;
  account_name: string;
  description: string;
  debit: string;
  credit: string;
}

let nextId = 5000;
const newId = () => (nextId += 1);

export function party(
  id: number,
  name: string,
  options: Partial<Omit<RawParty, 'id' | 'name'>> = {},
): RawParty {
  return {
    id,
    code: '',
    name,
    trade_name: '',
    kind: 'company',
    is_customer: false,
    is_supplier: false,
    tax_id: '',
    country: 'GQ',
    legal_form: '',
    trade_register_number: '',
    anif_code: '',
    address: '',
    city: '',
    email: '',
    phone: '',
    notes: '',
    payment_term_days: null,
    is_active: true,
    created_at: '2026-12-01T10:00:00Z',
    created_by_email: 'ana@example.com',
    ...options,
  };
}

/** Línea de mayor por defecto en la 411 Clientes del diario VE. */
export function partyLine(
  partyId: number,
  entry: number,
  date: string,
  debit: string,
  credit: string,
  options: Partial<RawPartyLine> = {},
): RawPartyLine {
  return {
    party: partyId,
    entry,
    entry_number: `VE-${date.slice(0, 4)}-${String(entry).padStart(6, '0')}`,
    registration_number: entry,
    fiscal_year: 1,
    journal_code: 'VE',
    date,
    document_reference: `FV-${String(entry)}`,
    entry_description: `Asiento ${String(entry)}`,
    reversal_of_number: null,
    line_no: 1,
    account: 3,
    account_code: '411',
    account_name: 'Clientes',
    description: '',
    debit,
    credit,
    ...options,
  };
}

/** Tres terceros: un cliente con código y NIF, un proveedor y uno desactivado. */
export function sampleParties(): RawParty[] {
  return [
    party(1, 'Construcciones Malabo SA', {
      code: 'CLI001',
      trade_name: 'Comalsa',
      is_customer: true,
      tax_id: 'GQ123456',
      legal_form: 'SA',
      trade_register_number: 'GQ-MAL-2020-B-123',
      anif_code: 'ANIF-2021-0045',
      city: 'Malabo',
      address: 'Calle de la Independencia 4',
      email: 'compras@comalsa.gq',
      phone: '+240 222 111 222',
      notes: 'Pagan por transferencia.',
      payment_term_days: 30,
    }),
    party(2, 'Distribuciones Bata SL', {
      code: 'PRV001',
      is_supplier: true,
      tax_id: 'GQ654321',
      city: 'Bata',
      kind: 'company',
    }),
    party(3, 'Eyang Obiang, Pedro', {
      kind: 'individual',
      is_customer: true,
      is_supplier: true,
      is_active: false,
      city: 'Ebebiyín',
    }),
  ];
}

// --------------------------------------------------------------- decimales (BigInt)

const CURRENCY_DECIMALS: Record<string, number> = { XAF: 0, EUR: 2, USD: 2 };

function toUnits(value: string, places: number): bigint {
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value);
  if (!match) throw new Error(`Importe no válido en el falso: ${value}`);
  const [, sign = '', integer = '0', fraction = ''] = match;
  const units = BigInt(integer + fraction.padEnd(places, '0').slice(0, places));
  return sign === '-' ? -units : units;
}

/** reports.format_amount: decimales de la moneda, sin "-0". */
function fromUnits(units: bigint, places: number): string {
  const negative = units < 0n;
  const digits = (negative ? -units : units).toString().padStart(places + 1, '0');
  const integer = digits.slice(0, digits.length - places);
  const text = places > 0 ? `${integer}.${digits.slice(-places)}` : integer;
  return negative ? `-${text}` : text;
}

// ---------------------------------------------------------------------- mensajes

const roleDenied = () => json({ detail: 'Tu rol no permite esta acción.' }, 403);
const notFound = () => json({ detail: 'No encontrado.' }, 404);
const DRF_REQUIRED = 'Este campo es requerido.';
const DRF_STRING = 'No es una cadena válida.';
const DRF_BOOLEAN = 'Debe ser un booleano válido.';
const drfMaxLength = (max: number) =>
  `Asegúrese de que este campo no tenga más de ${String(max)} caracteres.`;
const drfMin = (min: number) => `Asegúrese de que este valor es mayor o igual a ${String(min)}.`;
const drfMax = (max: number) => `Asegúrese de que este valor es menor o igual a ${String(max)}.`;
const DATE_INVALID = 'Fecha no válida: usa el formato AAAA-MM-DD (p. ej. 2026-03-31).';
const PAGE_INVALID = 'El número de página debe ser un entero.';
const PAGE_SIZE_INVALID = 'El tamaño de página debe ser un entero.';
const IDEMPOTENCY_REUSED =
  'La clave Idempotency-Key ya se usó en las últimas 24 horas con una petición distinta. Para una operación nueva, usa una clave nueva.';
const IDEMPOTENCY_INVALID =
  'La cabecera Idempotency-Key debe tener de 1 a 255 caracteres ASCII visibles, sin espacios.';

/** Campos del modelo y su máximo (`Party._meta`), y etiquetas de services._FREE_TEXT_LABELS. */
const MAX_LENGTHS = {
  code: 20,
  name: 200,
  trade_name: 200,
  tax_id: 50,
  country: 2,
  legal_form: 100,
  trade_register_number: 50,
  anif_code: 50,
  address: 255,
  city: 100,
  email: 254,
  phone: 30,
  notes: 500,
} as const;
type TextKey = keyof typeof MAX_LENGTHS;
const FREE_TEXT_LABELS: [TextKey, string][] = [
  ['trade_name', 'El nombre comercial'],
  ['legal_form', 'La forma jurídica'],
  ['trade_register_number', 'El número RCCM'],
  ['anif_code', 'El código ANIF'],
  ['address', 'La dirección'],
  ['city', 'La ciudad'],
  ['phone', 'El teléfono'],
  ['notes', 'Las notas'],
];
const EDITABLE = [
  'code',
  'name',
  'trade_name',
  'kind',
  'is_customer',
  'is_supplier',
  'tax_id',
  'country',
  'legal_form',
  'trade_register_number',
  'anif_code',
  'address',
  'city',
  'email',
  'phone',
  'notes',
  'payment_term_days',
] as const;
type EditableKey = (typeof EDITABLE)[number];
const CONTACT_FIELDS = ['address', 'email', 'phone', 'notes'] as const;
const CODE_REGEX = /^[A-Z0-9][A-Z0-9._/-]{0,19}$/;
// eslint-disable-next-line no-control-regex -- comprobación de ASCII
const ASCII = /^[\x00-\x7f]*$/;
const PRINTABLE_ASCII = /^[!-~]*$/;
/** Forma aproximada de EmailValidator de Django. */
const EMAIL = /^[^\s@]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$/;

/** Python `len()`: puntos de código, no unidades UTF-16 (un emoji cuenta 1). */
const pyLen = (value: string) => Array.from(value).length;
/** apps/core/text.has_control_chars: categorías Cc, Cf, Zl, Zp, Cs y rellenos invisibles. */
const CONTROL_CHARS =
  // eslint-disable-next-line no-misleading-character-class -- rangos sueltos a propósito (selectores de variante)
  /[\p{Cc}\p{Cf}\p{Zl}\p{Zp}\p{Cs}\u{034F}\u{115F}-\u{1160}\u{17B4}-\u{17B5}\u{180B}-\u{180F}\u{2800}\u{3164}\u{FE00}-\u{FE0F}\u{FFA0}\u{16FE4}\u{1D159}\u{E0100}-\u{E01EF}]/u;
const CONTROL_CHARS_MESSAGE = 'El texto no puede contener caracteres de control ni invisibles.';

class PartyError extends Error {}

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

function queryBoolean(errors: FieldErrors, params: URLSearchParams, key: string) {
  const value = params.get(key);
  if (value === null) return undefined;
  if (value === 'true') return true;
  if (value === 'false') return false;
  errors[key] = ['Usa true o false.'];
  return undefined;
}

function queryInteger(
  errors: FieldErrors,
  params: URLSearchParams,
  key: string,
  invalid: string,
  min: number,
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
  if (number < min) errors[key] = [drfMin(min)];
  else if (number > max) errors[key] = [drfMax(max)];
  return number;
}

function queryDate(errors: FieldErrors, params: URLSearchParams, key: string): string | null {
  const value = params.get(key);
  if (value === null) return null;
  const date = new Date(`${value}T00:00:00Z`);
  if (
    !/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(value) ||
    Number.isNaN(date.getTime()) ||
    date.toISOString().slice(0, 10) !== value
  ) {
    errors[key] = [DATE_INVALID];
    return null;
  }
  return value;
}

function partyLabel(raw: RawParty): string {
  return raw.code ? `${raw.code} ${raw.name}` : raw.name;
}

// ---------------------------------------------------------------- reglas (services)

function text(field: TextKey, label: string, value: unknown, required = false): string {
  if (typeof value !== 'string') throw new PartyError(`${label} debe ser un texto.`);
  const trimmed = value.trim();
  if (required && trimmed === '') throw new PartyError(`${label} es obligatorio.`);
  const max = MAX_LENGTHS[field];
  if (pyLen(trimmed) > max) {
    throw new PartyError(`${label} admite como máximo ${String(max)} caracteres.`);
  }
  return trimmed;
}

export function normalizeTaxId(value: string): string {
  const compact = value.replace(/\s+/gu, '');
  return ASCII.test(compact) ? compact.toUpperCase() : compact;
}

/** services._clean: mismo orden y mismos mensajes. */
function clean(data: Record<EditableKey, unknown>): Record<EditableKey, unknown> {
  const out = {} as Record<EditableKey, unknown>;
  // code
  if (typeof data.code !== 'string')
    throw new PartyError('El código del tercero debe ser un texto.');
  const code = data.code.trim();
  if (code !== '' && (!ASCII.test(code) || !CODE_REGEX.test(code.toUpperCase()))) {
    throw new PartyError(
      'El código del tercero tiene de 1 a 20 letras, dígitos o los signos . _ / -, y empieza por letra o dígito.',
    );
  }
  out.code = code.toUpperCase();
  out.name = text('name', 'La razón social o nombre', data.name, true);
  // tax_id
  if (typeof data.tax_id !== 'string') throw new PartyError('El NIF debe ser un texto.');
  const taxId = normalizeTaxId(data.tax_id);
  if (taxId !== '' && (!ASCII.test(taxId) || !PRINTABLE_ASCII.test(taxId))) {
    throw new PartyError(
      'El NIF solo puede contener letras sin acentos, dígitos y signos ASCII (los espacios se quitan).',
    );
  }
  if (pyLen(taxId) > MAX_LENGTHS.tax_id) {
    throw new PartyError('El NIF admite como máximo 50 caracteres.');
  }
  out.tax_id = taxId;
  // country
  if (typeof data.country !== 'string') {
    throw new PartyError('El país debe ser un código de 2 letras (ISO 3166-1).');
  }
  let country = data.country.trim();
  if (ASCII.test(country)) country = country.toUpperCase();
  if (!COUNTRY_CODES.includes(country)) {
    throw new PartyError('El país debe ser un código ISO 3166-1 de 2 letras (p. ej. GQ).');
  }
  out.country = country;
  // email
  const email = text('email', 'El email', data.email);
  if (email !== '' && !EMAIL.test(email)) throw new PartyError('El email no es válido.');
  out.email = email;
  // payment_term_days
  const term = data.payment_term_days;
  if (term !== null) {
    if (typeof term !== 'number' || !Number.isInteger(term)) {
      throw new PartyError('El plazo de pago debe ser un número entero de días.');
    }
    if (term < 0 || term > 999) {
      throw new PartyError('El plazo de pago debe estar entre 0 y 999 días.');
    }
  }
  out.payment_term_days = term;
  if (data.kind !== 'company' && data.kind !== 'individual') {
    throw new PartyError('El tipo de persona debe ser company (jurídica) o individual (física).');
  }
  out.kind = data.kind;
  for (const flag of ['is_customer', 'is_supplier'] as const) {
    if (typeof data[flag] !== 'boolean') {
      throw new PartyError(`El indicador ${flag} debe ser verdadero o falso.`);
    }
    out[flag] = data[flag];
  }
  for (const [field, label] of FREE_TEXT_LABELS) out[field] = text(field, label, data[field]);
  return out;
}

/** PartyWriteSerializer: forma de cada campo (antes que las reglas del servicio). */
function writeSerializer(body: Record<string, unknown>): FieldErrors {
  const errors: FieldErrors = {};
  for (const key of Object.keys(body)) {
    if (!(EDITABLE as readonly string[]).includes(key)) errors[key] = ['Campo no admitido.'];
  }
  if (Object.keys(errors).length > 0) return errors;
  for (const [key, value] of Object.entries(body)) {
    if (key === 'kind') {
      if (value !== 'company' && value !== 'individual') {
        errors[key] = ['Tipo no válido: usa company o individual.'];
      }
    } else if (key === 'is_customer' || key === 'is_supplier') {
      if (typeof value !== 'boolean') errors[key] = [DRF_BOOLEAN];
    } else if (key === 'payment_term_days') {
      if (value === null) continue;
      if (typeof value !== 'number' || !Number.isInteger(value)) {
        errors[key] = ['El plazo de pago debe ser un número entero de días.'];
      } else if (value < 0) errors[key] = [drfMin(0)];
      else if (value > 999) errors[key] = [drfMax(999)];
    } else {
      // _text: CharField sin recortar, tope del doble del modelo.
      if (value === null) errors[key] = ['Este campo no puede ser nulo.'];
      else if (typeof value !== 'string' && typeof value !== 'number') errors[key] = [DRF_STRING];
      else {
        const max = MAX_LENGTHS[key as TextKey] * 2;
        if (pyLen(String(value)) > max) errors[key] = [drfMaxLength(max)];
      }
    }
  }
  return errors;
}

/** CharField de DRF: un número llega al servicio como texto. */
function coerced(body: Record<string, unknown>): Partial<Record<EditableKey, unknown>> {
  return Object.fromEntries(
    Object.entries(body).map(([key, value]) => [
      key,
      key in MAX_LENGTHS && typeof value === 'number' ? String(value) : value,
    ]),
  );
}

const DEFAULTS: Record<EditableKey, unknown> = {
  code: '',
  name: '',
  trade_name: '',
  kind: '',
  is_customer: false,
  is_supplier: false,
  tax_id: '',
  country: 'GQ',
  legal_form: '',
  trade_register_number: '',
  anif_code: '',
  address: '',
  city: '',
  email: '',
  phone: '',
  notes: '',
  payment_term_days: null,
};

// ---------------------------------------------------------------------------- falso

export class FakeParties {
  readonly parties = new Map<string, RawParty[]>();
  readonly lines = new Map<string, RawPartyLine[]>();
  readonly roles = new Map<string, Role>();
  readonly currencies = new Map<string, string>();
  /** Respuestas guardadas por `Idempotency-Key` (empresa + clave). */
  readonly idempotency = new Map<string, { body: string; status: number; response: unknown }>();
  pageSize = 50;
  /** Foto fija de los informes: último número de contabilización (0021). */
  lastPostingNumber = 100;

  constructor(
    init: {
      parties?: Record<string, RawParty[]>;
      lines?: Record<string, RawPartyLine[]>;
      roles?: Record<string, Role>;
      currencies?: Record<string, string>;
    } = {},
  ) {
    for (const [company, list] of Object.entries(init.parties ?? {})) {
      this.parties.set(company, list);
    }
    for (const [company, list] of Object.entries(init.lines ?? {})) this.lines.set(company, list);
    for (const [company, role] of Object.entries(init.roles ?? {})) this.roles.set(company, role);
    for (const [company, code] of Object.entries(init.currencies ?? {})) {
      this.currencies.set(company, code);
    }
  }

  /** Empresa del Host de la petición (D-111); X-Company no cuenta. */
  private company(request: RecordedRequest): string {
    return companyIdForHost(request.host) ?? '';
  }

  private role(company: string): Role {
    return this.roles.get(company) ?? 'admin';
  }

  private currency(company: string): string {
    return this.currencies.get(company) ?? 'XAF';
  }

  private listOf(company: string): RawParty[] {
    let list = this.parties.get(company);
    if (!list) {
      list = [];
      this.parties.set(company, list);
    }
    return list;
  }

  /** party_serializer_class: el lector, sin contacto ni el email de quien lo creó. */
  serialize(raw: RawParty, role: Role): Partial<RawParty> {
    if (role !== 'viewer') return { ...raw };
    const hidden: readonly string[] = [...CONTACT_FIELDS, 'created_by_email'];
    return Object.fromEntries(Object.entries(raw).filter(([key]) => !hidden.includes(key)));
  }

  routes(): Record<string, Handler> {
    return hostScoped({
      '/parties/': (request) =>
        request.method === 'POST' ? this.create(request) : this.list(request),
      '/parties/*/': (request) => this.detail(request),
      '/parties/*/*/': (request) => this.action(request),
      '/accounting/reports/party-ledger/': (request) => this.ledger(request),
      '/accounting/reports/party-balance/': (request) => this.balance(request),
    });
  }

  private sorted(list: readonly RawParty[]): RawParty[] {
    return [...list].sort((a, b) => (a.name === b.name ? a.id - b.id : a.name < b.name ? -1 : 1));
  }

  private list(request: RecordedRequest) {
    const company = this.company(request);
    const params = strictParams(request.url, [
      'is_customer',
      'is_supplier',
      'is_active',
      'search',
      'page',
    ]);
    if (params instanceof Response) return params;
    const errors: FieldErrors = {};
    const filters = {
      is_customer: queryBoolean(errors, params, 'is_customer'),
      is_supplier: queryBoolean(errors, params, 'is_supplier'),
      is_active: queryBoolean(errors, params, 'is_active'),
    };
    // CharField: recorta espacios y después aplica max_length y no_control_chars.
    const search = (params.get('search') ?? '').trim();
    const searchErrors: string[] = [];
    if (pyLen(search) > 100) searchErrors.push(drfMaxLength(100));
    if (CONTROL_CHARS.test(search)) searchErrors.push(CONTROL_CHARS_MESSAGE);
    if (searchErrors.length > 0) errors['search'] = searchErrors;
    const page = queryInteger(errors, params, 'page', PAGE_INVALID, 1, Number.MAX_SAFE_INTEGER, 1);
    if (Object.keys(errors).length > 0) return json(errors, 400);
    let list = this.sorted(this.listOf(company));
    for (const [flag, value] of Object.entries(filters)) {
      if (value !== undefined)
        list = list.filter((raw) => raw[flag as keyof typeof filters] === value);
    }
    const term = search.trim();
    if (term !== '') {
      const lower = term.toLowerCase();
      const taxId = normalizeTaxId(term);
      list = list.filter(
        (raw) =>
          raw.name.toLowerCase().includes(lower) ||
          raw.trade_name.toLowerCase().includes(lower) ||
          raw.code.toLowerCase().includes(lower) ||
          (taxId !== '' && raw.tax_id.toLowerCase().includes(taxId.toLowerCase())),
      );
    }
    const pages = Math.max(1, Math.ceil(list.length / this.pageSize));
    if (page > pages) return json({ detail: 'Página inválida.' }, 404);
    const start = (page - 1) * this.pageSize;
    const role = this.role(company);
    const link = (target: number) => {
      const next = new URLSearchParams(params);
      next.set('page', String(target));
      return `http://test/api/parties/?${next.toString()}`;
    };
    return json({
      count: list.length,
      next: page < pages ? link(page + 1) : null,
      previous: page > 1 ? link(page - 1) : null,
      results: list.slice(start, start + this.pageSize).map((raw) => this.serialize(raw, role)),
    });
  }

  private find(company: string, idText: string | undefined): RawParty | undefined {
    return this.listOf(company).find((raw) => String(raw.id) === idText);
  }

  private pathParts(request: RecordedRequest): string[] {
    return (request.url.split('?')[0] ?? '').replace(/^\/api/, '').split('/');
  }

  private detail(request: RecordedRequest) {
    const company = this.company(request);
    if (request.method !== 'GET') return roleDenied();
    const params = strictParams(request.url, []);
    if (params instanceof Response) return params;
    const target = this.find(company, this.pathParts(request)[2]);
    if (!target) return notFound();
    return json(this.serialize(target, this.role(company)));
  }

  private create(request: RecordedRequest) {
    const company = this.company(request);
    const role = this.role(company);
    if (role === 'viewer') return roleDenied();
    const key = request.headers['idempotency-key'];
    if (key !== undefined && !/^[!-~]{1,255}$/.test(key)) {
      return json({ detail: IDEMPOTENCY_INVALID }, 400);
    }
    const body = bodyOf(request);
    const canonical = JSON.stringify(body, Object.keys(body).sort());
    if (key !== undefined) {
      const saved = this.idempotency.get(`${company}:${key}`);
      if (saved) {
        if (saved.body !== canonical) return json({ detail: IDEMPOTENCY_REUSED }, 422);
        return json(saved.response, saved.status, { 'Idempotent-Replayed': 'true' });
      }
    }
    const errors = writeSerializer(body);
    if (Object.keys(errors).length > 0) return json(errors, 400);
    const missing = (['name', 'kind'] as const).filter((field) => !(field in body));
    if (missing.length > 0) {
      return json(Object.fromEntries(missing.map((f) => [f, ['Este campo es obligatorio.']])), 400);
    }
    const list = this.listOf(company);
    let values: Record<EditableKey, unknown>;
    try {
      values = clean({ ...DEFAULTS, ...coerced(body) });
      this.checkUnique(list, values, null);
    } catch (error) {
      if (error instanceof PartyError) return json({ detail: error.message }, 400);
      throw error;
    }
    const created = party(newId(), values.name as string, {
      ...(values as Partial<RawParty>),
      created_at: '2026-12-09T10:00:00Z',
      created_by_email: 'ana@example.com',
    });
    list.push(created);
    const response = this.serialize(created, role);
    if (key !== undefined) {
      this.idempotency.set(`${company}:${key}`, { body: canonical, status: 201, response });
    }
    return json(response, 201);
  }

  private checkUnique(
    list: readonly RawParty[],
    values: Record<EditableKey, unknown>,
    exclude: number | null,
  ) {
    const others = list.filter((raw) => raw.id !== exclude);
    if (values.code !== '' && others.some((raw) => raw.code === values.code)) {
      throw new PartyError(`Ya existe un tercero con el código ${String(values.code)}.`);
    }
    if (values.tax_id !== '' && others.some((raw) => raw.tax_id === values.tax_id)) {
      throw new PartyError(`Ya existe un tercero con el NIF ${String(values.tax_id)}.`);
    }
  }

  private action(request: RecordedRequest) {
    const company = this.company(request);
    const [, , idText, action] = this.pathParts(request);
    if (request.method !== 'POST' || !['edit', 'activate', 'deactivate'].includes(action ?? '')) {
      return notFound();
    }
    // CompanyRolePermission deniega antes de buscar el tercero (403, no 404).
    const role = this.role(company);
    if (role === 'viewer') return roleDenied();
    const target = this.find(company, idText);
    if (!target) return notFound();
    const body = bodyOf(request);
    if (action === 'edit') {
      const errors = writeSerializer(body);
      if (Object.keys(errors).length > 0) return json(errors, 400);
      if (Object.keys(body).length === 0) {
        return json({ non_field_errors: ['Indica al menos un campo que cambiar.'] }, 400);
      }
      try {
        const before = Object.fromEntries(EDITABLE.map((f) => [f, target[f]])) as Record<
          EditableKey,
          unknown
        >;
        const values = clean({ ...before, ...coerced(body) });
        const changed = EDITABLE.filter((f) => before[f] !== values[f]);
        if (changed.length > 0) {
          this.checkUnique(this.listOf(company), values, target.id);
          Object.assign(target, Object.fromEntries(changed.map((f) => [f, values[f]])));
        }
      } catch (error) {
        if (error instanceof PartyError) return json({ detail: error.message }, 400);
        throw error;
      }
      return json(this.serialize(target, role));
    }
    // EmptyBodySerializer
    const extra = Object.keys(body).sort();
    if (extra.length > 0) {
      return json(Object.fromEntries(extra.map((key) => [key, ['Campo no admitido.']])), 400);
    }
    if (action === 'deactivate' && target.is_active) {
      const places = CURRENCY_DECIMALS[this.currency(company)] ?? 0;
      const byAccount = new Map<string, bigint>();
      for (const line of this.lines.get(company) ?? []) {
        if (line.party !== target.id) continue;
        const delta = toUnits(line.debit, places) - toUnits(line.credit, places);
        byAccount.set(line.account_code, (byAccount.get(line.account_code) ?? 0n) + delta);
      }
      const first = [...byAccount.entries()]
        .sort(([a], [b]) => (a < b ? -1 : 1))
        .find(([, balance]) => balance !== 0n);
      if (first) {
        return json(
          {
            detail: `El tercero ${partyLabel(target)} tiene saldo en la cuenta ${first[0]} (${fromUnits(first[1], places)}): no se puede desactivar hasta saldarlo.`,
          },
          400,
        );
      }
    }
    target.is_active = action === 'activate';
    return json(this.serialize(target, role));
  }

  // ------------------------------------------------------------------ informes

  private header(company: string, dateFrom: string, dateTo: string) {
    return {
      date_from: dateFrom,
      date_to: dateTo,
      currency: this.currency(company),
      last_posting_number: this.lastPostingNumber,
      last_registration_number: this.lastPostingNumber,
      generated_at: '2026-12-09T10:00:00+00:00',
    };
  }

  /** resolve_period: hasta hoy (Africa/Malabo) y desde el 1 de enero de ese año. */
  private period(errors: FieldErrors, params: URLSearchParams): [string, string] | Response {
    const from = queryDate(errors, params, 'date_from');
    const to = queryDate(errors, params, 'date_to');
    if (Object.keys(errors).length > 0) return json(errors, 400);
    const dateTo = to ?? todayIn(apiConfig.businessTimeZone);
    const dateFrom = from ?? `${dateTo.slice(0, 4)}-01-01`;
    if (dateFrom > dateTo) {
      return json(
        { detail: 'La fecha inicial (date_from) no puede ser posterior a la final (date_to).' },
        400,
      );
    }
    return [dateFrom, dateTo];
  }

  private reportParty(raw: RawParty) {
    return {
      id: raw.id,
      code: raw.code,
      name: raw.name,
      tax_id: raw.tax_id,
      is_customer: raw.is_customer,
      is_supplier: raw.is_supplier,
      is_active: raw.is_active,
    };
  }

  private paginate(count: number, page: number, pageSize: number) {
    const numPages = Math.max(1, Math.ceil(count / pageSize));
    if (page > numPages) {
      return json({ detail: `La página ${String(page)} no existe: hay ${String(numPages)}.` }, 404);
    }
    return { count, page, page_size: pageSize, num_pages: numPages };
  }

  private ledger(request: RecordedRequest) {
    const company = this.company(request);
    const params = strictParams(request.url, [
      'date_from',
      'date_to',
      'party',
      'account',
      'account_code',
      'page',
      'page_size',
    ]);
    if (params instanceof Response) return params;
    const errors: FieldErrors = {};
    if (params.get('party') === null) errors['party'] = [DRF_REQUIRED];
    const partyId = queryInteger(
      errors,
      params,
      'party',
      'El id del tercero debe ser un entero.',
      1,
      Number.MAX_SAFE_INTEGER,
      0,
    );
    const accountCode = params.get('account_code');
    if (accountCode !== null && !/^[0-9]+$/.test(accountCode)) {
      errors['account_code'] = ['El código de la cuenta solo puede contener dígitos.'];
    }
    const page = queryInteger(errors, params, 'page', PAGE_INVALID, 1, 10 ** 9, 1);
    const pageSize = queryInteger(errors, params, 'page_size', PAGE_SIZE_INVALID, 1, 500, 100);
    const period = this.period(errors, params);
    if (period instanceof Response) return period;
    const [dateFrom, dateTo] = period;
    const target = this.find(company, String(partyId));
    if (!target) return notFound();
    const places = CURRENCY_DECIMALS[this.currency(company)] ?? 0;
    const lines = (this.lines.get(company) ?? []).filter(
      (line) =>
        line.party === target.id &&
        line.date <= dateTo &&
        (accountCode === null || line.account_code.startsWith(accountCode)),
    );
    let opening = 0n;
    for (const line of lines) {
      if (line.date < dateFrom) {
        opening += toUnits(line.debit, places) - toUnits(line.credit, places);
      }
    }
    const inPeriod = lines
      .filter((line) => line.date >= dateFrom)
      .sort(
        (a, b) =>
          (a.date < b.date ? -1 : a.date > b.date ? 1 : 0) ||
          a.registration_number - b.registration_number ||
          a.line_no - b.line_no,
      );
    const info = this.paginate(inPeriod.length, page, pageSize);
    if (info instanceof Response) return info;
    let running = opening;
    let debit = 0n;
    let credit = 0n;
    const results = inPeriod.map((line) => {
      const d = toUnits(line.debit, places);
      const c = toUnits(line.credit, places);
      running += d - c;
      debit += d;
      credit += c;
      return {
        entry: line.entry,
        entry_number: line.entry_number,
        registration_number: line.registration_number,
        fiscal_year: line.fiscal_year,
        journal_code: line.journal_code,
        date: line.date,
        document_reference: line.document_reference,
        entry_description: line.entry_description,
        reversal_of_number: line.reversal_of_number,
        line_no: line.line_no,
        account: line.account,
        account_code: line.account_code,
        account_name: line.account_name,
        description: line.description,
        debit: fromUnits(d, places),
        credit: fromUnits(c, places),
        balance: fromUnits(running, places),
      };
    });
    const start = (page - 1) * pageSize;
    return json({
      ...this.header(company, dateFrom, dateTo),
      party: this.reportParty(target),
      account: null,
      opening_balance: fromUnits(opening, places),
      totals: { debit: fromUnits(debit, places), credit: fromUnits(credit, places) },
      closing_balance: fromUnits(opening + debit - credit, places),
      ...info,
      results: results.slice(start, start + pageSize),
    });
  }

  private balance(request: RecordedRequest) {
    const company = this.company(request);
    const params = strictParams(request.url, [
      'date_from',
      'date_to',
      'account_code',
      'is_customer',
      'is_supplier',
      'include_zero',
      'page',
      'page_size',
    ]);
    if (params instanceof Response) return params;
    const errors: FieldErrors = {};
    const accountCode = params.get('account_code');
    if (accountCode !== null && !/^[0-9]+$/.test(accountCode)) {
      errors['account_code'] = ['El prefijo de cuenta solo puede contener dígitos.'];
    }
    const isCustomer = queryBoolean(errors, params, 'is_customer');
    const isSupplier = queryBoolean(errors, params, 'is_supplier');
    const includeZero = queryBoolean(errors, params, 'include_zero') ?? false;
    const page = queryInteger(errors, params, 'page', PAGE_INVALID, 1, 10 ** 9, 1);
    const pageSize = queryInteger(errors, params, 'page_size', PAGE_SIZE_INVALID, 1, 500, 100);
    const period = this.period(errors, params);
    if (period instanceof Response) return period;
    const [dateFrom, dateTo] = period;
    const places = CURRENCY_DECIMALS[this.currency(company)] ?? 0;
    const matches = (raw: RawParty) =>
      (isCustomer === undefined || raw.is_customer === isCustomer) &&
      (isSupplier === undefined || raw.is_supplier === isSupplier);
    const partiesById = new Map(this.listOf(company).map((raw) => [raw.id, raw]));
    type Sums = { opening: bigint; debit: bigint; credit: bigint; code: string; name: string };
    const sums = new Map<number, Map<number, Sums>>();
    for (const line of this.lines.get(company) ?? []) {
      const owner = partiesById.get(line.party);
      if (!owner || !matches(owner) || line.date > dateTo) continue;
      if (accountCode !== null && !line.account_code.startsWith(accountCode)) continue;
      const byAccount = sums.get(line.party) ?? new Map<number, Sums>();
      sums.set(line.party, byAccount);
      const item = byAccount.get(line.account) ?? {
        opening: 0n,
        debit: 0n,
        credit: 0n,
        code: line.account_code,
        name: line.account_name,
      };
      byAccount.set(line.account, item);
      const d = toUnits(line.debit, places);
      const c = toUnits(line.credit, places);
      if (line.date < dateFrom) item.opening += d - c;
      else {
        item.debit += d;
        item.credit += c;
      }
    }
    const zero = { od: 0n, oc: 0n, pd: 0n, pc: 0n, cd: 0n, cc: 0n };
    const columns = (s: Sums) => {
      const closing = s.opening + s.debit - s.credit;
      return {
        od: s.opening > 0n ? s.opening : 0n,
        oc: s.opening < 0n ? -s.opening : 0n,
        pd: s.debit,
        pc: s.credit,
        cd: closing > 0n ? closing : 0n,
        cc: closing < 0n ? -closing : 0n,
      };
    };
    const add = (a: typeof zero, b: typeof zero) => ({
      od: a.od + b.od,
      oc: a.oc + b.oc,
      pd: a.pd + b.pd,
      pc: a.pc + b.pc,
      cd: a.cd + b.cd,
      cc: a.cc + b.cc,
    });
    const amounts = (a: typeof zero) => ({
      opening_debit: fromUnits(a.od, places),
      opening_credit: fromUnits(a.oc, places),
      period_debit: fromUnits(a.pd, places),
      period_credit: fromUnits(a.pc, places),
      closing_debit: fromUnits(a.cd, places),
      closing_credit: fromUnits(a.cc, places),
    });
    let totals = zero;
    const visible = new Map<number, [number, Sums][]>();
    for (const [partyId, byAccount] of sums) {
      for (const [accountId, item] of byAccount) {
        totals = add(totals, columns(item));
        const isZero = item.opening === 0n && item.debit === 0n && item.credit === 0n;
        if (includeZero || !isZero) {
          const list = visible.get(partyId) ?? [];
          list.push([accountId, item]);
          visible.set(partyId, list);
        }
      }
    }
    let partyRows = this.sorted(this.listOf(company).filter(matches));
    if (!includeZero) partyRows = partyRows.filter((raw) => visible.has(raw.id));
    const info = this.paginate(partyRows.length, page, pageSize);
    if (info instanceof Response) return info;
    const start = (page - 1) * pageSize;
    const results = partyRows.slice(start, start + pageSize).map((raw) => {
      const items = [...(visible.get(raw.id) ?? [])].sort(([, a], [, b]) =>
        a.code < b.code ? -1 : 1,
      );
      let subtotal = zero;
      for (const [, item] of items) subtotal = add(subtotal, columns(item));
      return {
        party: this.reportParty(raw),
        accounts: items.map(([accountId, item]) => ({
          account: accountId,
          code: item.code,
          name: item.name,
          ...amounts(columns(item)),
        })),
        totals: amounts(subtotal),
      };
    });
    return json({
      ...this.header(company, dateFrom, dateTo),
      account_code: accountCode,
      is_customer: isCustomer ?? null,
      is_supplier: isSupplier ?? null,
      include_zero: includeZero,
      ...info,
      results,
      totals: amounts(totals),
      without_party: accountCode === null ? null : amounts(zero),
    });
  }
}
