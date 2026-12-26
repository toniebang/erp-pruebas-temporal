import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { defined, json, type RecordedRequest } from '../test/fakeApi';
import { FakeUsers, member, sampleMembers } from '../test/fakeUsers';
import { renderApp } from '../test/renderApp';
import { DASHBOARD_ACCESS_PATH } from './links';

function fakeFor(anaRole: 'admin' | 'accountant' = 'admin') {
  const members = sampleMembers();
  defined(members[0]).role = anaRole;
  members.push(member(4, 'zoe@example.com', 'admin', { full_name: 'Zoe Ela' }));
  return new FakeUsers({ members: { '1': members }, invitations: { '1': [] } });
}

function setup(fake: FakeUsers, path: string = DASHBOARD_ACCESS_PATH) {
  return renderApp({ '/auth/refresh/': () => json({ access: 'R1' }), ...fake.routes() }, path);
}

const table = () => screen.findByRole('table', { name: /Acceso al dashboard de cada persona/ });

function rowOf(container: HTMLElement, text: string): HTMLElement {
  return defined(
    within(container)
      .getAllByRole('row')
      .find((row) => row.textContent.includes(text)),
  );
}

const accessWrites = (requests: RecordedRequest[]) =>
  requests.filter((r) => r.method === 'PATCH' && r.url.includes('/dashboard-access/'));

describe('Administración › Acceso al dashboard (D-186)', () => {
  it('se abre desde la sección Administración del menú lateral', async () => {
    setup(fakeFor(), '/ledger');
    const user = userEvent.setup();
    const section = await screen.findByRole('list', { name: 'Administración' });
    await user.click(within(section).getByRole('link', { name: 'Acceso al dashboard' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Dashboard de Inicio' }),
    ).toBeInTheDocument();
  });

  it('los administradores aparecen siempre con acceso, sin interruptor', async () => {
    setup(fakeFor());
    const list = await table();
    const zoe = rowOf(list, 'Zoe Ela');
    expect(zoe).toHaveTextContent('Siempre (administrador)');
    expect(within(zoe).queryByRole('switch')).toBeNull();
    expect(within(rowOf(list, 'Ana Nguema')).queryByRole('switch')).toBeNull();
  });

  it('conceder y retirar el acceso se guarda al momento, con aviso', async () => {
    const fake = fakeFor();
    const view = setup(fake);
    const user = userEvent.setup();
    const list = await table();
    const toggle = within(rowOf(list, 'Bea Obiang')).getByRole('switch', {
      name: 'Bea Obiang puede ver el dashboard',
    });
    expect(toggle).not.toBeChecked();
    await user.click(toggle);
    expect(await screen.findByText(/Acceso concedido: Bea Obiang/)).toBeInTheDocument();
    await waitFor(() =>
      expect(
        within(
          rowOf(screen.getByRole('table', { name: /Acceso al dashboard/ }), 'Bea Obiang'),
        ).getByRole('switch'),
      ).toBeChecked(),
    );
    expect(defined(defined(fake.members.get('1'))[1]).can_view_dashboard).toBe(true);

    await user.click(
      within(
        rowOf(screen.getByRole('table', { name: /Acceso al dashboard/ }), 'Bea Obiang'),
      ).getByRole('switch'),
    );
    expect(await screen.findByText(/Acceso retirado: Bea Obiang/)).toBeInTheDocument();
    expect(accessWrites(view.requests).map((r) => r.body)).toEqual([
      JSON.stringify({ can_view_dashboard: true }),
      JSON.stringify({ can_view_dashboard: false }),
    ]);
  });

  it('un error conocido del servidor se explica', async () => {
    const fake = fakeFor();
    const view = renderApp(
      {
        '/auth/refresh/': () => json({ access: 'R1' }),
        ...fake.routes(),
        '/memberships/*/dashboard-access/': () =>
          json(
            {
              detail: 'Los administradores tienen siempre acceso al dashboard.',
              code: 'admin_always_has_dashboard',
            },
            400,
          ),
      },
      DASHBOARD_ACCESS_PATH,
    );
    const list = await table();
    await userEvent.setup().click(within(rowOf(list, 'Bea Obiang')).getByRole('switch'));
    expect(
      await screen.findByText(/Los administradores ven siempre el dashboard/),
    ).toBeInTheDocument();
    expect(accessWrites(view.requests)).toHaveLength(1);
  });

  it('un contador no tiene la sección ni la entrada del menú', async () => {
    setup(fakeFor('accountant'), DASHBOARD_ACCESS_PATH);
    await screen.findByRole('navigation', { name: 'Menú principal' });
    expect(screen.queryByRole('link', { name: 'Acceso al dashboard' })).toBeNull();
    expect(screen.queryByRole('list', { name: 'Administración' })).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Dashboard de Inicio' })).toBeNull();
  });
});
