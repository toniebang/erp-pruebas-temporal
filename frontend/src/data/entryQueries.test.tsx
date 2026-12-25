/**
 * Escrituras de asientos: la caché y el borrador solo se tocan si la sesión que empezó
 * la escritura (época y usuario, `sessionMarker`) sigue siendo la misma al terminar. Un
 * cierre y nuevo inicio de sesión en la misma empresa ya no es la misma sesión.
 */
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { describe, expect, it } from 'vitest';
import { ApiClient } from '../api/client';
import type { EntryInput } from '../api/entryContract';
import { ServicesProvider } from '../app/services';
import type { Services } from '../app/servicesContext';
import { emptyEntryForm } from '../entries/entryForm';
import { entriesWorld, worldRoutes } from '../test/entryFixtures';
import { createFakeFetch, defined, json, meBody, type RecordedRequest } from '../test/fakeApi';
import { useCreateEntry, useIsCurrentSession } from './entryQueries';
import { bindQueryClient, createQueryClient } from './queryClient';
import { queryKeys } from './queryKeys';

type Handler = (request: RecordedRequest) => Response | Promise<Response>;

function deferred() {
  let release: () => void = () => undefined;
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { promise, release };
}

const INPUT: EntryInput = {
  journalId: '2',
  date: '2026-12-01',
  description: 'Venta del día',
  documentReference: 'TK-99',
  documentDate: '',
  lines: [
    { accountId: '6', debit: '1000', credit: '', description: '', partyId: null },
    { accountId: '8', debit: '', credit: '1000', description: '', partyId: null },
  ],
};

async function setup() {
  const world = entriesWorld();
  const routes = worldRoutes(world) as Record<string, Handler>;
  const gate = deferred();
  let me = meBody('1', 'admin');
  const fake = createFakeFetch({
    ...routes,
    '/auth/refresh/': () => json({ access: 'A' }),
    '/auth/login/': () => json({ access: 'B' }),
    '/auth/logout/': () => new Response(null, { status: 204 }),
    '/me/': () => json(me),
    '/accounting/entries/': async (request) => {
      if (request.method === 'POST') await gate.promise;
      return defined(routes['/accounting/entries/'])(request);
    },
  });
  const client = new ApiClient({ tenant: 'alfa', fetch: fake.fetch, locks: null, channel: null });
  await client.getMe();
  const queryClient = createQueryClient({ retry: false });
  bindQueryClient(queryClient, client);
  const services: Services = { client, queryClient, tenant: 'alfa', baseDomain: 'localhost' };
  const wrapper = ({ children }: { children: ReactNode }) => (
    <ServicesProvider services={services}>{children}</ServicesProvider>
  );
  const hook = renderHook(
    () => ({ mutation: useCreateEntry('1'), isCurrentSession: useIsCurrentSession('1') }),
    { wrapper },
  );
  const switchUser = (user: { id: number; email: string; full_name: string }) => {
    me = meBody('1', 'admin', user);
  };
  return { services, hook, gate, requests: fake.requests, switchUser };
}

const entryQueries = (services: Services) =>
  services.queryClient
    .getQueryCache()
    .findAll({ queryKey: queryKeys.entries('1') })
    .filter((query) => query.queryKey.length > queryKeys.entries('1').length);

describe('alta de asiento: marca de la sesión', () => {
  it('con la misma sesión: guarda el asiento y vacía el borrador con su clave', async () => {
    const { services, hook, gate } = await setup();
    const keys = new Map([['cuerpo', 'K-1']]);
    services.queryClient.setQueryData(queryKeys.entryDraft('1'), {
      values: { ...emptyEntryForm('2026-12-01'), description: 'Venta del día' },
      idempotencyKeys: keys,
    });
    act(() => {
      hook.result.current.mutation.mutate({ input: INPUT, idempotencyKey: 'K-1' });
    });
    gate.release();
    await waitFor(() => expect(hook.result.current.mutation.isSuccess).toBe(true));
    expect(entryQueries(services)).not.toEqual([]);
    const draft = services.queryClient.getQueryData<{
      values: { description: string };
      idempotencyKeys: Map<string, string>;
    }>(queryKeys.entryDraft('1'));
    expect(draft?.values.description).toBe('');
    expect(keys.size).toBe(0);
  });

  it('cierre y nuevo inicio de sesión (otro usuario, misma empresa) con la escritura en camino: no toca la caché', async () => {
    const { services, hook, gate, requests, switchUser } = await setup();
    const before = services.client.sessionMarker();
    act(() => {
      hook.result.current.mutation.mutate({ input: INPUT, idempotencyKey: 'K-1' });
    });
    await waitFor(() => expect(requests.some((r) => r.method === 'POST')).toBe(true));
    await act(() => services.client.logout());
    switchUser({ id: 8, email: 'bea@example.com', full_name: 'Bea Obiang' });
    await act(async () => {
      await services.client.login('bea@example.com', 'buena');
      await services.client.getMe();
    });
    // Misma empresa: la comprobación por empresa sola no bastaría.
    expect(services.client.companyId()).toBe('1');
    expect(services.client.sessionMarker()).not.toBe(before);
    const sent = requests.length;
    gate.release();
    await waitFor(() => expect(hook.result.current.mutation.isSuccess).toBe(true));
    expect(entryQueries(services)).toEqual([]);
    // Ninguna petición de datos para refrescar tras la respuesta.
    expect(requests.slice(sent)).toEqual([]);
  });

  it('cierre e inicio de sesión del mismo usuario: también es otra sesión', async () => {
    const { services, hook, gate, requests } = await setup();
    act(() => {
      hook.result.current.mutation.mutate({ input: INPUT, idempotencyKey: 'K-1' });
    });
    await waitFor(() => expect(requests.some((r) => r.method === 'POST')).toBe(true));
    await act(() => services.client.logout());
    await act(async () => {
      await services.client.login('ana@example.com', 'buena');
      await services.client.getMe();
    });
    gate.release();
    await waitFor(() => expect(hook.result.current.mutation.isSuccess).toBe(true));
    expect(entryQueries(services)).toEqual([]);
  });
});

describe('alta de asiento: la pantalla comprueba la sesión antes de tocar el borrador', () => {
  it('con la sesión cambiada, el onSuccess de la pantalla sabe que no es la suya', async () => {
    const { services, hook, gate, requests, switchUser } = await setup();
    const seen: boolean[] = [];
    act(() => {
      hook.result.current.mutation.mutate(
        { input: INPUT, idempotencyKey: 'K-1' },
        {
          onSuccess: (_entry, _vars, context) =>
            seen.push(hook.result.current.isCurrentSession(context)),
        },
      );
    });
    await waitFor(() => expect(requests.some((r) => r.method === 'POST')).toBe(true));
    await act(() => services.client.logout());
    switchUser({ id: 8, email: 'bea@example.com', full_name: 'Bea Obiang' });
    await act(async () => {
      await services.client.login('bea@example.com', 'buena');
      await services.client.getMe();
    });
    // Borrador de Bea, abierto mientras tanto: no debe recibir nada de la escritura de Ana.
    const beaKeys = new Map<string, string>();
    const beaValues = { ...emptyEntryForm('2026-12-09'), description: 'De Bea' };
    services.queryClient.setQueryData(queryKeys.entryDraft('1'), {
      values: beaValues,
      idempotencyKeys: beaKeys,
    });
    gate.release();
    await waitFor(() => expect(seen).toEqual([false]));
    expect(services.queryClient.getQueryData(queryKeys.entryDraft('1'))).toEqual({
      values: beaValues,
      idempotencyKeys: beaKeys,
    });
    expect(beaKeys.size).toBe(0);
  });

  it('con la misma sesión, sí es la suya', async () => {
    const { hook, gate } = await setup();
    const seen: boolean[] = [];
    act(() => {
      hook.result.current.mutation.mutate(
        { input: INPUT, idempotencyKey: 'K-1' },
        {
          onSuccess: (_entry, _vars, context) =>
            seen.push(hook.result.current.isCurrentSession(context)),
        },
      );
    });
    gate.release();
    await waitFor(() => expect(seen).toEqual([true]));
  });
});
