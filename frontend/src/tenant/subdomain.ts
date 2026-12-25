/**
 * Empresa de la dirección (D-111): cada cliente entra por `<subdominio>.<dominio base>` y
 * la dirección determina la empresa. Copia de las reglas de
 * `backend/apps/core/subdomains.py` (formato y nombres reservados), con prueba de paridad
 * (`subdomainBackendParity.test.ts`): el backend manda; aquí solo sirven para decidir qué
 * mostrar y para validar la página «Tu empresa» antes de redirigir.
 */

/** SUBDOMAIN_CORE: 3 a 40 caracteres, minúsculas ASCII, dígitos y guiones, sin guion en los extremos. */
export const SUBDOMAIN_PATTERN = /^[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])$/;
export const SUBDOMAIN_MIN_LENGTH = 3;
export const SUBDOMAIN_MAX_LENGTH = 40;

/** RESERVED_SUBDOMAINS del backend, en el mismo orden (ordenada). */
export const RESERVED_SUBDOMAINS: readonly string[] = [
  'abuse',
  'account',
  'accounts',
  'admin',
  'aide',
  'api',
  'app',
  'apps',
  'assets',
  'auth',
  'autoconfig',
  'autodiscover',
  'ayuda',
  'backend',
  'beta',
  'billing',
  'blog',
  'cdn',
  'ci',
  'compte',
  'connexion',
  'console',
  'cuenta',
  'dashboard',
  'demo',
  'dev',
  'docs',
  'email',
  'erp',
  'facturacion',
  'facturation',
  'files',
  'frontend',
  'ftp',
  'git',
  'grafana',
  'help',
  'hostmaster',
  'id',
  'imap',
  'img',
  'images',
  'inscription',
  'internal',
  'intranet',
  'localhost',
  'login',
  'logout',
  'mail',
  'media',
  'metrics',
  'monitor',
  'mx',
  'no-reply',
  'noreply',
  'ns',
  'ns1',
  'ns2',
  'ns3',
  'ns4',
  'oauth',
  'ohada',
  'ohadaerp',
  'panel',
  'pay',
  'payment',
  'payments',
  'pop',
  'pop3',
  'portal',
  'postmaster',
  'preprod',
  'prod',
  'public',
  'registro',
  'sandbox',
  'secure',
  'security',
  'seguridad',
  'signin',
  'signup',
  'smtp',
  'soporte',
  'sso',
  'staging',
  'static',
  'status',
  'support',
  'system',
  'test',
  'uploads',
  'vpn',
  'webmail',
  'www',
  'www1',
  'www2',
];

const RESERVED = new Set(RESERVED_SUBDOMAINS);

export type SubdomainProblem = 'required' | 'format' | 'reserved';

/** Qué falla en un subdominio (como `subdomain_error` del backend); null si es válido. */
export function subdomainProblem(value: string): SubdomainProblem | null {
  if (value === '') return 'required';
  if (!SUBDOMAIN_PATTERN.test(value) || value.includes('--')) return 'format';
  if (RESERVED.has(value)) return 'reserved';
  return null;
}

/** Nombre de dominio como `tenant_base_domain` del backend: minúsculas ASCII, sin puerto. */
const BASE_DOMAIN_LABEL = '[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?';
const BASE_DOMAIN = new RegExp(`^${BASE_DOMAIN_LABEL}(?:\\.${BASE_DOMAIN_LABEL})*$`);

export function isValidBaseDomain(value: string): boolean {
  return value.length <= 200 && BASE_DOMAIN.test(value);
}

/**
 * Subdominio de empresa de `hostname` (`location.hostname`: sin puerto, en minúsculas)
 * o null. Como `subdomain_from_host` del backend: exactamente `<subdominio>.<base>`, con
 * una sola etiqueta válida y no reservada. El dominio raíz, dos etiquetas, una IP o un
 * nombre reservado no son una empresa: la aplicación muestra la página «Tu empresa».
 */
export function tenantFromHostname(hostname: string, baseDomain: string): string | null {
  // Solo ASCII antes de pasar a minúsculas (el backend hace lo mismo: «K» Kelvin → «k»).
  if (!/^[\x21-\x7e]+$/.test(hostname)) return null;
  const host = hostname.toLowerCase();
  const suffix = `.${baseDomain.toLowerCase()}`;
  if (baseDomain === '' || !host.endsWith(suffix)) return null;
  const label = host.slice(0, -suffix.length);
  if (label.includes('.') || subdomainProblem(label) !== null) return null;
  return label;
}

/**
 * Lo que el usuario escribe en «Tu empresa», limpio: sin espacios, en minúsculas (solo
 * A-Z: el navegador y el backend tratan el Host sin distinguir mayúsculas, pero un
 * carácter no ASCII nunca se convierte en otro) y sin lo que sobra si pega la dirección
 * entera (`https://`, el dominio base, el puerto o una ruta). Con otro esquema que no
 * sea http o https se devuelve sin limpiar (y no pasa la regla de formato).
 */
export function normalizeCompanyAddress(input: string, baseDomain: string): string {
  let value = input.trim().replace(/[A-Z]/g, (char) => char.toLowerCase());
  value = value.replace(/^https?:\/\//, '');
  // Otro esquema (`file:`, `wss:`, `javascript:`, `tel:`, un segundo `https://`…): un «:»
  // antes de cualquier punto o barra. No se limpia nada, para que el nombre del esquema
  // nunca acabe como subdominio de otra empresa: el «:» da error de formato.
  if (/^[^./]*:/.test(value)) return value;
  value = value.replace(/[/?#].*$/, '');
  value = value.replace(/:\d*$/, '');
  const suffix = `.${baseDomain.toLowerCase()}`;
  if (baseDomain !== '' && value.endsWith(suffix)) value = value.slice(0, -suffix.length);
  return value;
}

/** Lo más largo que se acepta en el campo de «Tu empresa» (una dirección pegada entera). */
export const COMPANY_ADDRESS_INPUT_MAX_LENGTH = 300;

export type CompanyAddressProblem = SubdomainProblem | 'tooLong';

/**
 * Valida lo escrito en «Tu empresa». El campo no lleva `maxlength`: el navegador cortaría
 * lo pegado antes de limpiarlo y podría dejar el nombre de otra empresa («acmecorp» →
 * «acme»). Una entrada demasiado larga se rechaza aquí con un mensaje propio.
 */
export function companyAddressProblem(
  input: string,
  baseDomain: string,
): { subdomain: string; problem: CompanyAddressProblem | null } {
  const subdomain = normalizeCompanyAddress(input, baseDomain);
  if (input.trim().length > COMPANY_ADDRESS_INPUT_MAX_LENGTH) {
    return { subdomain, problem: 'tooLong' };
  }
  const problem = subdomainProblem(subdomain);
  if (problem === 'format' && /^[a-z0-9-]+$/.test(subdomain)) {
    if (subdomain.length > SUBDOMAIN_MAX_LENGTH) return { subdomain, problem: 'tooLong' };
  }
  return { subdomain, problem };
}

/** Dirección de la empresa con el esquema y el puerto de la página actual. */
export function companyUrl(
  subdomain: string,
  baseDomain: string,
  current: Pick<Location, 'protocol' | 'port'>,
): string {
  const port = current.port === '' ? '' : `:${current.port}`;
  return `${current.protocol}//${subdomain}.${baseDomain}${port}/`;
}
