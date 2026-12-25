/**
 * Cliente de la API con autenticación JWT.
 *
 * - El access token vive solo en memoria (este objeto). Nunca en localStorage ni
 *   sessionStorage. El refresh va en una cookie httpOnly que JavaScript no ve.
 * - Ante un 401 se pide un refresh y se repite la petición una vez.
 * - Una sola petición de refresh en vuelo por pestaña (las demás esperan la misma
 *   promesa) y, entre pestañas, un Web Lock que impide rotar el refresh a la vez:
 *   dos refresh simultáneos con la misma cookie harían que el backend viera un token
 *   reutilizado y revocara todas las sesiones. El logout usa el mismo lock.
 * - Época de sesión: cada logout o fin de sesión la incrementa; un refresh que termina
 *   en otra época descarta el token recibido (no resucita una sesión cerrada).
 * - Toda petición de negocio lleva `Authorization: Bearer`. La empresa es la del Host de
 *   la página (`<subdominio>.<dominio base>`, D-111): no hay cabecera de empresa. El
 *   backend rechaza (401) un token emitido en otra dirección.
 * - Tras un logout en esta pestaña no se renueva el token hasta un nuevo login (aquí o
 *   en otra pestaña): ninguna petición rezagada resucita la sesión.
 * - Tras cada refresh se comprueba que el token sea del mismo usuario cargado.
 * - `/api/me/` debe ser de la empresa de la dirección (`tenant`); si no, la sesión se
 *   descarta (logout) y se lanza `invalidSession`. Si es de esta empresa pero no cumple
 *   el contrato, también se descarta: no queda viva una sesión que no se puede usar.
 * - Un 403 del refresh (cabecera anti-CSRF u `Origin` rechazados) termina la sesión de
 *   esta pestaña: no es «sin acceso a la empresa», que solo dice el 403 de `/api/me/`.
 */
import { apiConfig } from './config';
import {
  accessTokenUserId,
  ContractError,
  type CurrentUser,
  loginRequestBody,
  parseAccessToken,
  parseLoginChallenge,
  parseMe,
  TenantMismatchError,
} from './contract';
import { ApiError, kindForStatus, parseRetryAfter } from './errors';

export interface LockManagerLike {
  request<T>(name: string, callback: () => Promise<T>): Promise<T>;
}

export interface ChannelLike {
  postMessage(message: unknown): void;
  addEventListener(type: 'message', listener: (event: MessageEvent) => void): void;
  close(): void;
}

export type SessionEndReason =
  | 'sessionExpired'
  | 'loggedOutElsewhere'
  | 'loggedOut'
  /** `/api/me/` era de otra empresa que la de la dirección: se ha descartado la sesión. */
  | 'invalidSession'
  /** La sesión no se ha podido comprobar (refresh con 403, `/api/me/` ilegible): descartada. */
  | 'restoreError';

export type SessionEvent =
  | { type: 'ended'; reason: SessionEndReason }
  | { type: 'loggedInElsewhere' }
  /**
   * El access renovado es de otro usuario que el cargado con `getMe()` (en otra pestaña
   * se cerró la sesión y entró otra persona, y el aviso entre pestañas no llegó: sin
   * BroadcastChannel, por ejemplo). Hay que vaciar la caché y volver a cargar el usuario.
   */
  | { type: 'userChanged' };

export interface ApiClientOptions {
  /** Subdominio de la empresa de la dirección de la página (`tenantFromHostname`). */
  tenant: string;
  fetch?: typeof fetch;
  /** Web Locks; `null` para desactivar la coordinación entre pestañas. */
  locks?: LockManagerLike | null;
  /** Canal entre pestañas; `null` para desactivarlo. */
  channel?: ChannelLike | null;
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  /** JSON por defecto. Para adjuntos, el navegador genera el límite multipart. */
  body?: unknown;
  /** `blob`: el cuerpo binario; `file`: el cuerpo y su `Content-Disposition` (descargas). */
  responseType?: 'blob' | 'file';
  headers?: Record<string, string>;
  keepalive?: boolean;
  signal?: AbortSignal;
}

/** Respuesta de `responseType: 'file'`. */
export interface DownloadedFile {
  blob: Blob;
  contentDisposition: string | null;
  /** Cabeceras de la respuesta (p. ej. los avisos del PDF de una factura). */
  headers: Headers;
}

type ChannelMessage = { type: 'logout' } | { type: 'login' };

function defaultLocks(): LockManagerLike | null {
  // Web Locks puede faltar (navegadores antiguos, contextos no seguros, jsdom).
  const manager = (globalThis.navigator as Partial<Navigator> | undefined)?.locks;
  if (!manager) return null;
  return {
    request: <T>(name: string, callback: () => Promise<T>) =>
      manager.request(name, { mode: 'exclusive' }, callback),
  };
}

function defaultChannel(): ChannelLike | null {
  if (typeof BroadcastChannel === 'undefined') return null;
  return new BroadcastChannel(apiConfig.broadcastChannelName);
}

async function readJson(response: Response): Promise<unknown> {
  if (response.status === 204) return undefined;
  const text = await response.text();
  if (text === '') return undefined;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return undefined;
  }
}

async function toApiError(response: Response): Promise<ApiError> {
  return new ApiError(kindForStatus(response.status), {
    status: response.status,
    retryAfterSeconds: parseRetryAfter(response.headers.get('Retry-After')),
    body: await readJson(response),
  });
}

export class ApiClient {
  private accessToken: string | null = null;
  private refreshInFlight: Promise<string> | null = null;
  /** Se incrementa en cada logout o fin de sesión; invalida los refresh en vuelo. */
  private sessionEpoch = 0;
  /** Logout en esta pestaña: se pone al cerrar sesión y solo se quita con un login. */
  private loggedOut = false;
  /** Id del usuario cargado con `getMe()`; null si aún no se ha cargado. */
  private sessionUserId: string | null = null;
  /** Id de la empresa de la sesión (de `getMe()`); null sin sesión cargada. */
  private sessionCompanyId: string | null = null;
  private readonly tenant: string;
  private readonly listeners = new Set<(event: SessionEvent) => void>();
  private readonly fetchImpl: typeof fetch;
  private readonly locks: LockManagerLike | null;
  private readonly channel: ChannelLike | null;

  constructor(options: ApiClientOptions) {
    this.tenant = options.tenant;
    this.fetchImpl = options.fetch ?? ((input, init) => globalThis.fetch(input, init));
    this.locks = options.locks === undefined ? defaultLocks() : options.locks;
    this.channel = options.channel === undefined ? defaultChannel() : options.channel;
    this.channel?.addEventListener('message', (event) => {
      this.onChannelMessage(event.data);
    });
  }

  /**
   * Id de la empresa de la sesión cargada con `getMe()`, o null si no hay sesión cargada
   * (antes de `getMe()`, tras un logout o al terminar la sesión). Las escrituras lo usan
   * para no tocar la caché de una sesión que ya no está.
   */
  companyId(): string | null {
    return this.sessionCompanyId;
  }

  /**
   * Marca de la sesión cargada (época y usuario), o null si no hay usuario cargado.
   * Cambia con un logout, el fin de la sesión o un cambio de usuario en el refresh: una
   * escritura la captura al empezar y, si al terminar es otra, no toca la caché.
   */
  sessionMarker(): string | null {
    return this.sessionUserId === null
      ? null
      : `${String(this.sessionEpoch)}:${this.sessionUserId}`;
  }

  hasSession(): boolean {
    return this.accessToken !== null;
  }

  subscribe(listener: (event: SessionEvent) => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  /**
   * Primer paso del inicio de sesión. Devuelve null si la sesión queda abierta, o el
   * desafío que hay que pasar a `verifyLogin` con el código de la verificación en dos
   * pasos. Lanza `invalidCredentials`, `rateLimited`, `network`…
   */
  async login(email: string, password: string): Promise<string | null> {
    const body = await this.postLogin(apiConfig.endpoints.login, loginRequestBody(email, password));
    const challenge = parseLoginChallenge(body);
    if (challenge === null) this.openSession(body);
    return challenge;
  }

  /**
   * Segundo paso: código de la aplicación o de recuperación. Con `remember`, el servidor
   * no lo vuelve a pedir en este navegador durante 30 días. Un código rechazado es
   * `invalidCredentials` con el motivo en `body.code`.
   */
  async verifyLogin(challenge: string, code: string, remember: boolean): Promise<void> {
    this.openSession(
      await this.postLogin(apiConfig.endpoints.loginVerify, { challenge, code, remember }),
    );
  }

  private async postLogin(path: string, body: Record<string, unknown>): Promise<unknown> {
    const response = await this.send(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (response.status === 401) {
      throw new ApiError('invalidCredentials', { status: 401, body: await readJson(response) });
    }
    if (!response.ok) throw await toApiError(response);
    return readJson(response);
  }

  private openSession(body: unknown): void {
    this.accessToken = parseAccessToken(body);
    this.loggedOut = false;
    this.sessionUserId = null;
    this.sessionCompanyId = null;
    this.channel?.postMessage({ type: 'login' } satisfies ChannelMessage);
  }

  /**
   * Cambia la contraseña. El servidor cierra todas las sesiones y devuelve un token nuevo
   * (y su cookie) para seguir en esta. Va con el Web Lock del refresh: si otra pestaña
   * renovara a la vez con la cookie anterior, el servidor la rechazaría y se cerraría la
   * sesión. El token se renueva antes, fuera del lock, porque `refresh()` también lo toma.
   */
  async changePassword(current: string, password: string, language: string): Promise<void> {
    const epoch = this.sessionEpoch;
    const post = (token: string) =>
      this.withRefreshLock(async () => {
        const answer = await this.sendAuthenticated(
          apiConfig.endpoints.passwordChange,
          { method: 'POST', body: { current_password: current, password, language } },
          token,
        );
        if (answer.ok && !this.isStale(epoch)) {
          this.accessToken = parseAccessToken(await readJson(answer));
        }
        return answer;
      });
    const user = this.sessionUserId;
    const token = this.accessToken ?? (await this.refresh());
    this.assertSameUser(user, token);
    let response = await post(token);
    if (response.status === 401) {
      const fresh = await this.refresh();
      this.assertSameUser(user, fresh);
      response = await post(fresh);
    }
    if (!response.ok) throw await toApiError(response);
  }

  /**
   * POST público, sin sesión (invitaciones y contraseña olvidada). Como el login: JSON,
   * `Origin` lo pone el navegador y el backend no exige `X-Requested-With`. No lleva
   * `Authorization` ni la cookie del refresh (`credentials: 'omit'`): esas vistas no
   * autentican y no deben recibir nada de la sesión. No toca el estado de la sesión.
   * Devuelve el JSON de la respuesta o lanza `ApiError` (`validation`, `rateLimited`…).
   */
  async publicPost(path: string, body: unknown): Promise<unknown> {
    const response = await this.send(path, {
      method: 'POST',
      credentials: 'omit',
      headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!response.ok) throw await toApiError(response);
    return readJson(response);
  }

  /**
   * Al cargar la app: intenta recuperar la sesión con la cookie del refresh.
   * Devuelve false si no hay sesión; lanza si no hay conexión u otro error.
   */
  async restoreSession(): Promise<boolean> {
    try {
      await this.refresh();
      return true;
    } catch (error) {
      // Un 403 del refresh no es «sin sesión»: el que llama lo muestra como sesión que no
      // se ha podido comprobar.
      if (error instanceof ApiError && error.kind === 'sessionExpired' && error.status !== 403) {
        return false;
      }
      throw error;
    }
  }

  /**
   * Cierra la sesión. Con `all`, antes revoca todas las sesiones del usuario
   * (logout-all, con Bearer). El logout no exige Bearer: solo la cabecera anti-CSRF;
   * siempre responde 204 y borra la cookie. El estado local se limpia en el acto y
   * aunque falle la red.
   *
   * Se espera a cualquier refresh en vuelo y las llamadas van bajo el Web Lock del
   * refresh: si el servidor acaba de rotar la cookie, el logout debe enviar la sucesora
   * (la que el navegador guarda al llegar la respuesta del refresh), no la anterior.
   *
   * No lanza: si falla la red o el Web Lock, la sesión local se cierra igual. Al terminar
   * emite siempre `ended` (motivo `loggedOut`, o `reason`) en esta pestaña, también si no
   * había token.
   */
  async logout(
    options: { all?: boolean; reason?: 'loggedOut' | 'invalidSession' | 'restoreError' } = {},
  ): Promise<void> {
    const token = this.accessToken;
    this.loggedOut = true;
    this.sessionEpoch += 1;
    this.accessToken = null;
    this.sessionUserId = null;
    this.sessionCompanyId = null;
    try {
      await this.refreshInFlight?.catch(() => undefined);
      await this.withRefreshLock(async () => {
        if (options.all) await this.revokeAllSessions(token);
        try {
          await this.send(apiConfig.endpoints.logout, {
            method: 'POST',
            headers: { ...apiConfig.cookieAuthHeaders },
          });
        } catch {
          // Sin conexión: la cookie caducará sola; el estado local ya está limpio.
        }
      });
    } catch {
      // El Web Lock ha fallado: el cierre local sigue adelante.
    } finally {
      this.accessToken = null;
      this.channel?.postMessage({ type: 'logout' } satisfies ChannelMessage);
      this.emit({ type: 'ended', reason: options.reason ?? 'loggedOut' });
    }
  }

  /**
   * logout-all. Se llama con el Web Lock del refresh ya tomado, así que si el access
   * falta o ha caducado se renueva aquí directamente (sin `refresh()`, que esperaría
   * al mismo lock) y el token obtenido no se guarda: la sesión ya está cerrada.
   */
  private async revokeAllSessions(token: string | null): Promise<void> {
    const revoke = (access: string) =>
      this.send(apiConfig.endpoints.logoutAll, {
        method: 'POST',
        headers: { Accept: 'application/json', Authorization: `Bearer ${access}` },
      });
    try {
      if (token !== null && (await revoke(token)).status !== 401) return;
      const response = await this.send(apiConfig.endpoints.refresh, {
        method: 'POST',
        headers: { ...apiConfig.cookieAuthHeaders },
      });
      if (!response.ok) return;
      await revoke(parseAccessToken(await readJson(response)));
    } catch {
      // Sin conexión o contrato roto: se sigue con el cierre local.
    }
  }

  /**
   * Usuario de la sesión y su empresa (la de la dirección). Su id queda como referencia
   * para comprobar cada refresh. Si la empresa de la respuesta no es la de la dirección,
   * la sesión no vale: se cierra (también en el servidor, para no volver a recuperarla
   * con la misma cookie) y se lanza `invalidSession`. Si es la empresa de la dirección
   * pero la respuesta no cumple el contrato, también se cierra en el servidor (motivo
   * `restoreError`) y se relanza el `ContractError`: una sesión cuyo `/api/me/` no se
   * puede usar no debe quedar viva. Un 403 (sin acceso a esta empresa) llega como
   * `forbidden`, sin reintentos.
   */
  async getMe(): Promise<CurrentUser> {
    const epoch = this.sessionEpoch;
    const body = await this.request(apiConfig.endpoints.me);
    let user: CurrentUser;
    try {
      user = parseMe(body, this.tenant);
    } catch (error) {
      if (!(error instanceof ContractError)) throw error;
      const mismatch = error instanceof TenantMismatchError;
      await this.logout({ reason: mismatch ? 'invalidSession' : 'restoreError' });
      if (mismatch) throw new ApiError('invalidSession');
      throw error;
    }
    if (epoch === this.sessionEpoch) {
      this.sessionUserId = user.id;
      this.sessionCompanyId = user.company.id;
    }
    return user;
  }

  /** Petición autenticada a la API. Devuelve el JSON de la respuesta (o undefined si 204). */
  async request(path: string, options: RequestOptions = {}): Promise<unknown> {
    // Usuario de la sesión al empezar: la petición se hace en su nombre. Si un refresh
    // entretanto trae el token de OTRO usuario (otra pestaña inició sesión con otra
    // cuenta), la petición no se envía ni se repite con ese token: sería una escritura
    // hecha por quien no la pidió.
    const user = this.sessionUserId;
    // Una escritura exige saber en nombre de quién se hace: sin usuario cargado (antes de
    // `getMe()` o tras cerrar sesión) no se envía.
    if (user === null && (options.method ?? 'GET') !== 'GET') {
      throw new ApiError('sessionExpired');
    }
    const token = this.accessToken ?? (await this.refresh());
    this.assertSameUser(user, token);
    let response = await this.sendAuthenticated(path, options, token);
    if (response.status === 401) {
      // Si otra petición ya renovó el token mientras tanto, se reutiliza sin otro refresh.
      const current = this.accessToken;
      const fresh = current !== null && current !== token ? current : await this.refresh();
      this.assertSameUser(user, fresh);
      response = await this.sendAuthenticated(path, options, fresh);
      if (response.status === 401) {
        this.endSession('sessionExpired');
        throw new ApiError('sessionExpired', { status: 401, body: await readJson(response) });
      }
    }
    if (!response.ok) throw await toApiError(response);
    if (options.responseType === 'file') {
      const file: DownloadedFile = {
        blob: await response.blob(),
        contentDisposition: response.headers.get('content-disposition'),
        headers: response.headers,
      };
      return file;
    }
    return options.responseType === 'blob' ? response.blob() : readJson(response);
  }

  /**
   * El token es del usuario con el que empezó la petición. Si es de otro, la petición se
   * abandona con `sessionExpired` (el aviso `userChanged` ya lo emitió el refresh y la
   * sesión se recarga con el usuario nuevo). Sin usuario cargado o sin `user_id`
   * legible no hay con qué comparar.
   */
  private assertSameUser(expected: string | null, token: string): void {
    if (expected === null) return;
    const actual = accessTokenUserId(token);
    if (actual !== null && actual !== expected) throw new ApiError('sessionExpired');
  }

  /** Renueva el access token. Una sola petición en vuelo por pestaña y una a la vez entre pestañas. */
  refresh(): Promise<string> {
    if (this.refreshInFlight === null) {
      const epoch = this.sessionEpoch;
      const pending = this.withRefreshLock(() => this.doRefresh(epoch));
      this.refreshInFlight = pending.finally(() => {
        this.refreshInFlight = null;
      });
    }
    return this.refreshInFlight;
  }

  private withRefreshLock<T>(run: () => Promise<T>): Promise<T> {
    return this.locks ? this.locks.request(apiConfig.refreshLockName, run) : run();
  }

  private async doRefresh(epoch: number): Promise<string> {
    // Si hubo logout o fin de sesión mientras se esperaba el lock, no se renueva; tras un
    // logout en esta pestaña, tampoco después (hasta un nuevo login).
    if (this.isStale(epoch)) throw new ApiError('sessionExpired');
    const response = await this.send(apiConfig.endpoints.refresh, {
      method: 'POST',
      headers: { ...apiConfig.cookieAuthHeaders },
    });
    // Y si ocurrió mientras la petición estaba en vuelo, se descarta lo recibido.
    if (this.isStale(epoch)) throw new ApiError('sessionExpired');
    if (response.ok) {
      const token = parseAccessToken(await readJson(response));
      if (this.isStale(epoch)) throw new ApiError('sessionExpired');
      this.accessToken = token;
      this.checkSessionUser(token);
      return token;
    }
    // 401: sesión terminada (sin cookie, caducada, sesión máxima, reutilización,
    // contraseña cambiada); el servidor ya ha borrado la cookie. 429 no cierra la sesión
    // (se reintenta más tarde). Las demás pestañas comparten la cookie: también se les avisa.
    // 403: la cabecera anti-CSRF o el `Origin` de ESTA pestaña no valen; la sesión de esta
    // pestaña no se puede renovar y termina (al login con «No se ha podido comprobar tu
    // sesión»), sin avisar a las demás. No es «sin acceso a esta empresa»: eso solo lo
    // dice un 403 de `/api/me/`.
    if (response.status === 403) {
      this.endSession('restoreError');
      throw new ApiError('sessionExpired', { status: 403, body: await readJson(response) });
    }
    if (response.status === 401) {
      this.endSession('sessionExpired', { broadcast: true });
      throw new ApiError('sessionExpired', {
        status: response.status,
        body: await readJson(response),
      });
    }
    throw await toApiError(response);
  }

  /** La renovación iniciada en `epoch` ya no vale (logout en esta pestaña o fin de sesión). */
  private isStale(epoch: number): boolean {
    return this.loggedOut || epoch !== this.sessionEpoch;
  }

  private sendAuthenticated(path: string, options: RequestOptions, token: string) {
    const headers: Record<string, string> = {
      Accept: 'application/json',
      ...options.headers,
      Authorization: `Bearer ${token}`,
    };
    const init: RequestInit = { method: options.method ?? 'GET', headers };
    if (options.keepalive) init.keepalive = true;
    if (options.body instanceof FormData) {
      init.body = options.body;
    } else if (options.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(options.body);
    }
    if (options.signal) init.signal = options.signal;
    return this.send(path, init);
  }

  private async send(path: string, init: RequestInit): Promise<Response> {
    try {
      return await this.fetchImpl(`${apiConfig.baseUrl}${path}`, {
        credentials: 'same-origin',
        ...init,
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') throw error;
      throw new ApiError('network');
    }
  }

  /**
   * Termina la sesión local. Con `broadcast`, avisa a las demás pestañas para que
   * limpien su token y sus datos; solo si esta pestaña tenía sesión, para que
   * una pestaña recién abierta sin sesión no cierre la de las demás.
   */
  private endSession(reason: SessionEndReason, options: { broadcast?: boolean } = {}): void {
    const hadSession = this.accessToken !== null;
    this.sessionEpoch += 1;
    this.accessToken = null;
    this.sessionUserId = null;
    this.sessionCompanyId = null;
    if (!hadSession) return;
    if (options.broadcast) this.channel?.postMessage({ type: 'logout' } satisfies ChannelMessage);
    this.emit({ type: 'ended', reason });
  }

  /**
   * Si el token renovado es de otro usuario que el cargado, se avisa (`userChanged`) y se
   * olvida el usuario: lo vuelve a fijar el próximo `getMe()`. Un token sin `user_id`
   * legible no se considera un cambio (el contrato lo comprueban sus pruebas).
   */
  private checkSessionUser(token: string): void {
    const expected = this.sessionUserId;
    const actual = accessTokenUserId(token);
    if (expected === null || actual === null || actual === expected) return;
    this.sessionUserId = null;
    this.sessionCompanyId = null;
    this.emit({ type: 'userChanged' });
  }

  private emit(event: SessionEvent): void {
    for (const listener of this.listeners) listener(event);
  }

  private onChannelMessage(data: unknown): void {
    // Mensajes de otras pestañas: se comprueba la forma antes de usarlos.
    if (typeof data !== 'object' || data === null || !('type' in data)) return;
    const type = data.type;
    if (type === 'logout') {
      this.endSession('loggedOutElsewhere');
    } else if (type === 'login' && this.accessToken === null) {
      // Un login en otra pestaña es un login: vuelve a permitir el refresh aquí.
      this.loggedOut = false;
      this.emit({ type: 'loggedInElsewhere' });
    }
  }
}
