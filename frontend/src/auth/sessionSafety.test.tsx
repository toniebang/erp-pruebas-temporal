/**
 * Seguridad de la sesión con la aplicación abierta (hallazgos BAJA de revisor-seguridad
 * sobre F2): pérdida de acceso a la empresa de la dirección, logout en la propia pestaña
 * y cambio de usuario detectado en el refresh.
 */
import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { queryKeys } from '../data/queryKeys';
import { FakeAccounting, fiscalYear, sampleChart } from '../test/fakeAccounting';
import { defined, json, ME_BODY, meBody, type RecordedRequest } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

type Route = (r: RecordedRequest) => Response | Promise<Response>;

function deferred() {
  let resolve: () => void = () => undefined;
  const promise = new Promise<void>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

function jwt(claims: Record<string, unknown>): string {
  const encode = (value: unknown) =>
    btoa(JSON.stringify(value)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  return `${encode({ alg: 'HS256' })}.${encode(claims)}.firma`;
}

function fake() {
  return new FakeAccounting({
    accounts: { '1': sampleChart(), '2': sampleChart() },
    fiscalYears: { '1': [fiscalYear(1, '2026-01-01', '2026-12-31')] },
  });
}

function setup(accounting: FakeAccounting, extra: Record<string, Route> = {}) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(ME_BODY),
      '/auth/logout/': () => new Response(null, { status: 204 }),
      ...accounting.routes(),
      ...extra,
    },
    '/chart-of-accounts',
  );
}

const table = () => screen.findByRole('table', { name: 'Cuentas del plan' });
const meCalls = (requests: RecordedRequest[]) => requests.filter((r) => r.url === '/api/me/');
const COMPLETION = '/api/accounting/accounts/complete-template/';
const accountGets = (requests: RecordedRequest[]) =>
  requests.filter(
    (r) =>
      r.method === 'GET' &&
      r.url.startsWith('/api/accounting/accounts/') &&
      !r.url.startsWith(COMPLETION),
  );
/** Cuentas oficiales que faltan: consulta aparte, solo del administrador. */
const completionGets = (requests: RecordedRequest[]) =>
  requests.filter((r) => r.url.startsWith(COMPLETION));

describe('Pérdida de acceso a la empresa con la aplicación abierta', () => {
  it('403 al actualizar y también en /me/: «No tienes acceso a esta empresa», sin datos ni bucle', async () => {
    const accounting = fake();
    const routes = accounting.routes();
    let lost = false;
    const forbidden = () => json({ detail: 'No tienes acceso a esta empresa.' }, 403);
    const { services, requests } = setup(accounting, {
      '/me/': () => (lost ? forbidden() : json(ME_BODY)),
      '/accounting/accounts/': (r) =>
        lost ? forbidden() : defined(routes['/accounting/accounts/'])(r),
      '/accounting/fiscal-years/': (r) =>
        lost ? forbidden() : defined(routes['/accounting/fiscal-years/'])(r),
    });
    await table();
    // Otra consulta de la empresa en caché, que nadie muestra ahora mismo.
    act(() => {
      services.queryClient.setQueryData([...queryKeys.company('1'), 'otra'], 'secreto');
    });
    lost = true;
    act(() => {
      void services.queryClient.invalidateQueries({ queryKey: queryKeys.accounts('1') });
    });
    expect(
      await screen.findByRole('heading', { name: 'No tienes acceso a esta empresa' }),
    ).toBeInTheDocument();
    expect(screen.getByText(/alfa\.localhost/)).toBeInTheDocument();
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
    expect(screen.queryByText('Clientes')).not.toBeInTheDocument();
    expect(services.queryClient.getQueryCache().getAll()).toHaveLength(0);
    const count = requests.length;
    await act(async () => {
      await new Promise((r) => setTimeout(r, 100));
    });
    expect(meCalls(requests)).toHaveLength(2);
    expect(requests).toHaveLength(count);
  });

  it('403 al actualizar sin que cambie la membresía: solo el error con «Reintentar», sin bucle', async () => {
    const accounting = fake();
    const routes = accounting.routes();
    let forbidden = false;
    const { services, requests } = setup(accounting, {
      '/accounting/accounts/': (r) =>
        forbidden ? json({ detail: 'x' }, 403) : defined(routes['/accounting/accounts/'])(r),
    });
    await table();
    forbidden = true;
    act(() => {
      void services.queryClient.invalidateQueries({ queryKey: queryKeys.accounts('1') });
    });
    expect(
      await screen.findByText('No se ha podido cargar el plan de cuentas.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reintentar' })).toBeInTheDocument();
    await act(async () => {
      await new Promise((r) => setTimeout(r, 100));
    });
    expect(meCalls(requests)).toHaveLength(2);
    expect(accountGets(requests)).toHaveLength(2);
    expect(completionGets(requests)).toHaveLength(2);
  });

  it('el rol cambia (admin → lector): se borra la caché de la empresa y se recarga con el rol nuevo', async () => {
    const accounting = fake();
    const routes = accounting.routes();
    let downgraded = false;
    const viewerMe = meBody('1', 'viewer');
    let first403 = true;
    const { services } = setup(accounting, {
      '/me/': () => json(downgraded ? viewerMe : ME_BODY),
      '/accounting/accounts/': (r) => {
        if (downgraded && first403) {
          first403 = false;
          return json({ detail: 'x' }, 403);
        }
        return defined(routes['/accounting/accounts/'])(r);
      },
    });
    await table();
    expect(screen.getByRole('button', { name: 'Crear cuenta' })).toBeInTheDocument();
    downgraded = true;
    act(() => {
      void services.queryClient.invalidateQueries({ queryKey: queryKeys.accounts('1') });
    });
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Crear cuenta' })).not.toBeInTheDocument(),
    );
    expect(await table()).toBeInTheDocument();
  });

  it.each([
    [500, 'server'],
    [503, 'serverBusy'],
  ])('un fallo transitorio (%i) sigue mostrando los datos anteriores con aviso', async (status) => {
    const accounting = fake();
    const routes = accounting.routes();
    let failing = false;
    const { services, requests } = setup(accounting, {
      '/accounting/accounts/': (r) =>
        failing ? json({ detail: 'x' }, status) : defined(routes['/accounting/accounts/'])(r),
    });
    await table();
    failing = true;
    act(() => {
      void services.queryClient.invalidateQueries({ queryKey: queryKeys.accounts('1') });
    });
    expect(await screen.findByText(/No se han podido actualizar los datos/)).toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'Cuentas del plan' })).toBeInTheDocument();
    expect(meCalls(requests)).toHaveLength(1);
  });
});

describe('Cerrar sesión en esta pestaña', () => {
  it('la caché y la empresa de la sesión se vacían antes de que responda el servidor', async () => {
    const gate = deferred();
    const { services } = setup(fake(), {
      '/auth/logout/': async () => {
        await gate.promise;
        return new Response(null, { status: 204 });
      },
    });
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Cerrar sesión' }));
    await user.click(screen.getByRole('button', { name: 'Sí, cerrar sesión' }));
    expect(services.client.companyId()).toBeNull();
    expect(
      services.queryClient
        .getQueryCache()
        .getAll()
        .filter((query) => query.state.data !== undefined),
    ).toHaveLength(0);
    expect(screen.queryByText('Clientes')).not.toBeInTheDocument();
    gate.resolve();
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
  });

  it('si el logout falla por red, la sesión local se cierra igual y no se puede recuperar', async () => {
    const { services, requests } = setup(fake(), {
      '/auth/logout/': () => Promise.reject(new TypeError('offline')),
    });
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Cerrar sesión' }));
    await user.click(screen.getByRole('button', { name: 'Sí, cerrar sesión' }));
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    expect(services.client.companyId()).toBeNull();
    expect(services.queryClient.getQueryCache().getAll()).toHaveLength(0);
    const refreshes = requests.filter((r) => r.url === '/api/auth/refresh/').length;
    // Una petición rezagada no renueva el token: la cookie aún podría valer en el servidor.
    await expect(services.client.request('/accounting/accounts/')).rejects.toMatchObject({
      kind: 'sessionExpired',
    });
    expect(requests.filter((r) => r.url === '/api/auth/refresh/')).toHaveLength(refreshes);
  });
});

describe('Cambio de usuario detectado en el refresh (sin aviso entre pestañas)', () => {
  it('vacía la caché, vuelve a cargar el usuario y lo muestra con su rol', async () => {
    const otherUser = meBody('1', 'viewer', {
      id: 8,
      email: 'bea@example.com',
      full_name: 'Bea Obiang',
    });
    let current: 7 | 8 = 7;
    const { services } = setup(fake(), {
      '/auth/refresh/': () => json({ access: jwt({ user_id: current }) }),
      '/me/': () => json(current === 7 ? ME_BODY : otherUser),
    });
    await table();
    expect(screen.getByText('Ana Nguema')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Crear cuenta' })).toBeInTheDocument();
    act(() => {
      services.queryClient.setQueryData([...queryKeys.company('1'), 'otra'], 'de Ana');
    });
    // En otra pestaña se cerró la sesión y entró otra persona: la cookie es ya de ella.
    current = 8;
    await act(async () => {
      await services.client.refresh();
    });
    expect(await screen.findByText('Bea Obiang')).toBeInTheDocument();
    expect(screen.queryByText('Ana Nguema')).not.toBeInTheDocument();
    expect(await table()).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Crear cuenta' })).not.toBeInTheDocument();
    expect(services.queryClient.getQueryData([...queryKeys.company('1'), 'otra'])).toBeUndefined();
  });
});
