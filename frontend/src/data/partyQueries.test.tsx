/**
 * Consultas y escrituras de terceros: la caché no se toca tras una escritura si la
 * sesión ya ha terminado, y el saldo del tercero (recorrido de party-balance, varias
 * páginas de un informe pesado) no se repite solo.
 */
import { focusManager } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { ApiClient } from '../api/client';
import { ServicesProvider } from '../app/services';
import type { Services } from '../app/servicesContext';
import { createFakeFetch, defined, json, ME_BODY, type RecordedRequest } from '../test/fakeApi';
import { FakeParties, sampleParties } from '../test/fakeParties';
import { PARTY_BALANCE_STALE_MS, useEditParty, usePartyBalance } from './partyQueries';
import { bindQueryClient, createQueryClient } from './queryClient';
import { queryKeys } from './queryKeys';

type Handler = (request: RecordedRequest) => Response | Promise<Response>;

/**
 * Servicios con un backend falso y la sesión de Ana en Alfa ya cargada (`getMe`).
 * `retry`: la política real de reintentos (por defecto).
 */
async function servicesFor(routes: Record<string, Handler>, retry = true) {
  const fake = createFakeFetch({
    '/auth/refresh/': () => json({ access: 'A' }),
    '/me/': () => json(ME_BODY),
    '/auth/logout/': () => new Response(null, { status: 204 }),
    ...routes,
  });
  const client = new ApiClient({ tenant: 'alfa', fetch: fake.fetch, locks: null, channel: null });
  await client.getMe();
  const queryClient = createQueryClient(retry ? {} : { retry: false });
  bindQueryClient(queryClient, client);
  const services: Services = { client, queryClient, tenant: 'alfa', baseDomain: 'localhost' };
  const wrapper = ({ children }: { children: ReactNode }) => (
    <ServicesProvider services={services}>{children}</ServicesProvider>
  );
  return { services, wrapper, requests: fake.requests };
}

function deferred() {
  let release: () => void = () => undefined;
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { promise, release };
}

describe('escrituras: la caché solo se toca si la sesión sigue abierta', () => {
  async function setup() {
    const fake = new FakeParties({ parties: { '1': sampleParties(), '2': sampleParties() } });
    const routes = fake.routes();
    const gate = deferred();
    const env = await servicesFor(
      {
        ...routes,
        '/parties/*/*/': async (request) => {
          await gate.promise;
          return defined(routes['/parties/*/*/'])(request);
        },
      },
      false,
    );
    const hook = renderHook(() => useEditParty('1'), { wrapper: env.wrapper });
    return { ...env, hook, gate };
  }

  it('con la sesión abierta: guarda el tercero editado en la caché de su empresa', async () => {
    const { services, hook, gate } = await setup();
    act(() => {
      hook.result.current.mutate({ partyId: '1', changes: { city: 'Bata' } });
    });
    gate.release();
    await waitFor(() => expect(hook.result.current.isSuccess).toBe(true));
    const cached = services.queryClient.getQueryData<{ city: string }>(queryKeys.party('1', '1'));
    expect(cached?.city).toBe('Bata');
  });

  it('si la sesión se cierra con la escritura en camino, la respuesta no entra en la caché', async () => {
    const { services, hook, gate, requests } = await setup();
    act(() => {
      hook.result.current.mutate({ partyId: '1', changes: { city: 'Bata' } });
    });
    await waitFor(() => expect(requests.some((r) => r.method === 'POST')).toBe(true));
    await act(() => services.client.logout());
    expect(services.client.companyId()).toBeNull();
    gate.release();
    await waitFor(() => expect(hook.result.current.isSuccess).toBe(true));
    const company1 = services.queryClient
      .getQueryCache()
      .findAll({ queryKey: queryKeys.company('1') });
    expect(company1).toEqual([]);
    // Ninguna petición de datos tras la escritura (la última POST): solo el logout.
    const afterPost = requests.slice(
      requests.findLastIndex((r) => r.url.includes('/parties/')) + 1,
    );
    expect(afterPost.every((r) => r.url.startsWith('/api/auth/'))).toBe(true);
  });
});

describe('saldo del tercero: el recorrido de party-balance no se repite solo', () => {
  const party = { id: '1', isCustomer: true, isSupplier: false };
  const period = { dateFrom: '2026-01-01', dateTo: '2026-12-31' };
  const balanceRequests = (requests: RecordedRequest[]) =>
    requests.filter((r) => r.url.includes('party-balance'));

  it('un 503 no se reintenta automáticamente (aunque las demás consultas sí)', async () => {
    const { wrapper, requests } = await servicesFor({
      '/accounting/reports/party-balance/': () =>
        json({ detail: 'Servidor ocupado.' }, 503, { 'Retry-After': '1' }),
    });
    const { result } = renderHook(() => usePartyBalance('1', party, period), { wrapper });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(balanceRequests(requests)).toHaveLength(1);
  });

  it('ni al volver a la ventana, y el resultado vale 5 minutos', async () => {
    const fake = new FakeParties({ parties: { '1': sampleParties() } });
    const { wrapper, requests, services } = await servicesFor(fake.routes());
    const { result } = renderHook(() => usePartyBalance('1', party, period), { wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    const before = balanceRequests(requests).length;
    const query = defined(
      services.queryClient.getQueryCache().find({
        queryKey: queryKeys.partyBalance('1', '1', period, {
          isCustomer: true,
          isSupplier: false,
        }),
      }),
    );
    expect(query.options.retry).toBe(false);
    expect(PARTY_BALANCE_STALE_MS).toBe(5 * 60_000);
    expect(query.isStaleByTime(PARTY_BALANCE_STALE_MS)).toBe(false);
    // Pasados más de 5 minutos ya está caducado, pero volver a la ventana no lo repite.
    vi.useFakeTimers({ toFake: ['Date'] });
    try {
      vi.setSystemTime(Date.now() + PARTY_BALANCE_STALE_MS + 1000);
      expect(query.isStaleByTime(PARTY_BALANCE_STALE_MS)).toBe(true);
      act(() => {
        focusManager.setFocused(false);
        focusManager.setFocused(true);
      });
      await new Promise((resolve) => setTimeout(resolve, 50));
      expect(balanceRequests(requests)).toHaveLength(before);
    } finally {
      focusManager.setFocused(undefined);
      vi.useRealTimers();
    }
  });
});
