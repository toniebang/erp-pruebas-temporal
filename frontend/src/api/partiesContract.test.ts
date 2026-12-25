import { describe, expect, it } from 'vitest';
// Reglas del servicio tal cual (importación ?raw de Vite, solo en pruebas).
import servicesPy from '../../../backend/apps/parties/services.py?raw';
import { FakeParties, party, partyLine, sampleParties } from '../test/fakeParties';
import { createFakeFetch, defined, json, ME_BODY, type RecordedRequest } from '../test/fakeApi';
import { ApiClient } from './client';
import {
  ContractError,
  PARTY_DETAIL_FIELD_PREFIXES,
  type Party,
  partyEditBody,
  partyListParams,
  partyToInput,
  parseParty,
  parsePartyBalancePage,
  parsePartyLedger,
  parsePartyValidationErrors,
} from './contract';
import {
  createParty,
  fetchParties,
  findPartyBalance,
  PARTY_BALANCE_SCAN_MAX_PAGES,
  PARTY_BALANCE_SCAN_PAGE_SIZE,
} from './parties';

const fake = () => new FakeParties({ parties: { '1': sampleParties() } });

function clientFor(routes: Parameters<typeof createFakeFetch>[0]) {
  const fetch = createFakeFetch({ '/auth/refresh/': () => json({ access: 'A' }), ...routes });
  return {
    client: new ApiClient({ tenant: 'alfa', fetch: fetch.fetch, locks: null, channel: null }),
    ...fetch,
  };
}

const raw = (role: 'admin' | 'viewer') => fake().serialize(defined(sampleParties()[0]), role);

describe('contrato de terceros: la ficha', () => {
  it('mapea la ficha completa del administrador y del contador', () => {
    expect(parseParty(raw('admin'))).toEqual({
      id: '1',
      code: 'CLI001',
      name: 'Construcciones Malabo SA',
      tradeName: 'Comalsa',
      kind: 'company',
      isCustomer: true,
      isSupplier: false,
      taxId: 'GQ123456',
      country: 'GQ',
      legalForm: 'SA',
      tradeRegisterNumber: 'GQ-MAL-2020-B-123',
      anifCode: 'ANIF-2021-0045',
      city: 'Malabo',
      paymentTermDays: 30,
      isActive: true,
      contact: {
        address: 'Calle de la Independencia 4',
        email: 'compras@comalsa.gq',
        phone: '+240 222 111 222',
        notes: 'Pagan por transferencia.',
      },
      createdByEmail: 'ana@example.com',
    });
  });

  it('la ficha del lector llega sin contacto ni quién la creó, y se acepta así', () => {
    const viewer = raw('viewer');
    for (const key of ['address', 'email', 'phone', 'notes', 'created_by_email']) {
      expect(viewer).not.toHaveProperty(key);
    }
    const parsed = parseParty(viewer);
    expect(parsed.contact).toBeNull();
    expect(parsed.createdByEmail).toBeNull();
    expect(parsed.city).toBe('Malabo');
    // El código ANIF lo reciben todos los roles.
    expect(parsed.anifCode).toBe('ANIF-2021-0045');
  });

  it('rechaza fichas mal formadas', () => {
    const full = raw('admin');
    const partial = Object.fromEntries(Object.entries(full).filter(([key]) => key !== 'phone'));
    expect(() => parseParty(partial)).toThrow(ContractError);
    expect(() => parseParty({ ...full, kind: 'entity' })).toThrow(ContractError);
    expect(() => parseParty({ ...full, payment_term_days: 1000 })).toThrow(ContractError);
    expect(() => parseParty({ ...full, payment_term_days: '30' })).toThrow(ContractError);
    expect(() => parseParty({ ...full, country: 'gq' })).toThrow(ContractError);
    expect(() => parseParty({ ...full, is_active: 'true' })).toThrow(ContractError);
    expect(() => parseParty({ ...full, anif_code: null })).toThrow(ContractError);
    const withoutAnif = Object.fromEntries(
      Object.entries(full).filter(([key]) => key !== 'anif_code'),
    );
    expect(() => parseParty(withoutAnif)).toThrow(ContractError);
    expect(parseParty({ ...full, payment_term_days: null }).paymentTermDays).toBeNull();
  });
});

describe('contrato de terceros: lista y escritura', () => {
  it.each([
    ['all', 'all', ''],
    ['customers', 'all', 'is_customer=true&'],
    ['suppliers', 'active', 'is_supplier=true&is_active=true&'],
    ['both', 'inactive', 'is_customer=true&is_supplier=true&is_active=false&'],
    ['neither', 'all', 'is_customer=false&is_supplier=false&'],
  ] as const)('filtro %s / %s -> %s', (type, status, expected) => {
    expect(partyListParams({ search: '', type, status, page: 2 }).toString()).toBe(
      `${expected}page=2`,
    );
  });

  it('la búsqueda va recortada y solo si hay texto', () => {
    expect(
      partyListParams({ search: '  gq 12 ', type: 'all', status: 'all', page: 1 }).get('search'),
    ).toBe('gq 12');
    expect(
      partyListParams({ search: '   ', type: 'all', status: 'all', page: 1 }).has('search'),
    ).toBe(false);
  });

  it('la edición envía solo los campos que cambian', () => {
    const current = parseParty(raw('admin'));
    const input = { ...partyToInput(current), city: 'Bata', paymentTermDays: null };
    expect(partyEditBody(current, input)).toEqual({ city: 'Bata', payment_term_days: null });
    expect(partyEditBody(current, partyToInput(current))).toEqual({});
    const contact = { ...defined(current.contact), email: 'otro@comalsa.gq' };
    expect(partyEditBody(current, { ...partyToInput(current), contact })).toEqual({
      email: 'otro@comalsa.gq',
    });
  });

  it('sin datos de contacto en la ficha (lector), nunca se envían', () => {
    const current: Party = parseParty(raw('viewer'));
    const input = {
      ...partyToInput(current),
      contact: { address: 'x', email: 'y@z.gq', phone: '1', notes: 'n' },
    };
    expect(partyEditBody(current, input)).toEqual({});
  });

  it('el alta envía Idempotency-Key y ninguna cabecera de empresa (la empresa es la del Host)', async () => {
    const { client, requests } = clientFor({ ...fake().routes(), '/me/': () => json(ME_BODY) });
    // Una escritura exige el usuario de la sesión cargado (getMe).
    await client.getMe();
    const created = await createParty(
      client,
      { ...partyToInput(parseParty(raw('admin'))), code: 'CLI009', taxId: 'NUEVO1', name: 'Nueva' },
      'clave-1',
    );
    expect(created.name).toBe('Nueva');
    const post = defined(requests.find((r) => r.method === 'POST' && r.url === '/api/parties/'));
    expect(post.headers['idempotency-key']).toBe('clave-1');
    expect(post.headers['x-company']).toBeUndefined();
    expect(post.host).toBe('alfa.localhost:5173');
  });

  it('lee la lista paginada con su total', async () => {
    const parties = new FakeParties({
      parties: {
        '1': Array.from({ length: 60 }, (_, i) => party(i + 1, `T${String(i).padStart(2, '0')}`)),
      },
    });
    const { client } = clientFor(parties.routes());
    const first = await fetchParties(client, {
      search: '',
      type: 'all',
      status: 'all',
      page: 1,
    });
    expect(first).toMatchObject({ count: 60, hasNext: true, hasPrevious: false });
    expect(first.results).toHaveLength(50);
    const second = await fetchParties(client, {
      search: '',
      type: 'all',
      status: 'all',
      page: 2,
    });
    expect(second).toMatchObject({ count: 60, hasNext: false, hasPrevious: true });
  });
});

describe('contrato de terceros: errores por campo', () => {
  it('lleva al campo los mensajes del servicio que lo nombran', () => {
    expect(
      parsePartyValidationErrors({ detail: 'Ya existe un tercero con el código CLI001.' }),
    ).toEqual({ fields: { code: 'Ya existe un tercero con el código CLI001.' }, general: [] });
    expect(
      parsePartyValidationErrors({ detail: 'Ya existe un tercero con el NIF GQ1.' }).fields,
    ).toEqual({ taxId: 'Ya existe un tercero con el NIF GQ1.' });
    expect(parsePartyValidationErrors({ detail: 'El email no es válido.' }).fields).toEqual({
      email: 'El email no es válido.',
    });
    expect(
      parsePartyValidationErrors({
        payment_term_days: ['Asegúrese de que este valor es menor o igual a 999.'],
      }).fields,
    ).toEqual({ paymentTermDays: 'Asegúrese de que este valor es menor o igual a 999.' });
    expect(parsePartyValidationErrors({ detail: 'Tu rol no permite esta acción.' })).toEqual({
      fields: {},
      general: ['Tu rol no permite esta acción.'],
    });
  });

  it('cada prefijo sigue existiendo en backend/apps/parties/services.py', () => {
    for (const [prefix] of PARTY_DETAIL_FIELD_PREFIXES) {
      expect(servicesPy, prefix).toContain(prefix);
    }
  });
});

describe('contrato de los informes por tercero', () => {
  const lines = [
    partyLine(1, 1, '2025-12-15', '1000', '0'),
    partyLine(1, 2, '2026-01-10', '250000', '0'),
    partyLine(1, 3, '2026-02-01', '0', '100000', { reversal_of_number: 'VE-2026-000002' }),
  ];

  async function report(url: string) {
    const parties = new FakeParties({ parties: { '1': sampleParties() }, lines: { '1': lines } });
    const { client } = clientFor(parties.routes());
    return client.request(url);
  }

  it('mapea el mayor: saldo inicial, líneas, totales y saldo final del servidor', async () => {
    const ledger = parsePartyLedger(
      await report(
        '/accounting/reports/party-ledger/?party=1&date_from=2026-01-01&date_to=2026-12-31',
      ),
    );
    expect(ledger.period).toEqual({ dateFrom: '2026-01-01', dateTo: '2026-12-31' });
    expect(ledger.openingBalance).toBe('1000');
    expect(ledger.totals).toEqual({ debit: '250000', credit: '100000' });
    expect(ledger.closingBalance).toBe('151000');
    expect(ledger.lines.map((l) => l.balance)).toEqual(['251000', '151000']);
    expect(ledger.lines[1]?.reversalOfNumber).toBe('VE-2026-000002');
    expect(ledger.page).toEqual({ count: 2, page: 1, pageSize: 100, numPages: 1 });
  });

  it('rechaza importes que no son texto decimal (nunca number)', async () => {
    const body = (await report(
      '/accounting/reports/party-ledger/?party=1&date_from=2026-01-01&date_to=2026-12-31',
    )) as Record<string, unknown>;
    expect(() => parsePartyLedger({ ...body, opening_balance: 1000 })).toThrow(ContractError);
    expect(() => parsePartyLedger({ ...body, closing_balance: '1e3' })).toThrow(ContractError);
    expect(() => parsePartyLedger({ ...body, currency: 'xaf' })).toThrow(ContractError);
  });

  it('mapea el balance por tercero con los totales del servidor', async () => {
    const balance = parsePartyBalancePage(
      await report('/accounting/reports/party-balance/?date_from=2026-01-01&date_to=2026-12-31'),
    );
    const row = defined(balance.rows[0]);
    expect(row.party.id).toBe('1');
    expect(row.accounts[0]).toMatchObject({ code: '411', amounts: { openingDebit: '1000' } });
    expect(row.totals).toEqual({
      openingDebit: '1000',
      openingCredit: '0',
      periodDebit: '250000',
      periodCredit: '100000',
      closingDebit: '151000',
      closingCredit: '0',
    });
  });
});

describe('findPartyBalance: localizar la fila del tercero', () => {
  function balanceBody(page: number, numPages: number, ids: number[]) {
    return {
      date_from: '2026-01-01',
      date_to: '2026-12-31',
      currency: 'XAF',
      last_posting_number: 1,
      last_registration_number: 1,
      generated_at: '2026-12-09T10:00:00+00:00',
      account_code: null,
      is_customer: true,
      is_supplier: false,
      include_zero: false,
      count: numPages * 2,
      page,
      page_size: PARTY_BALANCE_SCAN_PAGE_SIZE,
      num_pages: numPages,
      results: ids.map((id) => ({
        party: {
          id,
          code: '',
          name: `T${String(id)}`,
          tax_id: '',
          is_customer: true,
          is_supplier: false,
          is_active: true,
        },
        accounts: [],
        totals: {
          opening_debit: '0',
          opening_credit: '0',
          period_debit: '0',
          period_credit: '0',
          closing_debit: '0',
          closing_credit: '0',
        },
      })),
      totals: {
        opening_debit: '0',
        opening_credit: '0',
        period_debit: '0',
        period_credit: '0',
        closing_debit: '0',
        closing_credit: '0',
      },
      without_party: null,
    };
  }
  const target = { id: '7', isCustomer: true, isSupplier: false };
  const period = { dateFrom: '2026-01-01', dateTo: '2026-12-31' };
  const pageOf = (request: RecordedRequest) =>
    Number(new URL(request.url, 'http://x').searchParams.get('page'));

  it('pide filtrado por las marcas del tercero y con el tamaño máximo, hasta encontrarlo', async () => {
    const { client, requests } = clientFor({
      '/accounting/reports/party-balance/': (request) =>
        json(pageOf(request) === 1 ? balanceBody(1, 3, [1, 2]) : balanceBody(2, 3, [7, 8])),
    });
    const result = await findPartyBalance(client, target, period);
    expect(result.status).toBe('found');
    const calls = requests.filter((r) => r.url.includes('party-balance'));
    expect(calls).toHaveLength(2);
    const params = new URL(defined(calls[0]).url, 'http://x').searchParams;
    expect(Object.fromEntries(params)).toEqual({
      date_from: '2026-01-01',
      date_to: '2026-12-31',
      is_customer: 'true',
      is_supplier: 'false',
      page: '1',
      page_size: String(PARTY_BALANCE_SCAN_PAGE_SIZE),
    });
    expect(calls.every((r) => r.host === 'alfa.localhost:5173')).toBe(true);
  });

  it('si no aparece en ninguna página: sin saldo ni movimientos', async () => {
    const { client } = clientFor({
      '/accounting/reports/party-balance/': () => json(balanceBody(1, 1, [1, 2])),
    });
    expect((await findPartyBalance(client, target, period)).status).toBe('none');
  });

  it('se detiene en el tope de páginas', async () => {
    const { client, requests } = clientFor({
      '/accounting/reports/party-balance/': (request) =>
        json(balanceBody(pageOf(request), 99, [1])),
    });
    expect((await findPartyBalance(client, target, period)).status).toBe('tooMany');
    expect(requests.filter((r) => r.url.includes('party-balance'))).toHaveLength(
      PARTY_BALANCE_SCAN_MAX_PAGES,
    );
  });
});
