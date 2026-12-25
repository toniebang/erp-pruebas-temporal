/**
 * Pruebas adversariales de la sesión por dirección de empresa (D-111, D-114):
 * respuestas raras de /api/me/, cadenas de 401/403 (contando peticiones: nada se repite
 * sin fin), 401 durante una escritura, varias pestañas, mensaje único del login y
 * ausencia de X-Company en el código de producción.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';
import { ApiClient, type ChannelLike } from '../api/client';
import { AppRoutes } from '../app/AppRoutes';
import { ServicesProvider } from '../app/services';
import type { Services } from '../app/servicesContext';
import { bindQueryClient, createQueryClient } from '../data/queryClient';
import { queryKeys } from '../data/queryKeys';
import { FakeAccounting, fiscalYear, sampleChart } from '../test/fakeAccounting';
import {
  createFakeFetch,
  defined,
  json,
  ME_BODY,
  meBody,
  type RecordedRequest,
  TEST_BASE_DOMAIN,
} from '../test/fakeApi';
import { renderApp } from '../test/renderApp';
import { AuthProvider } from './AuthProvider';

type Route = (r: RecordedRequest) => Response | Promise<Response>;

const noSession = () =>
  json({ detail: 'Token no válido o caducado.', code: 'token_not_valid' }, 401);
const forbidden = () => json({ detail: 'No tienes acceso a esta empresa.' }, 403);
const noContent = () => new Response(null, { status: 204 });
const byUrl = (requests: RecordedRequest[], url: string) => requests.filter((r) => r.url === url);
const refreshes = (requests: RecordedRequest[]) => byUrl(requests, '/api/auth/refresh/');
const meCalls = (requests: RecordedRequest[]) => byUrl(requests, '/api/me/');
const logouts = (requests: RecordedRequest[]) => byUrl(requests, '/api/auth/logout/');
const dataCalls = (requests: RecordedRequest[]) =>
  requests.filter((r) => r.url.startsWith('/api/accounting/') || r.url.startsWith('/api/parties/'));

async function wait(ms = 100) {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, ms));
  });
}

/** Espera y comprueba que no sale ninguna petición más (sin bucles). */
async function expectQuiet(requests: RecordedRequest[]) {
  await wait(200);
  const total = requests.length;
  await wait(400);
  expect(requests.map((r) => r.url).slice(total)).toEqual([]);
}

function accounting() {
  return new FakeAccounting({
    accounts: { '1': sampleChart() },
    fiscalYears: { '1': [fiscalYear(1, '2026-01-01', '2026-12-31')] },
  });
}

function backend(extra: Record<string, Route> = {}): Record<string, Route> {
  return {
    '/auth/refresh/': () => json({ access: 'R1' }),
    '/me/': () => json(ME_BODY),
    '/auth/logout/': noContent,
    ...accounting().routes(),
    ...extra,
  };
}

const raw = (body: string, status = 200) =>
  new Response(body, { status, headers: { 'Content-Type': 'text/html' } });

function withCompany(patch: Record<string, unknown>) {
  return { ...ME_BODY, company: { ...ME_BODY.company, ...patch } };
}

function withoutCompanyField(field: string) {
  const company = Object.fromEntries(
    Object.entries(ME_BODY.company).filter(([key]) => key !== field),
  );
  return { ...ME_BODY, company };
}

// ---------------------------------------------------------------------------------------

const BAD_ME: [string, () => Response][] = [
  [
    'subdominio en mayúsculas («ALFA» en alfa.localhost)',
    () => json(withCompany({ subdomain: 'ALFA' })),
  ],
  ['subdominio con el dominio base', () => json(withCompany({ subdomain: 'alfa.localhost' }))],
  ['subdominio con espacios', () => json(withCompany({ subdomain: ' alfa ' }))],
  ['subdominio ausente', () => json(withoutCompanyField('subdomain'))],
  ['subdominio null', () => json(withCompany({ subdomain: null }))],
  ['subdominio vacío', () => json(withCompany({ subdomain: '' }))],
  ['subdominio reservado (www)', () => json(withCompany({ subdomain: 'www' }))],
  ['empresa {} sin campos', () => json({ ...ME_BODY, company: {} })],
  ['empresa null', () => json({ ...ME_BODY, company: null })],
  ['empresa como lista (contrato antiguo)', () => json({ ...ME_BODY, company: [ME_BODY.company] })],
  ['sin nombre de empresa', () => json(withoutCompanyField('name'))],
  ['sin id de empresa', () => json(withoutCompanyField('id'))],
  ['rol desconocido (owner)', () => json({ ...ME_BODY, role: 'owner' })],
  ['rol en mayúsculas (ADMIN)', () => json({ ...ME_BODY, role: 'ADMIN' })],
  ['rol ausente', () => json({ ...ME_BODY, role: undefined })],
  ['moneda EURO', () => json(withCompany({ base_currency: 'EURO' }))],
  ['moneda en minúsculas (xaf)', () => json(withCompany({ base_currency: 'xaf' }))],
  ['moneda número', () => json(withCompany({ base_currency: 950 }))],
  ['cuerpo HTML con 200', () => raw('<html><body>Alfa SA</body></html>')],
  ['cuerpo vacío con 200', () => raw('')],
  ['cuerpo JSON lista', () => json([ME_BODY])],
  ['cuerpo JSON null', () => json(null)],
  ['otra empresa (gamma) y además rol desconocido', () => json({ ...meBody('3'), role: 'owner' })],
  [
    'otra empresa (gamma) y además moneda inválida',
    () => json({ ...meBody('3'), company: { ...meBody('3').company, base_currency: 'X' } }),
  ],
];

describe('/api/me/ raro al recuperar la sesión: sin entrar, sin datos y sin bucle', () => {
  it.each(BAD_ME)('%s', async (_, me) => {
    const { requests } = renderApp(backend({ '/me/': me }), '/chart-of-accounts');
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
    expect(screen.queryByText(/Alfa SA|Gamma SL/)).not.toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    // Un aviso, nunca el detalle técnico.
    expect(screen.getByRole('status')).not.toHaveTextContent(/Campo|Contract|undefined|null/);
    await expectQuiet(requests);
    expect(dataCalls(requests)).toHaveLength(0);
    expect(meCalls(requests)).toHaveLength(1);
    expect(refreshes(requests)).toHaveLength(1);
  });

  it.each(BAD_ME)(
    'tras iniciar sesión, %s: error en el formulario, sin entrar ni bucle',
    async (_, me) => {
      const { requests } = renderApp({
        '/auth/refresh/': noSession,
        '/auth/login/': () => json({ access: 'A1' }),
        '/me/': me,
        '/auth/logout/': noContent,
        ...accounting().routes(),
      });
      await screen.findByRole('heading', { name: 'Acceder' });
      const user = userEvent.setup();
      fireEvent.change(screen.getByLabelText('Correo electrónico'), {
        target: { value: 'ana@example.com' },
      });
      fireEvent.change(screen.getByLabelText('Contraseña'), { target: { value: 'buena' } });
      await user.click(screen.getByRole('button', { name: 'Acceder' }));
      expect(await screen.findByRole('alert')).toBeInTheDocument();
      expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
      expect(screen.queryByText(/Alfa SA|Gamma SL/)).not.toBeInTheDocument();
      await expectQuiet(requests);
      expect(dataCalls(requests)).toHaveLength(0);
      expect(meCalls(requests)).toHaveLength(1);
    },
  );

  // Corregido (antes DEFECTO BAJA, `it.fails`): parseMe compara primero el subdominio y
  // cualquier valor distinto del de la dirección es TenantMismatchError → logout.
  it.each(
    BAD_ME.filter(([name]) => /subdominio|otra empresa|empresa \{\}|empresa null/.test(name)),
  )(
    '%s: la sesión se descarta como con otra empresa (logout e «invalidSession»)',
    async (_, me) => {
      const { requests, services } = renderApp(backend({ '/me/': me }), '/chart-of-accounts');
      await screen.findByRole('heading', { name: 'Acceder' });
      await waitFor(() => expect(logouts(requests)).toHaveLength(1), { timeout: 500 });
      expect(services.client.hasSession()).toBe(false);
      expect(screen.getByRole('status')).toHaveTextContent(
        'La sesión no corresponde a la dirección de esta empresa',
      );
    },
  );
});

// ---------------------------------------------------------------------------------------

describe('Cadenas de 401/403: ninguna repetición sin fin', () => {
  it('los datos dan 401 y el refresh falla con 500 una y otra vez: peticiones acotadas', async () => {
    let broken = false;
    const routes = backend();
    const accounts = routes['/accounting/accounts/'];
    const years = routes['/accounting/fiscal-years/'];
    if (!accounts || !years) throw new Error('rutas');
    const { requests, services } = renderApp(
      {
        ...routes,
        '/auth/refresh/': () => (broken ? json({ detail: 'Error' }, 500) : json({ access: 'R1' })),
        '/accounting/accounts/': (r) => (broken ? noSession() : accounts(r)),
        '/accounting/fiscal-years/': (r) => (broken ? noSession() : years(r)),
      },
      '/chart-of-accounts',
    );
    await screen.findByRole('table', { name: 'Cuentas del plan' });
    broken = true;
    const before = requests.length;
    act(() => {
      void services.queryClient.invalidateQueries({ queryKey: queryKeys.company('1') });
    });
    await expectQuiet(requests);
    // Cada consulta activa: su 401 y un refresh (compartido). Nada más.
    expect(requests.length - before).toBeLessThanOrEqual(6);
  });

  it('401 en /me/ y refresh que da 401 al recuperar: un refresh extra y al login', async () => {
    let calls = 0;
    const { requests } = renderApp(
      backend({
        '/auth/refresh/': () => (calls++ === 0 ? json({ access: 'R1' }) : noSession()),
        '/me/': noSession,
      }),
      '/chart-of-accounts',
    );
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    await expectQuiet(requests);
    expect(refreshes(requests)).toHaveLength(2);
    expect(meCalls(requests)).toHaveLength(1);
  });

  // Corregido (antes DEFECTO BAJA, `it.fails`): el 403 del refresh salía como `forbidden`
  // y se mostraba «No tienes acceso a esta empresa». Ahora termina la sesión → login.
  it('401 en /me/ y refresh con 403 (anti-CSRF): no se dice «No tienes acceso a esta empresa»', async () => {
    let calls = 0;
    const { requests } = renderApp(
      backend({
        '/auth/refresh/': () =>
          calls++ === 0 ? json({ access: 'R1' }) : json({ detail: 'CSRF Failed' }, 403),
        '/me/': noSession,
      }),
      '/chart-of-accounts',
    );
    await waitFor(() => expect(refreshes(requests)).toHaveLength(2));
    await wait();
    expect(
      screen.queryByRole('heading', { name: 'No tienes acceso a esta empresa' }),
    ).not.toBeInTheDocument();
  });

  it('401 en /me/ y refresh con 403: al menos sin bucle', async () => {
    let calls = 0;
    const { requests } = renderApp(
      backend({
        '/auth/refresh/': () =>
          calls++ === 0 ? json({ access: 'R1' }) : json({ detail: 'CSRF Failed' }, 403),
        '/me/': noSession,
      }),
      '/chart-of-accounts',
    );
    await waitFor(() => expect(refreshes(requests)).toHaveLength(2));
    await expectQuiet(requests);
    expect(meCalls(requests)).toHaveLength(1);
    expect(dataCalls(requests)).toHaveLength(0);
  });

  it('403 de /me/: ni el foco, ni volver a la pestaña, ni recuperar la red lo repiten', async () => {
    const { requests } = renderApp(backend({ '/me/': forbidden }), '/chart-of-accounts');
    await screen.findByRole('heading', { name: 'No tienes acceso a esta empresa' });
    act(() => {
      window.dispatchEvent(new Event('focus'));
      window.dispatchEvent(new Event('online'));
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await expectQuiet(requests);
    expect(meCalls(requests)).toHaveLength(1);
    expect(refreshes(requests)).toHaveLength(1);
    expect(dataCalls(requests)).toHaveLength(0);
  });

  it('403 en datos y luego en /me/ con la app abierta: /me/ una sola vez más y sin datos', async () => {
    let lost = false;
    const routes = backend();
    const accounts = routes['/accounting/accounts/'];
    const years = routes['/accounting/fiscal-years/'];
    if (!accounts || !years) throw new Error('rutas');
    const { requests, services } = renderApp(
      {
        ...routes,
        '/me/': () => (lost ? forbidden() : json(ME_BODY)),
        '/accounting/accounts/': (r) => (lost ? forbidden() : accounts(r)),
        '/accounting/fiscal-years/': (r) => (lost ? forbidden() : years(r)),
      },
      '/chart-of-accounts',
    );
    await screen.findByRole('table', { name: 'Cuentas del plan' });
    lost = true;
    act(() => {
      void services.queryClient.invalidateQueries({ queryKey: queryKeys.company('1') });
    });
    await screen.findByRole('heading', { name: 'No tienes acceso a esta empresa' });
    await expectQuiet(requests);
    expect(meCalls(requests)).toHaveLength(2);
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(services.queryClient.getQueryCache().getAll()).toHaveLength(0);
  });
});

describe('401 durante una escritura', () => {
  async function createAccount() {
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Crear cuenta' }));
    await user.type(dialog.getByLabelText('Código'), '4111');
    await user.type(dialog.getByLabelText('Nombre'), 'Clientes nacionales');
    await user.click(dialog.getByRole('button', { name: 'Crear cuenta' }));
  }
  const posts = (requests: RecordedRequest[]) =>
    requests.filter((r) => r.method === 'POST' && r.url.startsWith('/api/accounting/'));

  it('POST con 401 y refresh con 401: el alta se envía una vez y se va al login sin bucle', async () => {
    let revoked = false;
    const { requests } = renderApp(
      backend({
        '/auth/refresh/': () => (revoked ? noSession() : json({ access: 'R1' })),
        '/accounting/accounts/': (r) =>
          r.method === 'POST'
            ? noSession()
            : defined(accounting().routes()['/accounting/accounts/'])(r),
      }),
      '/chart-of-accounts',
    );
    await screen.findByRole('table', { name: 'Cuentas del plan' });
    revoked = true;
    await createAccount();
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Tu sesión ha caducado.');
    await expectQuiet(requests);
    expect(posts(requests)).toHaveLength(1);
    expect(refreshes(requests)).toHaveLength(2);
  });

  it('POST con 401 aunque el refresh funcione: se repite una sola vez y se cierra la sesión', async () => {
    const { requests } = renderApp(
      backend({
        '/accounting/accounts/': (r) =>
          r.method === 'POST'
            ? noSession()
            : defined(accounting().routes()['/accounting/accounts/'])(r),
      }),
      '/chart-of-accounts',
    );
    await screen.findByRole('table', { name: 'Cuentas del plan' });
    await createAccount();
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    await expectQuiet(requests);
    expect(posts(requests)).toHaveLength(2);
    expect(refreshes(requests)).toHaveLength(2);
  });
});

describe('Peticiones simultáneas con 401: un solo refresh', () => {
  it('cinco peticiones a la vez con el token caducado comparten un refresh', async () => {
    let token = 'A1';
    const fake = createFakeFetch({
      '/auth/login/': () => json({ access: 'A1' }),
      '/auth/refresh/': async () => {
        await new Promise((resolve) => setTimeout(resolve, 20));
        token = 'A2';
        return json({ access: 'A2' });
      },
      '/data/': (r) =>
        r.headers['authorization'] === `Bearer ${token}` && token === 'A2'
          ? json({ ok: true })
          : noSession(),
    });
    const client = new ApiClient({ tenant: 'alfa', fetch: fake.fetch, locks: null, channel: null });
    await client.login('a@b.c', 'x');
    await Promise.all(Array.from({ length: 5 }, () => client.request('/data/')));
    expect(refreshes(fake.requests)).toHaveLength(1);
    expect(byUrl(fake.requests, '/api/data/')).toHaveLength(10);
  });
});

// ---------------------------------------------------------------------------------------
// Varias pestañas de la misma empresa (mismo origen: comparten cookie y BroadcastChannel).

function channelBus() {
  const members: { listener?: (event: MessageEvent) => void }[] = [];
  let messages = 0;
  const join = (): ChannelLike => {
    const me: { listener?: (event: MessageEvent) => void } = {};
    members.push(me);
    return {
      postMessage: (data) => {
        messages += 1;
        for (const other of members) {
          if (other !== me)
            setTimeout(() => other.listener?.(new MessageEvent('message', { data })), 0);
        }
      },
      addEventListener: (_type, listener) => {
        me.listener = listener;
      },
      close: () => undefined,
    };
  };
  return { join, messages: () => messages };
}

function renderTab(routes: Record<string, Route>, channel: ChannelLike, initialPath = '/') {
  const fake = createFakeFetch(routes, { host: 'alfa.localhost:5173' });
  const client = new ApiClient({ tenant: 'alfa', fetch: fake.fetch, locks: null, channel });
  const queryClient = createQueryClient({ retry: false });
  bindQueryClient(queryClient, client);
  const services: Services = { client, queryClient, tenant: 'alfa', baseDomain: TEST_BASE_DOMAIN };
  const container = document.createElement('div');
  document.body.appendChild(container);
  render(
    <ServicesProvider services={services}>
      <AuthProvider>
        <MemoryRouter initialEntries={[initialPath]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>
    </ServicesProvider>,
    { container },
  );
  return { view: within(container), requests: fake.requests, services };
}

describe('Varias pestañas', () => {
  it('cerrar sesión en una cierra la otra, sin que la otra intente renovar', async () => {
    const bus = channelBus();
    const cookie = { valid: true };
    const routes = () =>
      backend({
        '/auth/refresh/': () => (cookie.valid ? json({ access: 'R1' }) : noSession()),
        '/auth/logout/': () => {
          cookie.valid = false;
          return noContent();
        },
      });
    const a = renderTab(routes(), bus.join(), '/chart-of-accounts');
    const b = renderTab(routes(), bus.join(), '/chart-of-accounts');
    await a.view.findByRole('table', { name: 'Cuentas del plan' });
    await b.view.findByRole('table', { name: 'Cuentas del plan' });

    await userEvent.setup().click(a.view.getByRole('button', { name: 'Cerrar sesión' }));
    await userEvent.setup().click(a.view.getByRole('button', { name: 'Sí, cerrar sesión' }));
    expect(await b.view.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    expect(b.view.getByRole('status')).toHaveTextContent(
      'Se ha cerrado la sesión desde otra pestaña.',
    );
    const bRefreshes = refreshes(b.requests).length;
    await expectQuiet([...a.requests, ...b.requests]);
    expect(refreshes(b.requests)).toHaveLength(bRefreshes);
    expect(b.services.queryClient.getQueryCache().getAll()).toHaveLength(0);
  });

  it('login en una con /me/ de otra empresa: las dos acaban sin sesión y sin ping-pong', async () => {
    const bus = channelBus();
    const cookie = { valid: false };
    const routes = () => ({
      '/auth/refresh/': () => (cookie.valid ? json({ access: 'R1' }) : noSession()),
      '/auth/login/': () => {
        cookie.valid = true;
        return json({ access: 'A1' });
      },
      '/me/': () => json(meBody('3')),
      '/auth/logout/': () => {
        cookie.valid = false;
        return noContent();
      },
    });
    const a = renderTab(routes(), bus.join());
    const b = renderTab(routes(), bus.join());
    await a.view.findByRole('heading', { name: 'Acceder' });
    await b.view.findByRole('heading', { name: 'Acceder' });

    const user = userEvent.setup();
    await user.type(a.view.getByLabelText('Correo electrónico'), 'ana@example.com');
    await user.type(a.view.getByLabelText('Contraseña'), 'buena');
    await user.click(a.view.getByRole('button', { name: 'Acceder' }));
    expect(await a.view.findByRole('alert')).toHaveTextContent(
      'La sesión no corresponde a la dirección de esta empresa',
    );
    const all = () => [...a.requests, ...b.requests];
    await expectQuiet(all());
    expect(a.services.client.hasSession()).toBe(false);
    expect(b.services.client.hasSession()).toBe(false);
    expect(b.view.queryByText('Gamma SL')).not.toBeInTheDocument();
    expect(meCalls(all()).length).toBeLessThanOrEqual(2);
    expect(bus.messages()).toBeLessThanOrEqual(4);
  });

  it('login en una sin acceso (403 en /me/): las dos «No tienes acceso», /me/ una vez por pestaña', async () => {
    const bus = channelBus();
    const cookie = { valid: false };
    const routes = () => ({
      '/auth/refresh/': () => (cookie.valid ? json({ access: 'R1' }) : noSession()),
      '/auth/login/': () => {
        cookie.valid = true;
        return json({ access: 'A1' });
      },
      '/me/': forbidden,
    });
    const a = renderTab(routes(), bus.join());
    const b = renderTab(routes(), bus.join());
    await a.view.findByRole('heading', { name: 'Acceder' });
    await b.view.findByRole('heading', { name: 'Acceder' });
    const user = userEvent.setup();
    await user.type(a.view.getByLabelText('Correo electrónico'), 'ana@example.com');
    await user.type(a.view.getByLabelText('Contraseña'), 'buena');
    await user.click(a.view.getByRole('button', { name: 'Acceder' }));
    await a.view.findByRole('heading', { name: 'No tienes acceso a esta empresa' });
    await b.view.findByRole('heading', { name: 'No tienes acceso a esta empresa' });
    await expectQuiet([...a.requests, ...b.requests]);
    expect(meCalls(a.requests)).toHaveLength(1);
    expect(meCalls(b.requests)).toHaveLength(1);
  });
});

// ---------------------------------------------------------------------------------------

describe('Login: un único mensaje para todo 401 (D-114)', () => {
  const bodies: [string, () => Response][] = [
    [
      'credenciales erróneas',
      () => json({ detail: 'No active account found with the given credentials' }, 401),
    ],
    [
      'sin acceso, detail que nombra la empresa',
      () => json({ detail: 'Ana no pertenece a Alfa SA' }, 401),
    ],
    [
      'empresa inactiva con code',
      () => json({ detail: 'Empresa desactivada', code: 'company_inactive' }, 401),
    ],
    ['non_field_errors', () => json({ non_field_errors: ['Usuario inactivo'] }, 401)],
    ['detail como lista', () => json({ detail: ['Sin membresía'] }, 401)],
    ['cuerpo HTML', () => raw('<h1>Unauthorized: usuario sin acceso</h1>', 401)],
    ['cuerpo vacío', () => new Response(null, { status: 401 })],
    [
      'WWW-Authenticate distinto',
      () =>
        json({ detail: 'x' }, 401, {
          'WWW-Authenticate': 'Bearer realm="alfa", error="no_membership"',
        }),
    ],
  ];

  async function loginText(response: () => Response): Promise<string> {
    const { unmount } = renderApp({ '/auth/refresh/': noSession, '/auth/login/': response });
    await screen.findByRole('heading', { name: 'Acceder' });
    const user = userEvent.setup();
    fireEvent.change(screen.getByLabelText('Correo electrónico'), {
      target: { value: 'ana@example.com' },
    });
    fireEvent.change(screen.getByLabelText('Contraseña'), { target: { value: 'mala' } });
    await user.click(screen.getByRole('button', { name: 'Acceder' }));
    const text = (await screen.findByRole('alert')).textContent;
    unmount();
    return text;
  }

  it('el texto es idéntico carácter a carácter en todos los casos y nunca incluye el detail', async () => {
    const texts: string[] = [];
    for (const [, response] of bodies) texts.push(await loginText(response));
    expect(new Set(texts).size).toBe(1);
    expect(texts[0]).toContain('El correo o la contraseña no son correctos');
    expect(texts[0]).not.toMatch(/Alfa SA|inactiv|membres|Unauthorized|active account|realm/i);
  });

  it('un 403 del login con detail tampoco muestra el detail del servidor', async () => {
    const text = await loginText(() => json({ detail: 'Ana no pertenece a Alfa SA' }, 403));
    expect(text).not.toContain('Alfa SA');
  });
});

// ---------------------------------------------------------------------------------------

describe('X-Company no existe en el código de producción', () => {
  it('ningún archivo de src (salvo pruebas y backends falsos) menciona la cabecera', () => {
    const files = import.meta.glob<string>('/src/**/*.{ts,tsx}', {
      query: '?raw',
      import: 'default',
      eager: true,
    });
    const production = Object.entries(files).filter(
      ([path]) => !/\.test\.tsx?$/.test(path) && !path.startsWith('/src/test/'),
    );
    expect(production.length).toBeGreaterThan(30);
    for (const [path, source] of production) {
      expect(source, path).not.toMatch(/x-company|activeCompany/i);
    }
  });
});
