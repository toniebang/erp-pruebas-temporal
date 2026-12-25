/**
 * Sesión por dirección de empresa (D-111): la empresa sale del Host. Comprueba que el
 * cliente no envía nunca X-Company, que un 401 (token de otra dirección, sesión revocada)
 * lleva al inicio de sesión una sola vez y sin bucle de refresh, que un 403 de /api/me/
 * muestra «No tienes acceso a esta empresa» sin reintentos, que un /api/me/ de otra
 * empresa invalida la sesión y que todo 401 del login da el mismo mensaje (D-114).
 */
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { queryKeys } from '../data/queryKeys';
import { FakeAccounting, fiscalYear, sampleChart } from '../test/fakeAccounting';
import { defined, json, ME_BODY, meBody, type RecordedRequest } from '../test/fakeApi';
import { FakeParties, sampleParties } from '../test/fakeParties';
import { renderApp } from '../test/renderApp';

type Route = (r: RecordedRequest) => Response | Promise<Response>;

const noSession = () => json({ detail: 'Token is invalid', code: 'token_not_valid' }, 401);
const forbidden = () => json({ detail: 'No tienes acceso a esta empresa.' }, 403);
const byUrl = (requests: RecordedRequest[], url: string) => requests.filter((r) => r.url === url);
const refreshes = (requests: RecordedRequest[]) => byUrl(requests, '/api/auth/refresh/');
const meCalls = (requests: RecordedRequest[]) => byUrl(requests, '/api/me/');

async function wait(ms = 100) {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, ms));
  });
}

function fullBackend(extra: Record<string, Route> = {}): Record<string, Route> {
  const accounting = new FakeAccounting({
    accounts: { '1': sampleChart() },
    fiscalYears: { '1': [fiscalYear(1, '2026-01-01', '2026-12-31')] },
  });
  const parties = new FakeParties({ parties: { '1': sampleParties() } });
  return {
    '/auth/refresh/': () => json({ access: 'R1' }),
    '/me/': () => json(ME_BODY),
    '/auth/logout/': () => new Response(null, { status: 204 }),
    ...accounting.routes(),
    ...parties.routes(),
    ...extra,
  };
}

async function fillLogin(email: string, password: string) {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText('Correo electrónico'), email);
  await user.type(screen.getByLabelText('Contraseña'), password);
  await user.click(screen.getByRole('button', { name: 'Acceder' }));
}

describe('Ninguna petición lleva X-Company', () => {
  it('recorriendo pantallas, escribiendo y cerrando sesión: ni una sola cabecera de empresa', async () => {
    const { requests } = renderApp(fullBackend(), '/chart-of-accounts');
    const user = userEvent.setup();
    await screen.findByRole('table', { name: 'Cuentas del plan' });
    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Crear cuenta' }));
    await user.type(dialog.getByLabelText('Código'), '4111');
    await user.type(dialog.getByLabelText('Nombre'), 'Clientes nacionales');
    await user.click(dialog.getByRole('button', { name: 'Crear cuenta' }));
    await screen.findByText('Cuenta 4111 creada.');
    await user.click(screen.getByRole('link', { name: 'Terceros' }));
    await screen.findByRole('table', { name: 'Terceros de la empresa' });
    await user.click(screen.getByRole('link', { name: 'Construcciones Malabo SA' }));
    await screen.findByRole('heading', { level: 1, name: 'Construcciones Malabo SA' });
    await user.click(screen.getByRole('link', { name: 'Periodos y cierres' }));
    await screen.findByRole('heading', { level: 1, name: 'Periodos y cierres' });
    await user.click(screen.getByRole('button', { name: 'Cerrar sesión' }));
    await user.click(screen.getByRole('button', { name: 'Sí, cerrar sesión' }));
    await screen.findByRole('heading', { name: 'Acceder' });

    expect(requests.some((r) => r.method === 'POST' && r.url.includes('/accounting/'))).toBe(true);
    expect(requests.length).toBeGreaterThan(8);
    for (const request of requests) {
      expect(Object.keys(request.headers), request.url).not.toContain('x-company');
      expect(request.host).toBe('alfa.localhost:5173');
    }
  });
});

describe('401 en esta dirección (token de otra empresa, sesión revocada): sin bucle', () => {
  it('si los datos y el refresh dan 401, una sola vez al inicio de sesión', async () => {
    let revoked = false;
    const backend = fullBackend();
    const accounts = defined(backend['/accounting/accounts/']);
    const years = defined(backend['/accounting/fiscal-years/']);
    const { requests, services } = renderApp(
      {
        ...backend,
        '/auth/refresh/': () => (revoked ? noSession() : json({ access: 'R1' })),
        '/accounting/accounts/': (r) => (revoked ? noSession() : accounts(r)),
        '/accounting/fiscal-years/': (r) => (revoked ? noSession() : years(r)),
      },
      '/chart-of-accounts',
    );
    await screen.findByRole('table', { name: 'Cuentas del plan' });
    expect(refreshes(requests)).toHaveLength(1);

    revoked = true;
    act(() => {
      void services.queryClient.invalidateQueries({ queryKey: queryKeys.company('1') });
    });
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Tu sesión ha caducado.');
    await wait(150);
    const total = requests.length;
    // Como mucho un refresh por cada petición que vio el 401 (comparten la promesa).
    expect(refreshes(requests).length).toBeLessThanOrEqual(2);
    await wait(150);
    expect(requests).toHaveLength(total);
    expect(services.queryClient.getQueryCache().getAll()).toHaveLength(0);
  });

  it('al cargar la página, un refresh con 401 lleva al inicio de sesión sin aviso ni reintentos', async () => {
    const { requests } = renderApp({ '/auth/refresh/': noSession }, '/parties');
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    await wait();
    expect(refreshes(requests)).toHaveLength(1);
    expect(meCalls(requests)).toHaveLength(0);
  });

  it('si el access recién renovado también da 401, se cierra la sesión una vez', async () => {
    const backend = fullBackend();
    const { requests } = renderApp({ ...backend, '/me/': () => noSession() }, '/chart-of-accounts');
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    await wait();
    // Restaurar (1) y un solo refresh más tras el primer 401 de /me/.
    expect(refreshes(requests)).toHaveLength(2);
    expect(meCalls(requests)).toHaveLength(2);
  });
});

describe('403 de /api/me/: sin acceso a la empresa de esta dirección', () => {
  it('al recuperar la sesión: aviso claro, cerrar sesión, sin pantallas ni reintentos', async () => {
    const { requests } = renderApp(fullBackend({ '/me/': forbidden }), '/chart-of-accounts');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'No tienes acceso a esta empresa' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('note')).toHaveTextContent('alfa.localhost');
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
    await wait(150);
    expect(meCalls(requests)).toHaveLength(1);
    expect(requests.filter((r) => r.url.startsWith('/api/accounting/'))).toHaveLength(0);

    await userEvent.setup().click(screen.getByRole('button', { name: 'Cerrar sesión' }));
    await userEvent.setup().click(screen.getByRole('button', { name: 'Sí, cerrar sesión' }));
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    expect(byUrl(requests, '/api/auth/logout/')).toHaveLength(1);
    expect(screen.getByRole('status')).toHaveTextContent('Has cerrado la sesión.');
  });

  it('tras iniciar sesión: el mismo aviso', async () => {
    renderApp({
      '/auth/refresh/': noSession,
      '/auth/login/': () => json({ access: 'A1' }),
      '/me/': forbidden,
    });
    await screen.findByRole('heading', { name: 'Acceder' });
    await fillLogin('ana@example.com', 'buena');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'No tienes acceso a esta empresa' }),
    ).toBeInTheDocument();
  });

  it('en francés', async () => {
    const { default: i18n } = await import('../i18n');
    await i18n.changeLanguage('fr');
    try {
      renderApp(fullBackend({ '/me/': forbidden }));
      expect(
        await screen.findByRole('heading', { name: 'Vous n’avez pas accès à cette entreprise' }),
      ).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Se déconnecter' })).toBeInTheDocument();
    } finally {
      await i18n.changeLanguage('es');
    }
  });
});

describe('/api/me/ de otra empresa que la de la dirección: sesión no válida', () => {
  const otherCompany = () => json(meBody('3'));

  it('al recuperar la sesión: se cierra (también en el servidor) y se avisa', async () => {
    const { requests, services } = renderApp(
      fullBackend({ '/me/': otherCompany }),
      '/chart-of-accounts',
    );
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(
      'La sesión no corresponde a la dirección de esta empresa',
    );
    expect(byUrl(requests, '/api/auth/logout/')).toHaveLength(1);
    expect(requests.filter((r) => r.url.startsWith('/api/accounting/'))).toHaveLength(0);
    expect(screen.queryByText('Gamma SL')).not.toBeInTheDocument();
    expect(services.client.hasSession()).toBe(false);
    await wait();
    expect(refreshes(requests)).toHaveLength(1);
  });

  it('tras iniciar sesión: error claro en el formulario, sin entrar', async () => {
    const { requests } = renderApp({
      '/auth/refresh/': noSession,
      '/auth/login/': () => json({ access: 'A1' }),
      '/me/': otherCompany,
      '/auth/logout/': () => new Response(null, { status: 204 }),
    });
    await screen.findByRole('heading', { name: 'Acceder' });
    await fillLogin('ana@example.com', 'buena');
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'La sesión no corresponde a la dirección de esta empresa',
    );
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
    await waitFor(() => expect(byUrl(requests, '/api/auth/logout/')).toHaveLength(1));
  });
});

describe('/api/me/ que no se puede usar: la sesión nunca queda viva', () => {
  const brokenSameCompany = () =>
    json({ ...ME_BODY, company: { ...ME_BODY.company, base_currency: 'EURO' } });

  it('de esta empresa pero con el contrato roto: logout en el servidor y aviso', async () => {
    const { requests, services } = renderApp(
      fullBackend({ '/me/': brokenSameCompany }),
      '/chart-of-accounts',
    );
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(
      'No se ha podido comprobar tu sesión. Vuelve a iniciar sesión.',
    );
    expect(byUrl(requests, '/api/auth/logout/')).toHaveLength(1);
    expect(services.client.hasSession()).toBe(false);
    expect(requests.filter((r) => r.url.startsWith('/api/accounting/'))).toHaveLength(0);
  });

  it.each([
    ['/me/ con 500', () => json({ detail: 'Error' }, 500)],
    ['/me/ con el contrato roto', brokenSameCompany],
    ['/me/ de otra empresa', () => json(meBody('3'))],
  ])('tras iniciar sesión, %s: un solo logout en el servidor y sin entrar', async (_, me) => {
    const { requests, services } = renderApp({
      '/auth/refresh/': noSession,
      '/auth/login/': () => json({ access: 'A1' }),
      '/me/': me,
      '/auth/logout/': () => new Response(null, { status: 204 }),
    });
    await screen.findByRole('heading', { name: 'Acceder' });
    await fillLogin('ana@example.com', 'buena');
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    await waitFor(() => expect(byUrl(requests, '/api/auth/logout/')).toHaveLength(1));
    await wait();
    expect(byUrl(requests, '/api/auth/logout/')).toHaveLength(1);
    expect(services.client.hasSession()).toBe(false);
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  });

  it('tras iniciar sesión, un 403 de /me/ no cierra la sesión: «sin acceso» con su botón', async () => {
    const { requests } = renderApp({
      '/auth/refresh/': noSession,
      '/auth/login/': () => json({ access: 'A1' }),
      '/me/': forbidden,
    });
    await screen.findByRole('heading', { name: 'Acceder' });
    await fillLogin('ana@example.com', 'buena');
    expect(
      await screen.findByRole('heading', { name: 'No tienes acceso a esta empresa' }),
    ).toBeInTheDocument();
    expect(byUrl(requests, '/api/auth/logout/')).toHaveLength(0);
  });
});

describe('403 del refresh: sesión no válida, no «sin acceso a esta empresa»', () => {
  it('al cargar la página: inicio de sesión con aviso, sin reintentos', async () => {
    const { requests } = renderApp(
      fullBackend({ '/auth/refresh/': () => json({ detail: 'CSRF Failed' }, 403) }),
      '/chart-of-accounts',
    );
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('No se ha podido comprobar tu sesión.');
    expect(
      screen.queryByRole('heading', { name: 'No tienes acceso a esta empresa' }),
    ).not.toBeInTheDocument();
    await wait();
    expect(refreshes(requests)).toHaveLength(1);
    expect(meCalls(requests)).toHaveLength(0);
  });
});

describe('Login: el mismo mensaje en todos los 401 (D-114)', () => {
  const generic =
    'El correo o la contraseña no son correctos, o tu usuario no tiene acceso a esta empresa.';

  it.each([
    ['contraseña errónea', { detail: 'No active account found with the given credentials' }],
    ['sin acceso a esta empresa', { detail: 'No active account found with the given credentials' }],
    ['respuesta en otro idioma', { detail: 'Aucun compte actif', code: 'no_active_account' }],
    ['sin cuerpo', null],
  ])('%s: mensaje traducido, sin el detail del servidor', async (_, body) => {
    renderApp({
      '/auth/refresh/': noSession,
      '/auth/login/': () => (body === null ? new Response(null, { status: 401 }) : json(body, 401)),
    });
    await screen.findByRole('heading', { name: 'Acceder' });
    await fillLogin('ana@example.com', 'mala');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(generic);
    expect(alert).not.toHaveTextContent(/active account|Aucun compte/);
  });

  it('en francés, el mismo mensaje traducido', async () => {
    const { default: i18n } = await import('../i18n');
    await i18n.changeLanguage('fr');
    try {
      renderApp({
        '/auth/refresh/': noSession,
        '/auth/login/': () => json({ detail: 'No active account found' }, 401),
      });
      await screen.findByRole('heading', { name: 'Se connecter' });
      const user = userEvent.setup();
      await user.type(screen.getByLabelText('Adresse e-mail'), 'ana@example.com');
      await user.type(screen.getByLabelText('Mot de passe'), 'mala');
      await user.click(screen.getByRole('button', { name: 'Se connecter' }));
      expect(await screen.findByRole('alert')).toHaveTextContent(
        'ou votre utilisateur n’a pas accès à cette entreprise',
      );
    } finally {
      await i18n.changeLanguage('es');
    }
  });
});
