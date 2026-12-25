/**
 * Casos límite del cliente de la API: refresh concurrente entre pestañas (Web Locks),
 * respuestas 401/403/429/5xx, contrato roto en el refresh y carreras con el logout.
 */
import { describe, expect, it, vi } from 'vitest';
import { createFakeFetch, json } from '../test/fakeApi';
import { ApiClient, type ChannelLike, type LockManagerLike } from './client';
import { ContractError } from './contract';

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

/** Web Locks falso compartido por varias "pestañas": exclusivo y en orden de llegada. */
function sharedLocks(): LockManagerLike & { held: number; max: number } {
  let tail: Promise<unknown> = Promise.resolve();
  const state = {
    held: 0,
    max: 0,
    request<T>(_name: string, callback: () => Promise<T>): Promise<T> {
      const run = tail.then(async () => {
        state.held += 1;
        state.max = Math.max(state.max, state.held);
        try {
          return await callback();
        } finally {
          state.held -= 1;
        }
      });
      tail = run.catch(() => undefined);
      return run;
    },
  };
  return state;
}

const refreshCalls = (requests: { url: string }[]) =>
  requests.filter((r) => r.url === '/api/auth/refresh/');

describe('ApiClient: refresh entre pestañas', () => {
  it('dos pestañas nunca tienen un refresh en vuelo a la vez (Web Lock)', async () => {
    const locks = sharedLocks();
    const gateA = deferred<Response>();
    const tabA = makeClient({ '/auth/refresh/': () => gateA.promise }, { locks });
    const tabB = makeClient({ '/auth/refresh/': () => json({ access: 'B' }) }, { locks });

    const a = tabA.client.refresh();
    const b = tabB.client.refresh();
    await vi.waitFor(() => expect(refreshCalls(tabA.requests)).toHaveLength(1));
    expect(refreshCalls(tabB.requests)).toHaveLength(0); // espera al lock

    gateA.resolve(json({ access: 'A' }));
    await expect(a).resolves.toBe('A');
    await expect(b).resolves.toBe('B');
    expect(refreshCalls(tabB.requests)).toHaveLength(1);
    expect(locks.max).toBe(1);
  });

  it('si el refresh de una pestaña falla, la otra obtiene igualmente el lock', async () => {
    const locks = sharedLocks();
    const tabA = makeClient(
      { '/auth/refresh/': () => Promise.reject(new TypeError('offline')) },
      { locks },
    );
    const tabB = makeClient({ '/auth/refresh/': () => json({ access: 'B' }) }, { locks });
    await expect(tabA.client.refresh()).rejects.toMatchObject({ kind: 'network' });
    await expect(tabB.client.refresh()).resolves.toBe('B');
  });

  it('tras un refresh fallido por red, el siguiente vuelve a intentarlo', async () => {
    let online = false;
    const { client, requests } = makeClient({
      '/auth/refresh/': () =>
        online ? json({ access: 'R' }) : Promise.reject(new TypeError('offline')),
    });
    await expect(client.refresh()).rejects.toMatchObject({ kind: 'network' });
    online = true;
    await expect(client.refresh()).resolves.toBe('R');
    expect(refreshCalls(requests)).toHaveLength(2);
  });

  it('peticiones simultáneas sin access comparten un solo refresh', async () => {
    const gate = deferred<Response>();
    const { client, requests } = makeClient({
      '/auth/refresh/': () => gate.promise,
      '/data/': () => json({ ok: true }),
    });
    const pending = [client.request('/data/'), client.request('/data/'), client.getMe()];
    await vi.waitFor(() => expect(refreshCalls(requests)).toHaveLength(1));
    gate.resolve(json({ access: 'R' }));
    await Promise.allSettled(pending);
    expect(refreshCalls(requests)).toHaveLength(1);
  });
});

describe('ApiClient: respuestas de error', () => {
  it('401 persistente tras renovar: un solo refresh, sesión cerrada, sin bucle', async () => {
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'OLD' }),
      '/auth/refresh/': () => json({ access: 'NEW' }),
      '/data/': () => json({ detail: 'no' }, 401),
    });
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    await expect(client.request('/data/')).rejects.toMatchObject({ kind: 'sessionExpired' });
    expect(refreshCalls(requests)).toHaveLength(1);
    expect(requests.filter((r) => r.url === '/api/data/')).toHaveLength(2);
    expect(client.hasSession()).toBe(false);
    expect(listener).toHaveBeenCalledTimes(1);
  });

  it('403 en una petición de negocio no renueva ni cierra la sesión', async () => {
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'A' }),
      '/data/': () => json({ detail: 'Sin permiso' }, 403),
    });
    await client.login('a@b.c', 'x');
    await expect(client.request('/data/')).rejects.toMatchObject({ kind: 'forbidden' });
    expect(refreshCalls(requests)).toHaveLength(0);
    expect(client.hasSession()).toBe(true);
  });

  it('429 en una petición de negocio informa de Retry-After y no renueva', async () => {
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'A' }),
      '/data/': () => json({ detail: 'x' }, 429, { 'Retry-After': '9' }),
    });
    await client.login('a@b.c', 'x');
    await expect(client.request('/data/')).rejects.toMatchObject({
      kind: 'rateLimited',
      retryAfterSeconds: 9,
    });
    expect(refreshCalls(requests)).toHaveLength(0);
  });

  it('500 en el refresh no cierra la sesión', async () => {
    const { client } = makeClient({
      '/auth/login/': () => json({ access: 'A' }),
      '/auth/refresh/': () => new Response('error', { status: 500 }),
      '/data/': () => json({ detail: 'x' }, 401),
    });
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    await expect(client.request('/data/')).rejects.toMatchObject({ kind: 'server' });
    expect(listener).not.toHaveBeenCalled();
  });

  it('un refresh 200 sin access es un error de contrato, no una sesión válida', async () => {
    const { client } = makeClient({ '/auth/refresh/': () => json({ refresh: 'R' }) });
    await expect(client.refresh()).rejects.toBeInstanceOf(ContractError);
    expect(client.hasSession()).toBe(false);
  });

  it('un refresh 200 con cuerpo no JSON es un error de contrato', async () => {
    const { client } = makeClient({
      '/auth/refresh/': () => new Response('<html>', { status: 200 }),
    });
    await expect(client.refresh()).rejects.toBeInstanceOf(ContractError);
  });

  it('una petición abortada propaga AbortError, no "network"', async () => {
    const controller = new AbortController();
    const client = new ApiClient({
      tenant: 'alfa',
      fetch: (input) =>
        input === '/api/auth/login/'
          ? Promise.resolve(json({ access: 'A' }))
          : Promise.reject(new DOMException('aborted', 'AbortError')),
      locks: null,
      channel: null,
    });
    await client.login('a@b.c', 'x');
    controller.abort();
    await expect(client.request('/data/', { signal: controller.signal })).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
});

describe('ApiClient: logout', () => {
  it('logout-all con el access caducado renueva, revoca y borra la cookie', async () => {
    let revoked = false;
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'OLD' }),
      '/auth/refresh/': () => json({ access: 'NEW' }),
      '/auth/logout-all/': (r) => {
        if (r.headers['authorization'] !== 'Bearer NEW') return json({ detail: 'x' }, 401);
        revoked = true;
        return new Response(null, { status: 204 });
      },
      '/auth/logout/': () => new Response(null, { status: 204 }),
    });
    await client.login('a@b.c', 'x');
    await client.logout({ all: true });
    expect(revoked).toBe(true);
    expect(requests.at(-1)?.url).toBe('/api/auth/logout/');
    expect(client.hasSession()).toBe(false);
  });

  it('el logout se envía aunque falle logout-all', async () => {
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'A' }),
      '/auth/logout-all/': () => new Response('x', { status: 500 }),
      '/auth/logout/': () => new Response(null, { status: 204 }),
    });
    await client.login('a@b.c', 'x');
    await client.logout({ all: true });
    expect(requests.at(-1)?.url).toBe('/api/auth/logout/');
    expect(client.hasSession()).toBe(false);
  });

  it('un refresh que termina después del logout no resucita la sesión', async () => {
    const gate = deferred<Response>();
    const { client, requests } = makeClient({
      '/auth/refresh/': () => gate.promise,
      '/auth/logout/': () => new Response(null, { status: 204 }),
    });
    const pending = client.refresh();
    const loggingOut = client.logout();
    expect(client.hasSession()).toBe(false); // el estado local se limpia en el acto
    await new Promise((r) => setTimeout(r, 0));
    // El logout espera al refresh: debe enviar la cookie que este haya rotado.
    expect(requests.map((r) => r.url)).toEqual(['/api/auth/refresh/']);
    gate.resolve(json({ access: 'TARDE' }));
    await expect(pending).rejects.toMatchObject({ kind: 'sessionExpired' });
    await loggingOut;
    expect(client.hasSession()).toBe(false);
    expect(requests.map((r) => r.url)).toEqual(['/api/auth/refresh/', '/api/auth/logout/']);
  });

  it('el logout espera al Web Lock del refresh de otra pestaña', async () => {
    const locks = sharedLocks();
    const gateB = deferred<Response>();
    const tabA = makeClient(
      {
        '/auth/login/': () => json({ access: 'A' }),
        '/auth/logout/': () => new Response(null, { status: 204 }),
      },
      { locks },
    );
    const tabB = makeClient({ '/auth/refresh/': () => gateB.promise }, { locks });
    await tabA.client.login('a@b.c', 'x');
    const refreshB = tabB.client.refresh();
    await vi.waitFor(() => expect(refreshCalls(tabB.requests)).toHaveLength(1));
    const loggingOut = tabA.client.logout();
    await new Promise((r) => setTimeout(r, 0));
    expect(tabA.requests.map((r) => r.url)).not.toContain('/api/auth/logout/');
    gateB.resolve(json({ access: 'B' }));
    await refreshB;
    await loggingOut;
    expect(tabA.requests.at(-1)?.url).toBe('/api/auth/logout/');
    expect(locks.max).toBe(1);
  });

  it('un refresh en cola tras el logout no llega a enviarse', async () => {
    const locks = sharedLocks();
    const gate = deferred<undefined>();
    // Otra pestaña retiene el lock hasta que se abra la puerta.
    const holder = locks.request('x', () => gate.promise);
    const { client, requests } = makeClient(
      {
        '/auth/refresh/': () => json({ access: 'R' }),
        '/auth/logout/': () => new Response(null, { status: 204 }),
      },
      { locks },
    );
    const pending = client.refresh();
    const loggingOut = client.logout();
    gate.resolve(undefined);
    await holder;
    await expect(pending).rejects.toMatchObject({ kind: 'sessionExpired' });
    await loggingOut;
    expect(refreshCalls(requests)).toHaveLength(0);
    expect(client.hasSession()).toBe(false);
  });

  it('un logout en otra pestaña durante un refresh descarta el token recibido', async () => {
    let onMessage: ((event: MessageEvent) => void) | undefined;
    const channel: ChannelLike = {
      postMessage: () => undefined,
      addEventListener: (_type, listener) => {
        onMessage = listener;
      },
      close: () => undefined,
    };
    const gate = deferred<Response>();
    const { client } = makeClient(
      { '/auth/login/': () => json({ access: 'A' }), '/auth/refresh/': () => gate.promise },
      { channel },
    );
    await client.login('a@b.c', 'x');
    const pending = client.refresh();
    onMessage?.(new MessageEvent('message', { data: { type: 'logout' } }));
    gate.resolve(json({ access: 'TARDE' }));
    await expect(pending).rejects.toMatchObject({ kind: 'sessionExpired' });
    expect(client.hasSession()).toBe(false);
  });

  it('logout-all sin access en memoria renueva bajo el lock y revoca', async () => {
    const { client, requests } = makeClient({
      '/auth/refresh/': () => json({ access: 'NEW' }),
      '/auth/logout-all/': (r) =>
        r.headers['authorization'] === 'Bearer NEW'
          ? new Response(null, { status: 204 })
          : json({ detail: 'x' }, 401),
      '/auth/logout/': () => new Response(null, { status: 204 }),
    });
    await client.logout({ all: true });
    expect(requests.map((r) => r.url)).toEqual([
      '/api/auth/refresh/',
      '/api/auth/logout-all/',
      '/api/auth/logout/',
    ]);
    expect(client.hasSession()).toBe(false);
  });

  it('mensajes extraños del canal entre pestañas se ignoran', async () => {
    let onMessage: ((event: MessageEvent) => void) | undefined;
    const channel: ChannelLike = {
      postMessage: () => undefined,
      addEventListener: (_type, listener) => {
        onMessage = listener;
      },
      close: () => undefined,
    };
    const { client } = makeClient({ '/auth/login/': () => json({ access: 'A' }) }, { channel });
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    for (const data of [null, 'logout', 42, {}, { type: 'LOGOUT' }, { type: 'login' }]) {
      onMessage?.(new MessageEvent('message', { data }));
    }
    expect(client.hasSession()).toBe(true);
    expect(listener).not.toHaveBeenCalled();
  });
});

describe('ApiClient: sesión caducada entre pestañas', () => {
  function recordingChannel() {
    const posted: unknown[] = [];
    let onMessage: ((event: MessageEvent) => void) | undefined;
    const channel: ChannelLike = {
      postMessage: (message) => posted.push(message),
      addEventListener: (_type, listener) => {
        onMessage = listener;
      },
      close: () => undefined,
    };
    return {
      channel,
      posted,
      deliver: (data: unknown) => onMessage?.(new MessageEvent('message', { data })),
    };
  }

  it('un 401 en el refresh avisa a las demás pestañas', async () => {
    const { channel, posted } = recordingChannel();
    const { client } = makeClient(
      {
        '/auth/login/': () => json({ access: 'A' }),
        '/auth/refresh/': () => json({ detail: 'x' }, 401),
        '/data/': () => json({ detail: 'x' }, 401),
      },
      { channel },
    );
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    posted.length = 0;
    await expect(client.request('/data/')).rejects.toMatchObject({ kind: 'sessionExpired' });
    expect(posted).toEqual([{ type: 'logout' }]);
    expect(listener).toHaveBeenCalledWith({ type: 'ended', reason: 'sessionExpired' });
  });

  it('la otra pestaña recibe el aviso, termina su sesión y no lo reenvía', async () => {
    const { channel, posted, deliver } = recordingChannel();
    const { client } = makeClient({ '/auth/login/': () => json({ access: 'A' }) }, { channel });
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    posted.length = 0;
    deliver({ type: 'logout' });
    expect(client.hasSession()).toBe(false);
    expect(listener).toHaveBeenCalledWith({ type: 'ended', reason: 'loggedOutElsewhere' });
    expect(posted).toEqual([]);
  });

  it('una pestaña recién abierta sin sesión no cierra la de las demás', async () => {
    const { channel, posted } = recordingChannel();
    const { client } = makeClient(
      { '/auth/refresh/': () => json({ detail: 'x' }, 401) },
      { channel },
    );
    await expect(client.restoreSession()).resolves.toBe(false);
    expect(posted).toEqual([]);
  });
});
