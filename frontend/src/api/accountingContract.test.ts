import { describe, expect, it } from 'vitest';
import { FakeAccounting, fiscalYear, sampleChart } from '../test/fakeAccounting';
import { createFakeFetch, json, defined } from '../test/fakeApi';
import { fetchAccounts } from './accounting';
import { ApiClient } from './client';
import {
  accountCreateBody,
  ContractError,
  fiscalYearCreateBody,
  parseAccount,
  parseFiscalYear,
  parsePage,
  parseValidationErrors,
} from './contract';

describe('contrato de contabilidad', () => {
  it('mapea una cuenta del servidor', () => {
    const raws = sampleChart();
    const raw = new FakeAccounting().serialize(raws, defined(raws[2]));
    expect(parseAccount(raw)).toEqual({
      id: '3',
      code: '411',
      name: 'Clientes',
      parentId: '2',
      parentCode: '41',
      isActive: true,
      allowsPosting: true,
      requiresParty: true,
      acceptsEntries: true,
    });
  });

  it('rechaza cuentas mal formadas', () => {
    const raws = sampleChart();
    const raw = new FakeAccounting().serialize(raws, defined(raws[0]));
    expect(() => parseAccount({ ...raw, code: '4a' })).toThrow(ContractError);
    expect(() => parseAccount({ ...raw, is_active: 'true' })).toThrow(ContractError);
    expect(() => parseAccount(null)).toThrow(ContractError);
  });

  it('mapea un ejercicio con periodos y rechaza estados desconocidos', () => {
    const raw = fiscalYear(5, '2026-01-01', '2026-12-31');
    const parsed = parseFiscalYear(raw);
    expect(parsed.periods).toHaveLength(12);
    expect(parsed.periods[0]).toMatchObject({
      label: '2026-01',
      status: 'open',
      fiscalYearId: '5',
    });
    expect(() =>
      parseFiscalYear({ ...raw, periods: [{ ...raw.periods[0], status: 'archived' }] }),
    ).toThrow(ContractError);
    expect(() => parseFiscalYear({ ...raw, start_date: '01/01/2026' })).toThrow(ContractError);
  });

  it('lee la paginación de DRF', () => {
    expect(parsePage({ results: [1], next: 'http://x?page=2' }, Number)).toEqual({
      results: [1],
      hasNext: true,
    });
    expect(parsePage({ results: [], next: null }, Number).hasNext).toBe(false);
    expect(() => parsePage({ items: [] }, Number)).toThrow(ContractError);
  });

  it('solo envía los indicadores que no son los de por defecto', () => {
    expect(
      accountCreateBody({ code: '1', name: 'A', allowsPosting: true, requiresParty: false }),
    ).toEqual({ code: '1', name: 'A' });
    expect(
      accountCreateBody({ code: '1', name: 'A', allowsPosting: false, requiresParty: true }),
    ).toEqual({ code: '1', name: 'A', allows_posting: false, requires_party: true });
    expect(fiscalYearCreateBody({ startDate: '2026-01-01' })).toEqual({ start_date: '2026-01-01' });
    expect(fiscalYearCreateBody({ startDate: '2026-08-01', endDate: '2027-12-31' })).toEqual({
      start_date: '2026-08-01',
      end_date: '2027-12-31',
    });
  });

  it('separa errores por campo y generales', () => {
    expect(
      parseValidationErrors({
        code: ['El código solo puede contener dígitos.'],
        start_date: ['Fecha no válida.'],
        detail: 'Regla',
        non_field_errors: ['Otra'],
        unknown: ['Campo desconocido.'],
      }),
    ).toEqual({
      fields: { code: 'El código solo puede contener dígitos.', startDate: 'Fecha no válida.' },
      general: ['Regla', 'Otra', 'Campo desconocido.'],
    });
    expect(parseValidationErrors('texto')).toEqual({ fields: {}, general: [] });
  });
});

describe('cliente: la empresa es la del Host (D-111)', () => {
  it('las consultas no envían ninguna cabecera de empresa', async () => {
    const fake = createFakeFetch({
      '/auth/refresh/': () => json({ access: 'A' }),
      '/accounting/accounts/': () => json({ count: 0, next: null, previous: null, results: [] }),
    });
    const client = new ApiClient({ tenant: 'alfa', fetch: fake.fetch, locks: null, channel: null });
    await fetchAccounts(client);
    const call = fake.requests.find((r) => r.url.startsWith('/api/accounting/'));
    expect(call?.url).toBe('/api/accounting/accounts/?page=1&page_size=500');
    expect(Object.keys(call?.headers ?? {}).sort()).toEqual(['accept', 'authorization']);
  });
});

describe('fetchAllPages: cancelación entre páginas', () => {
  it('si se cancela tras la primera página, no pide la segunda', async () => {
    const controller = new AbortController();
    const fake = createFakeFetch({
      '/auth/refresh/': () => json({ access: 'A' }),
      '/accounting/accounts/': () => {
        // La cancelación llega mientras se recibe la primera página.
        controller.abort();
        return json({ count: 2, next: 'http://x/?page=2', previous: null, results: [] });
      },
    });
    const client = new ApiClient({ tenant: 'alfa', fetch: fake.fetch, locks: null, channel: null });
    await expect(fetchAccounts(client, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    const pages = fake.requests.filter((r) => r.url.startsWith('/api/accounting/accounts/'));
    expect(pages.map((r) => r.url)).toEqual(['/api/accounting/accounts/?page=1&page_size=500']);
  });

  it('con la señal ya cancelada no hace ninguna petición', async () => {
    const controller = new AbortController();
    controller.abort();
    const fake = createFakeFetch({ '/auth/refresh/': () => json({ access: 'A' }) });
    const client = new ApiClient({ tenant: 'alfa', fetch: fake.fetch, locks: null, channel: null });
    await expect(fetchAccounts(client, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fake.requests.filter((r) => r.url.includes('/accounting/'))).toHaveLength(0);
  });
});
