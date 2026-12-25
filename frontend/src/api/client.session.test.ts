/**
 * Fin de sesión en la propia pestaña y cambio de usuario detectado en el refresh
 * (hallazgos BAJA de revisor-seguridad sobre F2).
 */
import { describe, expect, it, vi } from 'vitest';
import { createFakeFetch, json, ME_BODY, meBody } from '../test/fakeApi';
import { ApiClient, type ChannelLike, type LockManagerLike } from './client';
import { accessTokenUserId } from './contract';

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

/** Access token con la forma de SimpleJWT (la firma no se comprueba en el navegador). */
function jwt(claims: unknown): string {
  const encode = (value: unknown) =>
    btoa(JSON.stringify(value)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  return `${encode({ alg: 'HS256', typ: 'JWT' })}.${encode(claims)}.firma`;
}

function capturingChannel() {
  const posted: unknown[] = [];
  let onMessage: ((event: MessageEvent) => void) | undefined;
  const channel: ChannelLike = {
    postMessage: (message) => posted.push(message),
    addEventListener: (_type, listener) => {
      onMessage = listener;
    },
    close: () => undefined,
  };
  const receive = (data: unknown) => onMessage?.(new MessageEvent('message', { data }));
  return { channel, posted, receive };
}

const refreshCalls = (requests: { url: string }[]) =>
  requests.filter((r) => r.url === '/api/auth/refresh/');

describe('accessTokenUserId', () => {
  it('lee user_id del payload (número o texto)', () => {
    expect(accessTokenUserId(jwt({ user_id: 7, token_type: 'access' }))).toBe('7');
    expect(accessTokenUserId(jwt({ user_id: 'abc' }))).toBe('abc');
  });

  it('null si el token no tiene la forma esperada', () => {
    for (const token of ['A1', 'a..b', 'a.@@@.b', jwt({}), jwt({ user_id: 1.5 }), jwt([1])]) {
      expect(accessTokenUserId(token)).toBeNull();
    }
  });

  it('admite payloads con caracteres no ASCII (base64url y UTF-8)', () => {
    const payload = new TextEncoder().encode(JSON.stringify({ user_id: 9, name: 'Ñúñez' }));
    const encoded = btoa(String.fromCharCode(...payload))
      .replace(/\+/g, '-')
      .replace(/\//g, '_')
      .replace(/=+$/, '');
    expect(accessTokenUserId(`x.${encoded}.y`)).toBe('9');
  });
});

describe('ApiClient: logout en esta pestaña', () => {
  it('emite «ended» (loggedOut) en esta pestaña aunque falle la red', async () => {
    let online = true;
    const client = new ApiClient({
      tenant: 'alfa',
      fetch: () =>
        online ? Promise.resolve(json({ access: 'A1' })) : Promise.reject(new TypeError('offline')),
      locks: null,
      channel: null,
    });
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    online = false;
    await expect(client.logout()).resolves.toBeUndefined();
    expect(client.hasSession()).toBe(false);
    expect(listener).toHaveBeenCalledWith({ type: 'ended', reason: 'loggedOut' });
  });

  it('emite «ended» también sin token en memoria', async () => {
    const { client } = makeClient({ '/auth/logout/': () => new Response(null, { status: 204 }) });
    const listener = vi.fn();
    client.subscribe(listener);
    await client.logout();
    expect(listener).toHaveBeenCalledWith({ type: 'ended', reason: 'loggedOut' });
  });

  it('si el Web Lock falla, el logout no lanza: cierra la sesión local y avisa', async () => {
    const locks: LockManagerLike = {
      request: () => Promise.reject(new DOMException('Lock no disponible', 'AbortError')),
    };
    const { channel, posted } = capturingChannel();
    const { client } = makeClient(
      { '/auth/login/': () => json({ access: 'A1' }) },
      { locks, channel },
    );
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    await expect(client.logout()).resolves.toBeUndefined();
    expect(client.hasSession()).toBe(false);
    expect(listener).toHaveBeenCalledWith({ type: 'ended', reason: 'loggedOut' });
    expect(posted).toContainEqual({ type: 'logout' });
  });

  it('tras el logout, ningún refresh posterior llega a enviarse (hasta un nuevo login)', async () => {
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'A1' }),
      '/auth/refresh/': () => json({ access: 'R' }),
      '/auth/logout/': () => new Response(null, { status: 204 }),
      '/data/': (r) =>
        r.headers['authorization'] === 'Bearer R' ? json({ ok: true }) : json({}, 401),
    });
    await client.login('a@b.c', 'x');
    await client.logout();
    // Una petición rezagada (p. ej. de una consulta que se repite) no resucita la sesión.
    await expect(client.request('/data/')).rejects.toMatchObject({ kind: 'sessionExpired' });
    await expect(client.refresh()).rejects.toMatchObject({ kind: 'sessionExpired' });
    await expect(client.restoreSession()).resolves.toBe(false);
    expect(refreshCalls(requests)).toHaveLength(0);
    expect(client.hasSession()).toBe(false);
    // Un nuevo login vuelve a permitir el refresh.
    await client.login('a@b.c', 'x');
    await client.refresh();
    expect(refreshCalls(requests)).toHaveLength(1);
    expect(client.hasSession()).toBe(true);
  });

  it('un login en otra pestaña tras el logout vuelve a permitir recuperar la sesión', async () => {
    const { channel, receive } = capturingChannel();
    const { client, requests } = makeClient(
      {
        '/auth/login/': () => json({ access: 'A1' }),
        '/auth/refresh/': () => json({ access: 'R' }),
        '/auth/logout/': () => new Response(null, { status: 204 }),
      },
      { channel },
    );
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    await client.logout();
    receive({ type: 'login' });
    expect(listener).toHaveBeenCalledWith({ type: 'loggedInElsewhere' });
    await expect(client.restoreSession()).resolves.toBe(true);
    expect(refreshCalls(requests)).toHaveLength(1);
  });
});

describe('ApiClient: el refresh comprueba el usuario', () => {
  function withRefreshToken(refreshAccess: string) {
    return makeClient({
      '/auth/login/': () => json({ access: jwt({ user_id: 7 }) }),
      '/auth/refresh/': () => json({ access: refreshAccess }),
      '/me/': () => json(ME_BODY),
    });
  }

  it('si el access renovado es de otro usuario, avisa «userChanged»', async () => {
    const { client } = withRefreshToken(jwt({ user_id: 8 }));
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    await client.getMe(); // usuario 7
    await client.refresh();
    expect(listener).toHaveBeenCalledWith({ type: 'userChanged' });
    expect(listener).toHaveBeenCalledTimes(1);
  });

  it('un POST con 401 no se repite con el token de otro usuario traído por el refresh', async () => {
    let posts = 0;
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: jwt({ user_id: 7 }) }),
      '/auth/refresh/': () => json({ access: jwt({ user_id: 8 }) }),
      '/me/': () => json(ME_BODY),
      '/accounting/entries/': () => {
        posts += 1;
        return json({ detail: 'Token caducado.' }, 401);
      },
    });
    await client.login('a@b.c', 'x');
    await client.getMe(); // usuario 7
    await expect(
      client.request('/accounting/entries/', { method: 'POST', body: { journal: 1 } }),
    ).rejects.toMatchObject({ kind: 'sessionExpired' });
    expect(posts).toBe(1);
    expect(refreshCalls(requests)).toHaveLength(1);
    const sent = requests.filter((r) => r.url === '/api/accounting/entries/');
    expect(sent).toHaveLength(1);
    expect(sent[0]?.headers['authorization']).toBe(`Bearer ${jwt({ user_id: 7 })}`);
  });

  it('con el mismo usuario tras el refresh, el POST sí se repite', async () => {
    let posts = 0;
    const { client } = makeClient({
      '/auth/login/': () => json({ access: jwt({ user_id: 7, n: 1 }) }),
      '/auth/refresh/': () => json({ access: jwt({ user_id: 7, n: 2 }) }),
      '/me/': () => json(ME_BODY),
      '/accounting/entries/': () => {
        posts += 1;
        return posts === 1 ? json({}, 401) : json({ id: 1 }, 201);
      },
    });
    await client.login('a@b.c', 'x');
    await client.getMe();
    await expect(
      client.request('/accounting/entries/', { method: 'POST', body: {} }),
    ).resolves.toEqual({ id: 1 });
    expect(posts).toBe(2);
  });

  it('si es del mismo usuario, no avisa', async () => {
    const { client } = withRefreshToken(jwt({ user_id: 7 }));
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    await client.getMe();
    await client.refresh();
    await client.refresh();
    expect(listener).not.toHaveBeenCalled();
  });

  it('antes de cargar el usuario no hay con qué comparar: no avisa', async () => {
    const { client } = withRefreshToken(jwt({ user_id: 8 }));
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    await client.refresh();
    expect(listener).not.toHaveBeenCalled();
  });

  it('un token sin user_id legible no se toma por cambio de usuario', async () => {
    const { client } = withRefreshToken('opaco');
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    await client.getMe();
    await client.refresh();
    expect(listener).not.toHaveBeenCalled();
  });

  it('tras avisar, el siguiente getMe fija el nuevo usuario y no vuelve a avisar', async () => {
    let meId = 7;
    const { client } = makeClient({
      '/auth/login/': () => json({ access: jwt({ user_id: 7 }) }),
      '/auth/refresh/': () => json({ access: jwt({ user_id: 8 }) }),
      '/me/': () => json({ ...ME_BODY, id: meId }),
    });
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    await client.getMe();
    await client.refresh();
    expect(listener).toHaveBeenCalledWith({ type: 'userChanged' });
    listener.mockClear();
    meId = 8;
    await client.getMe();
    await client.refresh();
    expect(listener).not.toHaveBeenCalled();
  });
});

describe('ApiClient: la empresa de /me/ debe ser la de la dirección (D-111)', () => {
  it('si /me/ es de otra empresa: logout en el servidor, aviso a las pestañas y invalidSession', async () => {
    const { channel, posted } = capturingChannel();
    const { client, requests } = makeClient(
      {
        '/auth/login/': () => json({ access: 'A1' }),
        '/me/': () => json(meBody('3')),
        '/auth/logout/': () => new Response(null, { status: 204 }),
      },
      { channel },
    );
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    await expect(client.getMe()).rejects.toMatchObject({ kind: 'invalidSession' });
    expect(client.hasSession()).toBe(false);
    expect(client.companyId()).toBeNull();
    expect(requests.at(-1)?.url).toBe('/api/auth/logout/');
    expect(posted).toContainEqual({ type: 'logout' });
    expect(listener).toHaveBeenCalledWith({ type: 'ended', reason: 'invalidSession' });
    // Ninguna petición rezagada la recupera con la misma cookie.
    await expect(client.restoreSession()).resolves.toBe(false);
    expect(refreshCalls(requests)).toHaveLength(0);
  });

  it('403 de /me/ (sin acceso a la empresa): forbidden, sin refresh ni cierre de sesión', async () => {
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'A1' }),
      '/me/': () => json({ detail: 'No tienes acceso a esta empresa.' }, 403),
    });
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    await expect(client.getMe()).rejects.toMatchObject({ kind: 'forbidden', status: 403 });
    expect(refreshCalls(requests)).toHaveLength(0);
    expect(requests.filter((r) => r.url === '/api/me/')).toHaveLength(1);
    expect(client.hasSession()).toBe(true);
    expect(client.companyId()).toBeNull();
    expect(listener).not.toHaveBeenCalled();
  });

  it('401 de un token de otra dirección: un solo refresh; si también da 401, fin de sesión una vez', async () => {
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'A1' }),
      '/auth/refresh/': () => json({ detail: 'Token no válido o caducado.' }, 401),
      '/data/': () => json({ detail: 'Token no válido o caducado.' }, 401),
    });
    const listener = vi.fn();
    client.subscribe(listener);
    await client.login('a@b.c', 'x');
    await expect(client.request('/data/')).rejects.toMatchObject({ kind: 'sessionExpired' });
    expect(refreshCalls(requests)).toHaveLength(1);
    expect(listener).toHaveBeenCalledExactlyOnceWith({ type: 'ended', reason: 'sessionExpired' });
  });
});

describe('escrituras sin usuario de la sesión cargado', () => {
  it('una escritura antes de getMe() o tras cerrar sesión no se envía (sessionExpired)', async () => {
    const { client, requests } = makeClient({
      '/auth/login/': () => json({ access: 'A1' }),
      '/auth/logout/': () => new Response(null, { status: 204 }),
      '/me/': () => json(ME_BODY),
      '/data/': () => json({ ok: true }, 201),
    });
    await client.login('a@b.c', 'x');
    const write = () => client.request('/data/', { method: 'POST', body: { a: 1 } });
    await expect(write()).rejects.toMatchObject({ kind: 'sessionExpired' });
    // Una lectura sí puede hacerse (la usa la propia carga de la sesión).
    await expect(client.request('/data/')).resolves.toEqual({ ok: true });
    await client.getMe();
    await expect(write()).resolves.toEqual({ ok: true });
    await client.logout();
    await expect(write()).rejects.toMatchObject({ kind: 'sessionExpired' });
    const posts = requests.filter((r) => r.url === '/api/data/' && r.method === 'POST');
    expect(posts).toHaveLength(1);
  });
});
