/**
 * Backend contable falso para las pruebas: plan de cuentas y ejercicios por empresa
 * (según el Host), con la forma de los serializers del backend
 * (backend/apps/accounting/serializers.py), paginación de DRF y las reglas y mensajes
 * reales de `serializers.py`, `services.py` y `views.py` que usan las pantallas: campos
 * estrictos, longitudes, roles (comprobados antes de buscar el objeto), cuenta repetida,
 * adopción de subcuentas, jerarquía al desactivar y reactivar, plantilla solo en plan
 * vacío y en sus idiomas, reglas de fechas de los ejercicios y plazo de cierre.
 * `fakeAccountingFidelity.test.ts` comprueba cada regla.
 *
 * No reproduce lo que depende de asientos (cuentas con movimientos, primer ejercicio
 * limitado por el asiento más antiguo) ni la validación de caracteres de control.
 */
import { apiConfig } from '../api/config';
import { nextDay, todayIn } from '../format/today';
import { companyIdForHost, hostScoped, json, type RecordedRequest } from './fakeApi';

export interface RawAccount {
  id: number;
  code: string;
  name: string;
  parent: number | null;
  is_active: boolean;
  allows_posting: boolean;
  requires_party: boolean;
  /** Solo lo usa `completeTemplate`: la cuenta ya tiene movimientos. */
  has_entries?: boolean;
  /** Saldo distinto de cero: no se puede desactivar. Solo del falso. */
  has_balance?: boolean;
}

export interface RawPeriod {
  id: number;
  fiscal_year: number;
  label: string;
  start_date: string;
  end_date: string;
  status: 'open' | 'locked' | 'closed';
  status_changed_at: string | null;
  close_deadline: string;
  close_overdue: boolean;
}

export interface RawFiscalYear {
  id: number;
  start_date: string;
  end_date: string;
  created_at: string;
  periods: RawPeriod[];
}

type Handler = (request: RecordedRequest) => Response;

let nextId = 1000;
const newId = () => (nextId += 1);

export function account(
  id: number,
  code: string,
  name: string,
  options: Partial<Omit<RawAccount, 'id' | 'code' | 'name'>> = {},
): RawAccount {
  return {
    id,
    code,
    name,
    parent: null,
    is_active: true,
    allows_posting: false,
    requires_party: false,
    ...options,
  };
}

/** Plan pequeño: clase 4 > 41 > 411 (movimiento), clase 5 > 52 (desactivada) y 57. */
export function sampleChart(): RawAccount[] {
  return [
    account(1, '4', 'Cuentas de terceros'),
    account(2, '41', 'Clientes y cuentas asociadas', { parent: 1 }),
    account(3, '411', 'Clientes', { parent: 2, allows_posting: true, requires_party: true }),
    account(4, '5', 'Cuentas de tesorería'),
    account(5, '52', 'Bancos', { parent: 4, is_active: false }),
    account(6, '57', 'Caja', { parent: 4, allows_posting: true, has_balance: true }),
  ];
}

function lastDayOfMonth(year: number, month: number): string {
  const date = new Date(Date.UTC(year, month, 0));
  return date.toISOString().slice(0, 10);
}

/**
 * Como `models.close_deadline`: último día del trimestre siguiente al de `endDate`
 * (POR VERIFICAR en el backend, AUDCIF art. 22).
 */
export function closeDeadline(endDate: string): string {
  const year = Number(endDate.slice(0, 4));
  const month = Number(endDate.slice(5, 7));
  const quarterEndMonth = (Math.floor((month - 1) / 3) + 2) * 3; // 6, 9, 12 o 15
  return quarterEndMonth > 12
    ? lastDayOfMonth(year + 1, quarterEndMonth - 12)
    : lastDayOfMonth(year, quarterEndMonth);
}

/** «Hoy» del servidor (Africa/Malabo), con el reloj (falso o no) de la prueba. */
function serverToday(): string {
  return todayIn(apiConfig.businessTimeZone);
}

/** Ejercicio con periodos mensuales; `statuses` por orden de periodo (por defecto abiertos). */
export function fiscalYear(
  id: number,
  startDate: string,
  endDate: string,
  statuses: RawPeriod['status'][] = [],
): RawFiscalYear {
  const periods: RawPeriod[] = [];
  let year = Number(startDate.slice(0, 4));
  let month = Number(startDate.slice(5, 7));
  let start = startDate;
  while (start <= endDate) {
    const monthEnd = lastDayOfMonth(year, month);
    const end = monthEnd < endDate ? monthEnd : endDate;
    periods.push({
      id: id * 100 + periods.length + 1,
      fiscal_year: id,
      label: `${String(year)}-${String(month).padStart(2, '0')}`,
      start_date: start,
      end_date: end,
      status: statuses[periods.length] ?? 'open',
      status_changed_at: null,
      close_deadline: closeDeadline(end),
      close_overdue: false,
    });
    month += 1;
    if (month === 13) {
      month = 1;
      year += 1;
    }
    start = `${String(year)}-${String(month).padStart(2, '0')}-01`;
  }
  return {
    id,
    start_date: startDate,
    end_date: endDate,
    created_at: `${startDate}T00:00:00Z`,
    periods,
  };
}

function pageOf<T>(items: readonly T[], url: string, pageSize: number) {
  const page = Number(new URL(url, 'http://test').searchParams.get('page') ?? '1');
  const start = (page - 1) * pageSize;
  const hasNext = start + pageSize < items.length;
  return {
    count: items.length,
    next: hasNext ? `http://test${url.split('?')[0] ?? ''}?page=${String(page + 1)}` : null,
    previous: page > 1 ? 'prev' : null,
    results: items.slice(start, start + pageSize),
  };
}

function bodyOf(request: RecordedRequest): Record<string, unknown> {
  return request.body ? (JSON.parse(request.body) as Record<string, unknown>) : {};
}

const roleDenied = () => json({ detail: 'Tu rol no permite esta acción.' }, 403);
const DRF_REQUIRED = 'Este campo es requerido.';
const DRF_BLANK = 'Este campo no puede estar en blanco.';
const drfMaxLength = (max: number) =>
  `Asegúrese de que este campo no tenga más de ${String(max)} caracteres.`;
const DATE_INVALID = 'Fecha no válida: usa el formato AAAA-MM-DD (p. ej. 2026-03-31).';
const DATE_RE = /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/;

type Role = 'admin' | 'accountant' | 'viewer';
type FieldErrors = Record<string, string[]>;

/** StrictFieldsMixin: toda clave desconocida -> «Campo no admitido.» (antes que nada). */
function unknownFields(body: Record<string, unknown>, known: readonly string[]): Response | null {
  const unknown = Object.keys(body)
    .filter((key) => !known.includes(key))
    .sort();
  if (unknown.length === 0) return null;
  return json(Object.fromEntries(unknown.map((key) => [key, ['Campo no admitido.']])), 400);
}

/** CharField de DRF (recorta espacios): obligatorio, no en blanco y con longitud máxima. */
function charField(errors: FieldErrors, body: Record<string, unknown>, key: string, max: number) {
  const value = body[key];
  if (value === undefined || value === null) {
    errors[key] = [DRF_REQUIRED];
    return '';
  }
  // DRF convierte a texto números y booleanos; un objeto o lista no es válido.
  if (typeof value !== 'string' && typeof value !== 'number' && typeof value !== 'boolean') {
    errors[key] = ['No es una cadena válida.'];
    return '';
  }
  const text = String(value).trim();
  if (text === '') {
    errors[key] = [DRF_BLANK];
    return '';
  }
  if (text.length > max) errors[key] = [drfMaxLength(max)];
  return text;
}

/** StrictDateField: AAAA-MM-DD de un día real. */
function dateField(
  errors: FieldErrors,
  body: Record<string, unknown>,
  key: string,
  required: boolean,
): string | null {
  const value = body[key];
  if (value === undefined) {
    if (required) errors[key] = [DRF_REQUIRED];
    return null;
  }
  if (typeof value !== 'string' || !DATE_RE.test(value) || !isRealDate(value)) {
    errors[key] = [DATE_INVALID];
    return null;
  }
  return value;
}

function isRealDate(iso: string): boolean {
  const date = new Date(`${iso}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === iso;
}

/** Roles por acción de `AccountViewSet.action_roles` (accounting/permissions.py). */
const ACCOUNT_ACTION_ROLES: Record<string, readonly Role[]> = {
  rename: ['admin', 'accountant'],
  deactivate: ['admin'],
  activate: ['admin'],
  'allow-posting': ['admin'],
  'disallow-posting': ['admin'],
  'require-party': ['admin'],
  'unrequire-party': ['admin'],
};

/** Idiomas de la plantilla (chart_templates/syscohada_2017.json). */
const TEMPLATE_LANGUAGES = ['es', 'fr', 'en'] as const;
/** services.MAX_YEARS_AHEAD */
const MAX_YEARS_AHEAD = 1;

export class FakeAccounting {
  readonly accounts = new Map<string, RawAccount[]>();
  readonly fiscalYears = new Map<string, RawFiscalYear[]>();
  pageSize = 50;
  /** ACCOUNT_MAX_PAGE_SIZE: tope de `page_size` en la lista de cuentas. */
  maxPageSize = 500;
  /** Roles por empresa, para responder 403 a las escrituras como el backend. */
  readonly roles = new Map<string, Role>();

  constructor(
    init: {
      accounts?: Record<string, RawAccount[]>;
      fiscalYears?: Record<string, RawFiscalYear[]>;
      roles?: Record<string, Role>;
    } = {},
  ) {
    for (const [company, list] of Object.entries(init.accounts ?? {}))
      this.accounts.set(company, list);
    for (const [company, list] of Object.entries(init.fiscalYears ?? {})) {
      this.fiscalYears.set(company, list);
    }
    for (const [company, role] of Object.entries(init.roles ?? {})) this.roles.set(company, role);
  }

  /** Empresa del Host de la petición (D-111); X-Company no cuenta. */
  private company(request: RecordedRequest): string {
    return companyIdForHost(request.host) ?? '';
  }

  private accountsOf(company: string): RawAccount[] {
    let list = this.accounts.get(company);
    if (!list) {
      list = [];
      this.accounts.set(company, list);
    }
    return list;
  }

  private role(company: string): Role {
    return this.roles.get(company) ?? 'admin';
  }

  /** Forma de AccountSerializer (con parent_code y accepts_entries calculados). */
  serialize(list: readonly RawAccount[], raw: RawAccount) {
    const parent = list.find((item) => item.id === raw.parent);
    const hasChildren = list.some((item) => item.parent === raw.id);
    return {
      id: raw.id,
      code: raw.code,
      name: raw.name,
      parent: raw.parent,
      parent_code: parent?.code ?? null,
      is_active: raw.is_active,
      allows_posting: raw.allows_posting,
      requires_party: raw.requires_party,
      accepts_entries: raw.is_active && raw.allows_posting && !hasChildren,
      created_at: '2026-12-01T10:00:00Z',
    };
  }

  routes(): Record<string, Handler> {
    return hostScoped({
      '/accounting/accounts/load-template/': (request) => this.loadTemplate(request),
      '/accounting/accounts/complete-template/': (request) => this.completeTemplate(request),
      '/accounting/accounts/*/*/': (request) => this.accountAction(request),
      '/accounting/accounts/': (request) =>
        request.method === 'POST' ? this.createAccount(request) : this.listAccounts(request),
      '/accounting/fiscal-years/*/close-status/': (request) => this.closeStatus(request),
      '/accounting/fiscal-years/': (request) =>
        request.method === 'POST' ? this.createFiscalYear(request) : this.listFiscalYears(request),
    });
  }

  private listAccounts(request: RecordedRequest) {
    const list = this.accountsOf(this.company(request));
    const sorted = [...list].sort((a, b) => (a.code < b.code ? -1 : 1));
    const asked = new URL(request.url, 'http://test').searchParams.get('page_size');
    const size = Math.min(asked === null ? this.pageSize : Number(asked), this.maxPageSize);
    const page = pageOf(sorted, request.url, size);
    return json({ ...page, results: page.results.map((raw) => this.serialize(list, raw)) });
  }

  private createAccount(request: RecordedRequest) {
    const company = this.company(request);
    const role = this.role(company);
    if (role === 'viewer') return roleDenied();
    const list = this.accountsOf(company);
    const body = bodyOf(request);
    // AccountCreateSerializer
    const strict = unknownFields(body, ['code', 'name', 'allows_posting', 'requires_party']);
    if (strict) return strict;
    const errors: FieldErrors = {};
    const code = charField(errors, body, 'code', 20);
    if (code !== '' && !/^[0-9]+$/.test(code)) {
      errors['code'] = [...(errors['code'] ?? []), 'El código solo puede contener dígitos.'];
    }
    const name = charField(errors, body, 'name', 200);
    if (Object.keys(errors).length > 0) return json(errors, 400);
    const allowsPosting = body['allows_posting'] !== false;
    const requiresParty = body['requires_party'] === true;
    // services.create_account: indicadores reservados al administrador.
    if (!allowsPosting && role !== 'admin') {
      return json(
        { detail: 'Solo un administrador puede crear una cuenta solo de agrupación.' },
        403,
      );
    }
    if (requiresParty && role !== 'admin') {
      return json(
        { detail: 'Solo un administrador puede crear una cuenta que exige tercero.' },
        403,
      );
    }
    if (list.some((item) => item.code === code)) {
      return json({ detail: `Ya existe la cuenta ${code}.` }, 400);
    }
    let parent: RawAccount | undefined;
    for (let length = code.length - 1; length > 0 && !parent; length -= 1) {
      parent = list.find((item) => item.code === code.slice(0, length));
    }
    if (parent && !parent.is_active) {
      return json(
        {
          detail: `La cuenta ${parent.code} está desactivada: no admite subcuentas; reactívala antes.`,
        },
        400,
      );
    }
    const created = account(newId(), code, name, {
      parent: parent?.id ?? null,
      allows_posting: allowsPosting,
      requires_party: requiresParty,
    });
    // Adopción: las que colgaban del mismo padre y empiezan por el código nuevo pasan a
    // colgar de la nueva (se crea 601 cuando ya existían 6011 y 6012).
    const parentId = parent?.id ?? null;
    for (const item of list) {
      if (item.parent === parentId && item.code.startsWith(code)) item.parent = created.id;
    }
    list.push(created);
    return json(this.serialize(list, created), 201);
  }

  private accountAction(request: RecordedRequest) {
    const company = this.company(request);
    const list = this.accountsOf(company);
    const [, , , idText, action] = (request.url.split('?')[0] ?? '')
      .replace(/^\/api/, '')
      .split('/');
    // CompanyRolePermission deniega antes de buscar la cuenta (403, no 404).
    const allowed = ACCOUNT_ACTION_ROLES[action ?? ''];
    if (!allowed) return json({ detail: 'No encontrado.' }, 404);
    if (!allowed.includes(this.role(company))) return roleDenied();
    const target = list.find((item) => String(item.id) === idText);
    if (!target) return json({ detail: 'No encontrado.' }, 404);
    switch (action) {
      case 'rename': {
        const body = bodyOf(request);
        const strict = unknownFields(body, ['name']);
        if (strict) return strict;
        const errors: FieldErrors = {};
        const name = charField(errors, body, 'name', 200);
        if (Object.keys(errors).length > 0) return json(errors, 400);
        target.name = name;
        break;
      }
      case 'deactivate': {
        const active = list
          .filter((item) => item.parent === target.id && item.is_active)
          .map((item) => item.code);
        if (active.length > 0) {
          return json(
            {
              detail: `La cuenta ${target.code} tiene subcuentas activas (${active.join(', ')}): desactívalas antes.`,
            },
            400,
          );
        }
        if (target.has_balance) {
          return json(
            {
              detail: `La cuenta ${target.code} tiene saldo (5.000 XAF): no se puede desactivar hasta saldarla.`,
            },
            400,
          );
        }
        target.is_active = false;
        break;
      }
      case 'activate': {
        const parent = list.find((item) => item.id === target.parent);
        if (parent && !parent.is_active) {
          return json(
            {
              detail: `La cuenta ${parent.code} está desactivada: reactívala antes que su subcuenta ${target.code}.`,
            },
            400,
          );
        }
        target.is_active = true;
        break;
      }
      case 'allow-posting':
        if (!target.allows_posting && list.some((item) => item.parent === target.id)) {
          return json(
            {
              detail: `La cuenta ${target.code} tiene subcuentas: debe seguir siendo solo de agrupación.`,
            },
            400,
          );
        }
        target.allows_posting = true;
        break;
      case 'disallow-posting':
        target.allows_posting = false;
        break;
      case 'require-party':
        target.requires_party = true;
        break;
      case 'unrequire-party':
        target.requires_party = false;
        break;
      default:
        return json({ detail: 'No encontrado.' }, 404);
    }
    return json(this.serialize(list, target));
  }

  private loadTemplate(request: RecordedRequest) {
    const company = this.company(request);
    if (this.role(company) !== 'admin') return roleDenied();
    const list = this.accountsOf(company);
    const body = bodyOf(request);
    // ChartTemplateLoadSerializer
    const strict = unknownFields(body, ['language']);
    if (strict) return strict;
    const language = body['language'] === undefined ? 'es' : body['language'];
    if (typeof language !== 'string' || !/^[a-z]{2}$/.test(language)) {
      return json(
        { language: ['El idioma es un código de 2 letras minúsculas (p. ej. es).'] },
        400,
      );
    }
    // services.load_chart_template: primero el idioma, después el plan vacío.
    if (!(TEMPLATE_LANGUAGES as readonly string[]).includes(language)) {
      return json(
        {
          detail: `La plantilla syscohada_2017 no está disponible en el idioma '${language}'. Idiomas disponibles: ${TEMPLATE_LANGUAGES.join(', ')}.`,
        },
        400,
      );
    }
    if (list.length > 0) {
      return json(
        {
          detail:
            'La empresa ya tiene cuentas: la plantilla solo se carga en un plan de cuentas vacío.',
        },
        400,
      );
    }
    const names =
      language === 'en'
        ? ['Long-term financing accounts', 'Capital']
        : language === 'fr'
          ? ['Comptes de ressources durables', 'Capital']
          : ['Cuentas de recursos duraderos', 'Capital'];
    const classId = newId();
    list.push(account(classId, '1', names[0] ?? ''));
    list.push(account(newId(), '10', names[1] ?? '', { parent: classId }));
    return json(
      {
        template: 'syscohada_2017',
        version: '1',
        status: 'POR VERIFICAR',
        language,
        accounts_created: 2,
      },
      201,
    );
  }

  /**
   * complete-template: GET dice qué falta y POST lo añade. La plantilla del falso son
   * `officialAccounts`; las reglas, las de `_chart_plan` y `_add_template_accounts`.
   */
  officialAccounts: { code: string; name: string }[] = [];

  private completion(list: RawAccount[]) {
    const known = new Set(list.map((raw) => raw.code));
    const missing: { code: string; name: string }[] = [];
    const skipped = new Map<string, { raw: RawAccount; reason: string; omitted: string[] }>();
    for (const item of this.officialAccounts) {
      if (list.some((raw) => raw.code === item.code)) continue;
      let parentCode = item.code.slice(0, -1);
      while (parentCode !== '' && !known.has(parentCode)) parentCode = parentCode.slice(0, -1);
      const parent = list.find((raw) => raw.code === parentCode);
      const hasChildren = list.some((raw) => raw.parent === parent?.id);
      const reason = !parent
        ? null
        : parent.has_entries
          ? 'entries'
          : !parent.is_active
            ? 'inactive'
            : parent.allows_posting && !hasChildren
              ? 'posting'
              : null;
      if (parent && reason) {
        const branch = skipped.get(parent.code) ?? { raw: parent, reason, omitted: [] };
        branch.omitted.push(item.code);
        skipped.set(parent.code, branch);
        continue;
      }
      known.add(item.code);
      missing.push(item);
    }
    const branches = [...skipped.values()].map(({ raw, reason, omitted }) => ({
      code: raw.code,
      name: raw.name,
      reason,
      omitted,
    }));
    return { missing, branches, omitted: branches.flatMap((branch) => branch.omitted).length };
  }

  private completeTemplate(request: RecordedRequest) {
    const company = this.company(request);
    if (this.role(company) !== 'admin') return roleDenied();
    const list = this.accountsOf(company);
    const { missing, branches, omitted } = this.completion(list);
    const rest = { accounts_omitted: omitted, skipped: branches };
    if (request.method === 'GET') {
      const moved = list.flatMap((raw) => {
        const parent = missing
          .filter((item) => raw.code !== item.code && raw.code.startsWith(item.code))
          .sort((a, b) => b.code.length - a.code.length)[0];
        const current = list.find((other) => other.id === raw.parent);
        return parent && parent.code.length > (current?.code.length ?? 0)
          ? [{ code: raw.code, name: raw.name, parent_code: parent.code, parent_name: parent.name }]
          : [];
      });
      return json({ accounts_missing: missing.length, ...rest, moved });
    }
    const body = bodyOf(request);
    const strict = unknownFields(body, ['language']);
    if (strict) return strict;
    if (missing.length === 0) {
      return json(
        {
          code: 'chart_complete',
          detail: 'No hay cuentas oficiales que añadir: el plan de la empresa ya está completo.',
        },
        400,
      );
    }
    for (const item of missing) {
      const parent = list
        .filter((raw) => item.code.startsWith(raw.code))
        .sort((a, b) => b.code.length - a.code.length)[0];
      const group = this.officialAccounts.some(
        (other) => other.code !== item.code && other.code.startsWith(item.code),
      );
      list.push(
        account(newId(), item.code, item.name, {
          parent: parent?.id ?? null,
          allows_posting: !group,
        }),
      );
    }
    return json(
      { language: body['language'] ?? 'es', accounts_created: missing.length, ...rest },
      201,
    );
  }

  private closeStatus(request: RecordedRequest) {
    const id = Number(request.url.split('/fiscal-years/')[1]?.split('/')[0]);
    const year = this.fiscalYears.get(this.company(request))?.find((item) => item.id === id);
    if (!year) return json({ detail: 'No encontrado.' }, 404);
    const open = year.periods.filter((period) => period.status !== 'closed');
    return json({
      fiscal_year: id,
      tasks: [
        ...['sales', 'purchases', 'parties', 'chronology'].map((key) => ({
          key,
          count: 0,
          status: 'done',
          items: [],
          page: 1,
          pages: 1,
        })),
        ...['issued', 'received'].map((key) => ({
          key,
          count: 0,
          status: 'done',
          difference: '0',
        })),
        {
          key: 'periods',
          count: open.length,
          status: open.length ? 'pending' : 'done',
          available: open.filter((p) => p.end_date < serverToday()).length,
        },
        ...['depreciation', 'accruals', 'closingEntries', 'statements'].map((key) => ({
          key,
          status: 'manual',
        })),
      ],
    });
  }

  private listFiscalYears(request: RecordedRequest) {
    const list = this.fiscalYears.get(this.company(request)) ?? [];
    // PeriodSerializer.close_overdue: sin cerrar y con el plazo ya pasado (hoy del servidor).
    const today = serverToday();
    const withOverdue = list.map((year) => ({
      ...year,
      periods: year.periods.map((period) => ({
        ...period,
        close_overdue: period.status !== 'closed' && period.close_deadline < today,
      })),
    }));
    return json(pageOf(withOverdue, request.url, this.pageSize));
  }

  /** services.create_fiscal_year (y FiscalYearCreateSerializer), mismos mensajes. */
  private createFiscalYear(request: RecordedRequest) {
    const company = this.company(request);
    if (this.role(company) !== 'admin') return roleDenied();
    const list = this.fiscalYears.get(company) ?? [];
    const body = bodyOf(request);
    const strict = unknownFields(body, ['start_date', 'end_date']);
    if (strict) return strict;
    const errors: FieldErrors = {};
    const start = dateField(errors, body, 'start_date', true);
    const requestedEnd = dateField(errors, body, 'end_date', false);
    if (start === null || Object.keys(errors).length > 0) return json(errors, 400);
    const startYear = Number(start.slice(0, 4));
    const currentYear = Number(serverToday().slice(0, 4));
    if (startYear > currentYear + MAX_YEARS_AHEAD) {
      return json(
        {
          detail: `No se puede crear un ejercicio que empiece después del ${String(currentYear + MAX_YEARS_AHEAD)}-12-31 (como mucho, el del año siguiente al actual).`,
        },
        400,
      );
    }
    const yearEnd = `${String(startYear)}-12-31`;
    const sorted = [...list].sort((a, b) => (a.end_date < b.end_date ? -1 : 1));
    const last = sorted.at(-1);
    let end = requestedEnd ?? yearEnd;
    if (!last) {
      const secondHalf = Number(start.slice(5, 7)) >= 7;
      const allowed = secondHalf ? [yearEnd, `${String(startYear + 1)}-12-31`] : [yearEnd];
      if (requestedEnd !== null && !allowed.includes(requestedEnd)) {
        return json(
          {
            detail: secondHalf
              ? `El primer ejercicio empieza el ${start} (segundo semestre): debe terminar el ${allowed[0] ?? ''} o el ${allowed[1] ?? ''}.`
              : `El primer ejercicio empieza el ${start} (primer semestre): debe terminar el ${yearEnd}.`,
          },
          400,
        );
      }
    } else {
      const expected = nextDay(last.end_date);
      const first = [...list].sort((a, b) => (a.start_date < b.start_date ? -1 : 1))[0];
      if (first && start < first.start_date) {
        return json(
          {
            detail: `No se puede crear un ejercicio anterior al primero de la empresa, que empieza el ${first.start_date}.`,
          },
          400,
        );
      }
      if (start !== expected) {
        return json(
          {
            detail: `El siguiente ejercicio debe empezar el ${expected}, día siguiente al fin del último (${last.end_date}): sin huecos ni solapes.`,
          },
          400,
        );
      }
      if (requestedEnd !== null && requestedEnd !== yearEnd) {
        return json(
          {
            detail: `Solo el primer ejercicio puede durar más de un año: este debe terminar el ${yearEnd}.`,
          },
          400,
        );
      }
      end = yearEnd;
    }
    const created = fiscalYear(newId(), start, end);
    list.push(created);
    this.fiscalYears.set(company, list);
    return json(created, 201);
  }
}
