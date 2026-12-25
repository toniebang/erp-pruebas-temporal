import { vi } from 'vitest';
import { tenantFromHostname } from '../tenant/subdomain';

export interface RecordedRequest {
  url: string;
  method: string;
  headers: Record<string, string>;
  body: string | null;
  /**
   * Host de la petición (el de la página: el navegador lo pone en la cabecera Host). De
   * él saca la empresa el backend (D-111).
   */
  host: string;
}

/** Dominio base de las pruebas (el valor por defecto de la aplicación). */
export const TEST_BASE_DOMAIN = 'localhost';

/** Empresas de las pruebas: id → subdominio, nombre y moneda base. */
export const TEST_COMPANIES = {
  '1': { subdomain: 'alfa', name: 'Alfa SA', base_currency: 'XAF' },
  '2': { subdomain: 'beta-sarl', name: 'Beta SARL', base_currency: 'EUR' },
  '3': { subdomain: 'gamma', name: 'Gamma SL', base_currency: 'XAF' },
  '5': { subdomain: 'delta', name: 'Delta SA', base_currency: 'XAF' },
} as const;
export type TestCompanyId = keyof typeof TEST_COMPANIES;
type TestRole = 'admin' | 'accountant' | 'viewer';

/** Rol de Ana en cada empresa de las pruebas: Alfa admin, Beta lectora, Gamma contadora. */
export const TEST_ROLES: Record<TestCompanyId, TestRole> = {
  '1': 'admin',
  '2': 'viewer',
  '3': 'accountant',
  '5': 'viewer',
};

/** Host de la página de una empresa de las pruebas (con el puerto de Vite). */
export function hostFor(companyId: TestCompanyId): string {
  return `${TEST_COMPANIES[companyId].subdomain}.${TEST_BASE_DOMAIN}:5173`;
}

/**
 * Empresa del Host, como `subdomain_from_host` + `company_for_request` del backend: sin
 * puerto, exactamente `<subdominio>.<dominio base>`. Null si no es de ninguna empresa.
 */
export function companyIdForHost(host: string): TestCompanyId | null {
  const hostname = host.replace(/:\d+$/, '');
  const subdomain = tenantFromHostname(hostname, TEST_BASE_DOMAIN);
  const entry = Object.entries(TEST_COMPANIES).find(([, c]) => c.subdomain === subdomain);
  return entry ? (entry[0] as TestCompanyId) : null;
}

type Handler = (request: RecordedRequest) => Response | Promise<Response>;

export function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

/** Manejador de la ruta: exacta (con o sin la consulta `?…`) o con comodín `*`. */
function findHandler(routes: Record<string, Handler>, url: string): Handler | undefined {
  const full = url.replace(/^\/api/, '');
  const path = full.split('?')[0] ?? full;
  const exact = routes[full] ?? routes[path];
  if (exact) return exact;
  for (const [pattern, handler] of Object.entries(routes)) {
    if (!pattern.includes('*')) continue;
    const regex = new RegExp(
      `^${pattern
        .split('*')
        .map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
        .join('[^/]+')}$`,
    );
    if (regex.test(path)) return handler;
  }
  return undefined;
}

/**
 * fetch falso: cada ruta (sin /api) tiene su manejador; registra todas las peticiones.
 * La clave puede ser la ruta sin consulta (`/accounting/accounts/` atiende
 * `?page=1`) o llevar `*` para un segmento (p. ej. `/accounting/accounts/` + `*` + `/activate/`).
 *
 * `host`: el de la página (por defecto, la empresa Alfa). La cabecera X-Company ya no
 * existe (D-111): si una petición la lleva, la prueba falla en el acto.
 */
export function createFakeFetch(routes: Record<string, Handler>, options: { host?: string } = {}) {
  const host = options.host ?? hostFor('1');
  const requests: RecordedRequest[] = [];
  const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    const headers: Record<string, string> = {};
    new Headers(init?.headers).forEach((value, key) => {
      headers[key] = value;
    });
    const request: RecordedRequest = {
      url,
      method: init?.method ?? 'GET',
      headers,
      body: typeof init?.body === 'string' ? init.body : null,
      host,
    };
    requests.push(request);
    if ('x-company' in headers) {
      throw new Error(`Petición con X-Company (ya no existe, D-111): ${url}`);
    }
    const handler = findHandler(routes, url);
    if (!handler) return json({ detail: 'No encontrado.' }, 404);
    return handler(request);
  });
  return { fetch: fetchImpl as unknown as typeof fetch, requests };
}

/** Cuerpo de `/api/me/` (MeSerializer) para una empresa de las pruebas y un rol. */
export function meBody(
  companyId: TestCompanyId = '1',
  role: TestRole = TEST_ROLES[companyId],
  user: { id: number; email: string; full_name: string } = {
    id: 7,
    email: 'ana@example.com',
    full_name: 'Ana Nguema',
  },
) {
  const company = TEST_COMPANIES[companyId];
  return {
    ...user,
    company: {
      id: Number(companyId),
      name: company.name,
      subdomain: company.subdomain,
      base_currency: company.base_currency,
    },
    role,
  };
}

/** Ana, administradora de Alfa SA (XAF), en alfa.localhost. */
export const ME_BODY = meBody('1', 'admin');
/** Ana, lectora de Beta SARL (EUR), en beta-sarl.localhost. */
export const ME_BODY_BETA = meBody('2', 'viewer');

/** `/api/me/` de Ana en la empresa de la dirección, con su rol de `TEST_ROLES`. */
export function meFor(companyId: TestCompanyId) {
  return meBody(companyId);
}

/**
 * Rutas de un backend falso por empresa: la empresa sale del Host (`companyIdForHost`).
 * En un Host que no es de ninguna empresa (el dominio raíz, un subdominio desconocido)
 * el backend real rechaza todo token (401, `CompanyJWTAuthentication`): lo mismo aquí.
 * La cabecera X-Company no cuenta para nada.
 */
type SyncHandler = (request: RecordedRequest) => Response;

export function hostScoped(routes: Record<string, SyncHandler>): Record<string, SyncHandler> {
  return Object.fromEntries(
    Object.entries(routes).map(([path, handler]) => [
      path,
      (request: RecordedRequest) =>
        companyIdForHost(request.host) === null
          ? json({ detail: 'Token no válido o caducado.', code: 'token_not_valid' }, 401)
          : handler(request),
    ]),
  );
}

/** Valor que la prueba sabe presente; si falta, la prueba falla con un mensaje claro. */
export function defined<T>(value: T | null | undefined): T {
  if (value === null || value === undefined) throw new Error('Valor ausente en la prueba');
  return value;
}
