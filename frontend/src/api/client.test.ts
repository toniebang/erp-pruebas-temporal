import { describe, expect, it, vi } from 'vitest';
import { createFakeFetch, json, ME_BODY } from '../test/fakeApi';
import { ApiClient, type ChannelLike, type LockManagerLike } from './client';
import { ApiError } from './errors';

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

function makeClient(routes: Parameters<typeof createFakeFetch>[0], extra = {}) {
  const fake = createFakeFetch(routes);
  const client = new ApiClient({
    tenant: 'alfa',
    fetch: fake.fetch,
    locks: null,
    channel: null,
    ...extra,
  });
  return { client, ...fake };
}

describe('ApiClient', () => {
  it('envía Bearer y ninguna cabecera de empresa en las peticiones de negocio', async () => {
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'A1' }),
      '/parties/': () => json([]),
    });
    await client.login('ana@example.com', 'secreto');
    await client.request('/parties/');

    const call = requests.at(-1);
    expect(call?.headers['authorization']).toBe('Bearer A1');
    expect(call?.headers['x-company']).toBeUndefined();
  });

  it('getMe guarda la empresa de la sesión y el logout la olvida', async () => {
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'A1' }),
      '/me/': () => json(ME_BODY),
      '/auth/logout/': () => new Response(null, { status: 204 }),
    });
    await client.login('ana@example.com', 'secreto');
    expect(client.companyId()).toBeNull();
    const user = await client.getMe();
    expect(user.company).toMatchObject({ id: '1', subdomain: 'alfa', role: 'admin' });
    expect(client.companyId()).toBe('1');
    expect(requests.at(-1)?.headers['x-company']).toBeUndefined();
    await client.logout();
    expect(client.companyId()).toBeNull();
  });

  it('el login envía email y contraseña y no guarda el token en el almacenamiento', async () => {
    const { client, requests } = makeClient({ '/auth/login/': () => json({ access: 'A1' }) });
    await client.login('ana@example.com', 'secreto');
    expect(JSON.parse(requests[0]?.body ?? '{}')).toEqual({
      email: 'ana@example.com',
      password: 'secreto',
    });
    expect(client.hasSession()).toBe(true);
    const stored = (storage: Storage) =>
      Array.from({ length: storage.length }, (_, i) =>
        storage.getItem(storage.key(i) ?? ''),
      ).join();
    expect(stored(localStorage)).not.toContain('A1');
    expect(stored(sessionStorage)).not.toContain('A1');
  });

  it('el login con credenciales incorrectas lanza invalidCredentials', async () => {
    const { client } = makeClient({
      '/auth/login/': () => json({ detail: 'No active account' }, 401),
    });
    await expect(client.login('a@b.c', 'x')).rejects.toMatchObject({ kind: 'invalidCredentials' });
    expect(client.hasSession()).toBe(false);
  });

  it('el login con 429 informa del tiempo de espera de Retry-After', async () => {
    const { client } = makeClient({
      '/auth/login/': () => json({ detail: 'throttled' }, 429, { 'Retry-After': '37' }),
    });
    await expect(client.login('a@b.c', 'x')).rejects.toMatchObject({
      kind: 'rateLimited',
      retryAfterSeconds: 37,
    });
  });

  it('sin conexión lanza network', async () => {
    const client = new ApiClient({
      tenant: 'alfa',
      fetch: () => Promise.reject(new TypeError('Failed to fetch')),
      locks: null,
      channel: null,
    });
    await expect(client.login('a@b.c', 'x')).rejects.toMatchObject({ kind: 'network' });
  });

  it('el refresh no lleva cuerpo y sí la cabecera anti-CSRF', async () => {
    const { client, requests } = makeClient({ '/auth/refresh/': () => json({ access: 'R1' }) });
    expect(await client.restoreSession()).toBe(true);
    expect(requests[0]?.method).toBe('POST');
    expect(requests[0]?.body).toBeNull();
    expect(requests[0]?.headers['x-requested-with']).toBe('XMLHttpRequest');
  });

  it('restoreSession devuelve false si no hay cookie de refresh válida', async () => {
    const { client } = makeClient({
      '/auth/refresh/': () => json({ detail: 'x', code: 'token_not_valid' }, 401),
    });
    expect(await client.restoreSession()).toBe(false);
  });

  it('ante un 401 renueva el token y repite la petición una vez', async () => {
    let calls = 0;
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'OLD' }),
      '/auth/refresh/': () => json({ access: 'NEW' }),
      '/data/': (request) => {
        calls += 1;
        return request.headers['authorization'] === 'Bearer NEW'
          ? json({ ok: true })
          : json({ detail: 'expired' }, 401);
      },
    });
    await client.login('a@b.c', 'x');
    await expect(client.request('/data/')).resolves.toEqual({ ok: true });
    expect(calls).toBe(2);
    expect(requests.filter((r) => r.url === '/api/auth/refresh/')).toHaveLength(1);
  });

  it('varias peticiones con 401 simultáneas comparten un solo refresh', async () => {
    const gate = deferred<Response>();
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'OLD' }),
      '/auth/refresh/': () => gate.promise,
      '/data/': (request) =>
        request.headers['authorization'] === 'Bearer NEW'
          ? json({ ok: true })
          : json({ detail: 'expired' }, 401),
    });
    await client.login('a@b.c', 'x');
    const pending = [client.request('/data/'), client.request('/data/'), client.request('/data/')];
    await vi.waitFor(() => {
      expect(requests.filter((r) => r.url === '/api/auth/refresh/')).toHaveLength(1);
    });
    gate.resolve(json({ access: 'NEW' }));
    await expect(Promise.all(pending)).resolves.toEqual([{ ok: true }, { ok: true }, { ok: true }]);
    expect(requests.filter((r) => r.url === '/api/auth/refresh/')).toHaveLength(1);
  });

  it('si el refresh falla, cierra la sesión y avisa de que ha caducado', async () => {
    const { client } = makeClient({
      '/auth/login/': () => json({ access: 'OLD' }),
      '/auth/refresh/': () => json({ detail: 'expired' }, 401),
      '/data/': () => json({ detail: 'expired' }, 401),
    });
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    await expect(client.request('/data/')).rejects.toMatchObject({ kind: 'sessionExpired' });
    expect(client.hasSession()).toBe(false);
    expect(listener).toHaveBeenCalledWith({ type: 'ended', reason: 'sessionExpired' });
  });

  it('serializa el refresh con un Web Lock entre pestañas', async () => {
    const lockNames: string[] = [];
    const locks: LockManagerLike = {
      request: (name, callback) => {
        lockNames.push(name);
        return callback();
      },
    };
    const { client } = makeClient({ '/auth/refresh/': () => json({ access: 'R1' }) }, { locks });
    await client.refresh();
    expect(lockNames).toEqual(['ohadaerp-auth-refresh']);
  });

  it('el logout limpia la sesión aunque falle la red y avisa a las otras pestañas', async () => {
    const posted: unknown[] = [];
    const channel: ChannelLike = {
      postMessage: (message) => posted.push(message),
      addEventListener: () => undefined,
      close: () => undefined,
    };
    let online = true;
    const client = new ApiClient({
      tenant: 'alfa',
      fetch: (input) => {
        if (!online) return Promise.reject(new TypeError('offline'));
        expect(input).toBe('/api/auth/login/');
        return Promise.resolve(json({ access: 'A1' }));
      },
      locks: null,
      channel,
    });
    await client.login('a@b.c', 'x');
    online = false;
    await client.logout();
    expect(client.hasSession()).toBe(false);
    expect(posted).toContainEqual({ type: 'logout' });
  });

  it('un logout en otra pestaña termina la sesión de esta', async () => {
    let onMessage: ((event: MessageEvent) => void) | undefined;
    const channel: ChannelLike = {
      postMessage: () => undefined,
      addEventListener: (_type, listener) => {
        onMessage = listener;
      },
      close: () => undefined,
    };
    const { client } = makeClient({ '/auth/login/': () => json({ access: 'A1' }) }, { channel });
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    onMessage?.(new MessageEvent('message', { data: { type: 'logout' } }));
    expect(client.hasSession()).toBe(false);
    expect(listener).toHaveBeenCalledWith({ type: 'ended', reason: 'loggedOutElsewhere' });
  });

  it('un error 400 conserva el cuerpo con los errores por campo', async () => {
    const { client } = makeClient({
      '/auth/login/': () => json({ access: 'A1' }),
      '/data/': () => json({ name: ['Obligatorio.'] }, 400),
    });
    await client.login('a@b.c', 'x');
    const error = await client.request('/data/').catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ kind: 'validation', body: { name: ['Obligatorio.'] } });
  });

  it('el logout no envía Bearer ni cuerpo, sí la cabecera anti-CSRF', async () => {
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'A1' }),
      '/auth/logout/': () => new Response(null, { status: 204 }),
    });
    await client.login('a@b.c', 'x');
    await client.logout();
    const call = requests.at(-1);
    expect(call?.url).toBe('/api/auth/logout/');
    expect(call?.method).toBe('POST');
    expect(call?.body).toBeNull();
    expect(call?.headers['authorization']).toBeUndefined();
    expect(call?.headers['x-requested-with']).toBe('XMLHttpRequest');
    expect(client.hasSession()).toBe(false);
  });

  it('logout-all revoca con Bearer y después borra la cookie con el logout', async () => {
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'A1' }),
      '/auth/logout-all/': () => new Response(null, { status: 204 }),
      '/auth/logout/': () => new Response(null, { status: 204 }),
    });
    await client.login('a@b.c', 'x');
    await client.logout({ all: true });
    expect(requests.map((r) => r.url)).toEqual([
      '/api/auth/login/',
      '/api/auth/logout-all/',
      '/api/auth/logout/',
    ]);
    expect(requests[1]?.headers['authorization']).toBe('Bearer A1');
  });

  it('un 429 en el refresh no cierra la sesión', async () => {
    const { client } = makeClient({
      '/auth/login/': () => json({ access: 'OLD' }),
      '/auth/refresh/': () => json({ detail: 'x' }, 429, { 'Retry-After': '20' }),
      '/data/': () => json({ detail: 'expired' }, 401),
    });
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    await expect(client.request('/data/')).rejects.toMatchObject({
      kind: 'rateLimited',
      retryAfterSeconds: 20,
    });
    expect(client.hasSession()).toBe(true);
    expect(listener).not.toHaveBeenCalled();
  });

  // Un 403 del refresh (anti-CSRF u Origin) termina la sesión de esta pestaña: no es
  // «sin sesión» (restoreSession lanza, no devuelve false) ni «sin acceso a la empresa»
  // (`forbidden`, que solo da /me/).
  it('un 403 en el refresh (anti-CSRF) no es «sin sesión» ni «sin acceso a la empresa»', async () => {
    const { client } = makeClient({
      '/auth/refresh/': () => json({ detail: 'CSRF' }, 403),
    });
    await expect(client.restoreSession()).rejects.toMatchObject({
      kind: 'sessionExpired',
      status: 403,
    });
    expect(client.hasSession()).toBe(false);
  });
});
