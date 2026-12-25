/**
 * Cambio de rol con la ficha de un tercero abierta (hallazgo BAJA de revisor-seguridad
 * sobre F3): un administrador al que bajan a lector no debe seguir viendo el contacto
 * ni «Creado por» cargados con el rol anterior.
 */
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { CurrentUser } from '../api/contract';
import { changedMemberships, dropChangedMemberships } from '../data/accessLoss';
import { createQueryClient } from '../data/queryClient';
import { queryKeys } from '../data/queryKeys';
import { json, ME_BODY, meBody, type RecordedRequest } from '../test/fakeApi';
import { FakeParties, sampleParties } from '../test/fakeParties';
import { renderApp } from '../test/renderApp';

const viewerMe = meBody('1', 'viewer');

function setup() {
  const fake = new FakeParties({
    parties: { '1': sampleParties(), '2': sampleParties() },
    roles: { '1': 'admin', '2': 'viewer' },
  });
  let me: object = ME_BODY;
  const view = renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(me),
      ...fake.routes(),
    },
    '/parties/1',
  );
  const downgrade = () => {
    me = viewerMe;
    fake.roles.set('1', 'viewer');
  };
  return { ...view, fake, downgrade };
}

const meCalls = (requests: RecordedRequest[]) => requests.filter((r) => r.url === '/api/me/');

describe('Rol cambiado con la ficha abierta', () => {
  it('admin bajado a lector: al fallar su edición (403) se concilia /me/ y desaparecen contacto y «Creado por»', async () => {
    const { downgrade, requests, services } = setup();
    const user = userEvent.setup();
    await screen.findByRole('heading', { level: 1, name: 'Construcciones Malabo SA' });
    expect(screen.getByText('Calle de la Independencia 4')).toBeInTheDocument();
    expect(screen.getByText('Creado por')).toBeInTheDocument();
    const meBefore = meCalls(requests).length;

    downgrade();
    await user.click(screen.getByRole('button', { name: 'Editar datos' }));
    const form = within(screen.getByRole('dialog'));
    await user.clear(form.getByLabelText('Ciudad'));
    await user.type(form.getByLabelText('Ciudad'), 'Bata');
    await user.click(form.getByRole('button', { name: 'Guardar cambios' }));

    await waitFor(() => expect(meCalls(requests).length).toBeGreaterThan(meBefore));
    await waitFor(() =>
      expect(screen.queryByText('Calle de la Independencia 4')).not.toBeInTheDocument(),
    );
    expect(screen.queryByText('Creado por')).not.toBeInTheDocument();
    // La ficha se vuelve a pedir con el rol nuevo (sin contacto).
    const cached = services.queryClient.getQueryData<{ contact: unknown }>(
      queryKeys.party('1', '1'),
    );
    expect(cached?.contact).toBeNull();
    expect(screen.queryByRole('button', { name: 'Editar datos' })).not.toBeInTheDocument();
  });
});

describe('changedMemberships', () => {
  const user = (company: CurrentUser['company']): CurrentUser => ({
    id: '7',
    email: 'ana@example.com',
    fullName: 'Ana',
    company,
  });
  const alfa = {
    id: '1',
    name: 'Alfa',
    subdomain: 'alfa',
    role: 'admin',
    currency: 'XAF',
  } as const;
  const beta = {
    id: '2',
    name: 'Beta',
    subdomain: 'beta-sarl',
    role: 'viewer',
    currency: 'EUR',
  } as const;

  it.each([true, false])('cambiar solo el acceso a Inicio (%s) conserva borradores', (enabled) => {
    const client = createQueryClient();
    const before = { ...user(beta), canViewDashboard: enabled };
    const keys = [queryKeys.dashboard(beta.id), queryKeys.dashboardActivity(beta.id)];
    for (const key of keys) client.setQueryData(key, 'anterior');
    client.setQueryData(queryKeys.entryDraft(beta.id), 'borrador');
    dropChangedMemberships(client, before, { ...before, canViewDashboard: !enabled });
    for (const key of keys) expect(client.getQueryData(key)).toBeUndefined();
    expect(client.getQueryData(queryKeys.entryDraft(beta.id))).toBe('borrador');
    client.clear();
  });

  it('rol distinto: cambiada; igual (también con otro nombre): no', () => {
    expect(changedMemberships(user(alfa), user(alfa))).toEqual([]);
    expect(changedMemberships(user(alfa), user({ ...alfa, name: 'Alfa Renombrada' }))).toEqual([]);
    expect(changedMemberships(user(alfa), user({ ...alfa, role: 'viewer' }))).toEqual(['1']);
  });

  it('otra empresa (no debería pasar en la misma dirección): las dos', () => {
    expect(changedMemberships(user(alfa), user(beta))).toEqual(['1', '2']);
  });
});
