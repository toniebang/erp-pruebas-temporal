import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { json, meBody } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

/** Campana de avisos (D-153, D-297). */
const PAYROLL = { kind: 'payroll_ready', count: 4, month: '2026-11-01' };
const PERIODS = { kind: 'periods_overdue', count: 3, month: '2026-01-01', fiscal_year: 9 };

function open(
  answer: () => Response | Promise<Response>,
  role: 'admin' | 'hr' | 'accountant' | 'viewer' = 'admin',
) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'T' }),
      '/me/': () => json({ ...meBody(), role }),
      '/notices/': answer,
      // Un 404 de otra consulta sí vuelve a pedir /me/: aquí solo puede fallar la campana.
      '/accounting/*/': () => json({ count: 0, next: null, previous: null, results: [] }),
    },
    role === 'hr' ? '/payroll/employees' : '/ledger',
  );
}

const asked = (view: ReturnType<typeof open>) =>
  view.requests.filter((r) => r.url === '/api/notices/').length;

it('dice cuántos hay y cada uno lleva a donde se resuelve', async () => {
  const view = open(() => json({ notices: [PAYROLL, PERIODS, { kind: 'otro' }] }));
  const user = userEvent.setup();
  const bell = await screen.findByRole('button', { name: 'Avisos: 2 pendientes' });
  expect(bell).toHaveTextContent('2');
  await user.click(bell);
  const panel = within(screen.getByRole('region', { name: 'Avisos' }));
  expect(panel.getByRole('link', { name: /4 empleados.*noviembre.*2026/i })).toHaveAttribute(
    'href',
    '/payroll/monthly?month=2026-11',
  );
  expect(panel.getByRole('link', { name: /enero.*2026.*3 periodos por cerrar/i })).toHaveAttribute(
    'href',
    '/periods?year=9',
  );
  // Al abrirlo se vuelve a preguntar: lo resuelto ya no sale.
  await waitFor(() => expect(asked(view)).toBe(2));
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('region', { name: 'Avisos' })).toBeNull();
  expect(bell).toHaveFocus();
});

it('sin nada pendiente no lleva número, y lo dice al abrirla', async () => {
  open(() => json({ notices: [] }));
  await userEvent.setup().click(await screen.findByRole('button', { name: 'Avisos' }));
  expect(await screen.findByText('Nada pendiente por ahora.')).toBeInTheDocument();
});

it.each(['hr', 'accountant', 'viewer'] as const)('%s no tiene campana', async (role) => {
  const view = open(() => json({ notices: [PERIODS] }), role);
  await screen.findByRole('navigation', { name: 'Menú principal' });
  expect(screen.queryByRole('button', { name: /^Avisos/ })).toBeNull();
  expect(asked(view)).toBe(0);
});

it.each([403, 404, 500])(
  'si falla (%i), ni la sesión ni los borradores cambian',
  async (status) => {
    let fail: (answer: Response) => void = () => undefined;
    const answer = new Promise<Response>((resolve) => {
      fail = resolve;
    });
    const view = open(() => answer.then((response) => response.clone()));
    await waitFor(() => expect(asked(view)).toBe(1));
    const { queryClient } = view.services;
    // Una factura a medias, sin guardar.
    const draft = ['company', '1', 'sales-new-draft'];
    queryClient.setQueryData(draft, 'a medias');
    fail(json({ detail: 'x' }, status));
    await waitFor(() =>
      expect(queryClient.getQueryState(['company', '1', 'notices'])?.status).toBe('error'),
    );
    // Solo un 403 hace comprobar el acceso: si sigue igual, no se pierde nada.
    await waitFor(() =>
      expect(view.requests.filter((r) => r.url === '/api/me/')).toHaveLength(
        status === 403 ? 2 : 1,
      ),
    );
    expect(queryClient.getQueryData(draft)).toBe('a medias');
    await userEvent.setup().click(screen.getByRole('button', { name: 'Avisos' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No se han podido cargar los avisos.',
    );
  },
);
