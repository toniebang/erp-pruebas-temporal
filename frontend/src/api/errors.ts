/**
 * Errores de la API clasificados para la interfaz. La interfaz muestra un mensaje
 * traducido según `kind`; el `detail` del servidor (en español) solo se usa como apoyo.
 */
export type ApiErrorKind =
  | 'invalidCredentials' // 401 en el login
  | 'sessionExpired' // el refresh falló: hay que volver a iniciar sesión
  | 'invalidSession' // /me/ es de otra empresa que la de la dirección: sesión descartada
  | 'rateLimited' // 429
  | 'network' // sin conexión o el servidor no responde
  | 'forbidden' // 403
  | 'notFound' // 404
  | 'conflict' // 409
  | 'validation' // 400
  | 'serverBusy' // 503
  | 'server' // 5xx
  | 'unexpected';

export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status: number | null;
  /** Segundos de espera indicados por `Retry-After` (429 y 503), si vienen. */
  readonly retryAfterSeconds: number | null;
  /** Cuerpo JSON del error, tal cual (p. ej. errores por campo de DRF). */
  readonly body: unknown;

  constructor(
    kind: ApiErrorKind,
    options: { status?: number | null; retryAfterSeconds?: number | null; body?: unknown } = {},
  ) {
    super(kind);
    this.name = 'ApiError';
    this.kind = kind;
    this.status = options.status ?? null;
    this.retryAfterSeconds = options.retryAfterSeconds ?? null;
    this.body = options.body;
  }
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

const DAYS = '(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)';
const LONG_DAYS = '(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)';
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const MONTH = `(${MONTHS.join('|')})`;
const TIME = '(\\d{2}):(\\d{2}):(\\d{2})';
/** IMF-fixdate: `Sun, 06 Nov 1994 08:49:37 GMT`. */
const IMF_FIXDATE = new RegExp(`^${DAYS}, (\\d{2}) ${MONTH} (\\d{4}) ${TIME} GMT$`);
/** RFC 850 (obsoleto): `Sunday, 06-Nov-94 08:49:37 GMT`. */
const RFC_850 = new RegExp(`^${LONG_DAYS}, (\\d{2})-${MONTH}-(\\d{2}) ${TIME} GMT$`);
/** asctime (obsoleto): `Sun Nov  6 08:49:37 1994`. */
const ASCTIME = new RegExp(`^${DAYS} ${MONTH} ([ \\d]\\d) ${TIME} (\\d{4})$`);

function utc(year: number, month: string, day: string, h: string, m: string, s: string) {
  const time = Date.UTC(year, MONTHS.indexOf(month), Number(day), Number(h), Number(m), Number(s));
  return Number.isNaN(time) ? null : time;
}

/**
 * Fecha HTTP (RFC 9110, 5.6.7) en milisegundos, solo con sus tres formatos: nada de
 * `Date.parse`, que admite textos como «-5» o «1.5» como fechas del año 2001.
 */
export function parseHttpDate(value: string): number | null {
  let match = IMF_FIXDATE.exec(value);
  if (match) {
    const [, day = '', month = '', year = '', h = '', m = '', s = ''] = match;
    return utc(Number(year), month, day, h, m, s);
  }
  match = RFC_850.exec(value);
  if (match) {
    const [, day = '', month = '', yy = '', h = '', m = '', s = ''] = match;
    // Año de dos cifras: se toma el siglo que lo deja más cerca de hoy (00-69 = 20xx).
    const year = Number(yy) < 70 ? 2000 + Number(yy) : 1900 + Number(yy);
    return utc(year, month, day, h, m, s);
  }
  match = ASCTIME.exec(value);
  if (match) {
    const [, month = '', day = '', h = '', m = '', s = '', year = ''] = match;
    return utc(Number(year), month, day.trim(), h, m, s);
  }
  return null;
}

/**
 * `Retry-After` en segundos: un entero no negativo o una fecha HTTP. Cualquier otra
 * cosa (negativos, decimales, texto) no es válida y devuelve null.
 */
export function parseRetryAfter(value: string | null, now: number = Date.now()): number | null {
  if (value === null) return null;
  const trimmed = value.trim();
  if (trimmed === '') return null;
  if (/^\d+$/.test(trimmed)) return Number.parseInt(trimmed, 10);
  const date = parseHttpDate(trimmed);
  if (date === null) return null;
  return Math.max(0, Math.ceil((date - now) / 1000));
}

export function kindForStatus(status: number): ApiErrorKind {
  if (status === 400) return 'validation';
  if (status === 401) return 'sessionExpired';
  if (status === 403) return 'forbidden';
  if (status === 404) return 'notFound';
  if (status === 409) return 'conflict';
  if (status === 429) return 'rateLimited';
  if (status === 503) return 'serverBusy';
  if (status >= 500) return 'server';
  return 'unexpected';
}
