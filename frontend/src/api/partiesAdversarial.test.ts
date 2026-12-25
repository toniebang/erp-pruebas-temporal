/**
 * Pruebas adversariales de la sesión F3 (Terceros) sin pantalla: Retry-After raros,
 * edición sin cambios reales, búsqueda con caracteres especiales, localización del
 * saldo (tope de páginas y carrera entre páginas), longitudes Unicode e importes
 * extremos. Los defectos que encontraron (antes marcados con `it.fails`) ya están
 * corregidos: si una de estas pruebas falla, ha vuelto el defecto.
 */
import { describe, expect, it } from 'vitest';
import i18n from '../i18n';
import {
  normalizeCode,
  normalizeTaxId,
  validatePartyForm,
  EMPTY_PARTY_FORM,
} from '../parties/partyForm';
import { formToInput, partyToFormValues } from '../parties/partyForm';
import {
  createFakeFetch,
  defined,
  hostFor,
  json,
  type RecordedRequest,
  TEST_COMPANIES,
  type TestCompanyId,
} from '../test/fakeApi';
import { FakeParties, party, partyLine, sampleParties } from '../test/fakeParties';
import { retryDelay, shouldRetry } from '../data/queryClient';
import { ApiClient } from './client';
import { parseParty, parsePartyLedger, partyEditBody, partyListParams } from './contract';
import { ApiError, parseRetryAfter } from './errors';
import {
  fetchParties,
  fetchParty,
  fetchPartyLedger,
  findPartyBalance,
  isPartyId,
  PARTY_BALANCE_SCAN_MAX_PAGES,
} from './parties';

function clientFor(routes: Parameters<typeof createFakeFetch>[0], company: TestCompanyId = '1') {
  const fetch = createFakeFetch(
    { '/auth/refresh/': () => json({ access: 'A' }), ...routes },
    { host: hostFor(company) },
  );
  const tenant = TEST_COMPANIES[company].subdomain;
  return {
    client: new ApiClient({ tenant, fetch: fetch.fetch, locks: null, channel: null }),
    ...fetch,
  };
}

const t = i18n.t.bind(i18n);

describe('Retry-After raros (429/503)', () => {
  const NOW = Date.parse('2026-12-09T10:00:00Z');

  it('Retry-After 0: se reintenta, pero tras la espera mínima de 1 s', () => {
    expect(parseRetryAfter('0', NOW)).toBe(0);
    const error = new ApiError('rateLimited', { retryAfterSeconds: 0 });
    expect(shouldRetry(0, error)).toBe(true);
    expect(retryDelay(1, error)).toBe(1000);
  });

  it('fechas HTTP en los tres formatos de RFC 9110 (y nada más)', () => {
    expect(parseRetryAfter('Wednesday, 09-Dec-26 10:00:30 GMT', NOW)).toBe(30);
    expect(parseRetryAfter('Wed Dec  9 10:00:30 2026', NOW)).toBe(30);
    // Formatos que Date.parse admitiría pero Retry-After no.
    expect(parseRetryAfter('2026-12-09T10:00:30Z', NOW)).toBeNull();
    expect(parseRetryAfter('Wed, 09 Dec 2026 10:00:30 +0000', NOW)).toBeNull();
    expect(parseRetryAfter('2.5', NOW)).toBeNull();
    expect(parseRetryAfter('+5', NOW)).toBeNull();
    expect(parseRetryAfter('1e3', NOW)).toBeNull();
  });

  it('Retry-After mayor de 60 s: no se reintenta solo', () => {
    expect(parseRetryAfter('61', NOW)).toBe(61);
    expect(shouldRetry(0, new ApiError('rateLimited', { retryAfterSeconds: 61 }))).toBe(false);
    const huge = parseRetryAfter('99999999999999999999999', NOW);
    expect(shouldRetry(0, new ApiError('rateLimited', { retryAfterSeconds: huge }))).toBe(false);
  });

  it('Retry-After como fecha HTTP: futura en segundos, pasada como 0', () => {
    expect(parseRetryAfter('Wed, 09 Dec 2026 10:00:30 GMT', NOW)).toBe(30);
    expect(parseRetryAfter('Wed, 09 Dec 2026 10:05:00 GMT', NOW)).toBe(300);
    expect(parseRetryAfter('Wed, 21 Oct 2015 07:28:00 GMT', NOW)).toBe(0);
    // Fecha a más de un minuto: no se reintenta solo.
    const far = parseRetryAfter('Wed, 09 Dec 2026 10:05:00 GMT', NOW);
    expect(shouldRetry(0, new ApiError('rateLimited', { retryAfterSeconds: far }))).toBe(false);
  });

  it('Retry-After vacío, con espacios o texto: se ignora (null)', () => {
    expect(parseRetryAfter('', NOW)).toBeNull();
    expect(parseRetryAfter('   ', NOW)).toBeNull();
    expect(parseRetryAfter('pronto', NOW)).toBeNull();
    expect(parseRetryAfter(' 30 ', NOW)).toBe(30);
  });

  // Antes Date.parse de V8 aceptaba «-5» o «1.5» como fechas del año 2001 y daba 0
  // (reintentos inmediatos contra un servidor saturado).
  it('Retry-After negativo o decimal: no válido (null), no «reintenta ya»', () => {
    expect(parseRetryAfter('-5', NOW)).toBeNull();
    expect(parseRetryAfter('1.5', NOW)).toBeNull();
  });
});

describe('Edición: sin cambios reales no se envía nada', () => {
  const current = parseParty(new FakeParties().serialize(defined(sampleParties()[0]), 'admin'));

  it('código en minúsculas, NIF con espacios y nombre con espacios sobrantes = sin cambios', () => {
    const values = {
      ...partyToFormValues(current),
      code: ' cli001 ',
      taxId: 'gq 123\u00a0456',
      name: `  ${current.name}\t`,
      city: `${current.city}  `,
      email: ` ${current.contact?.email ?? ''} `,
    };
    expect(validatePartyForm(values, t, true)).toEqual({});
    expect(partyEditBody(current, formToInput(values, true))).toEqual({});
  });

  it('un cambio real solo envía ese campo, ya normalizado', () => {
    const values = { ...partyToFormValues(current), taxId: 'gq 999', paymentTermDays: '007' };
    expect(partyEditBody(current, formToInput(values, true))).toEqual({
      tax_id: 'GQ999',
      payment_term_days: 7,
    });
  });

  it('vaciar el plazo de pago envía null (lo quita), no 0', () => {
    const values = { ...partyToFormValues(current), paymentTermDays: '   ' };
    expect(partyEditBody(current, formToInput(values, true))).toEqual({ payment_term_days: null });
  });

  it('normaliza como el servidor: ß y letras no ASCII no se pasan a mayúsculas', () => {
    expect(normalizeCode('straße')).toBe('straße');
    expect(normalizeTaxId('gq ß 1')).toBe('gqß1');
  });
});

describe('Validación del formulario frente a las longitudes del backend (Python cuenta caracteres)', () => {
  // Python `len()` cuenta puntos de código; JavaScript `.length`, unidades UTF-16. Un
  // emoji (fuera del plano básico) es 1 carácter para el backend y 2 para el navegador.
  const emojiName = '😀'.repeat(150); // 150 caracteres: el backend admite hasta 200.

  // El formulario no rechaza un nombre que el backend acepta (150 < 200).
  it('un nombre de 150 emojis (150 caracteres) no da «demasiado largo»', () => {
    const values = { ...EMPTY_PARTY_FORM, kind: 'company' as const, name: emojiName };
    expect(validatePartyForm(values, t, true).name).toBeUndefined();
  });

  // El backend falso cuenta como el real (puntos de código).
  it('backend falso: crea un tercero con 150 emojis de nombre, como el real', () => {
    const fake = new FakeParties({ parties: { '1': [] } });
    const response = defined(fake.routes()['/parties/'])({
      url: '/api/parties/',
      method: 'POST',
      headers: {},
      body: JSON.stringify({ name: emojiName, kind: 'company' }),
      host: hostFor('1'),
    });
    expect(response.status).toBe(201);
  });

  // Como el real, el falso rechaza con 400 los caracteres de control e invisibles en
  // `search` (no_control_chars: tabulador, U+200B...).
  it('backend falso: búsqueda con un espacio de ancho cero da 400, como el real', () => {
    const fake = new FakeParties({ parties: { '1': sampleParties() } });
    const response = defined(fake.routes()['/parties/'])({
      url: `/api/parties/?${new URLSearchParams({ search: 'Bata\u200b', page: '1' }).toString()}`,
      method: 'GET',
      headers: {},
      body: null,
      host: hostFor('1'),
    });
    expect(response.status).toBe(400);
  });
});

describe('Búsqueda con caracteres especiales', () => {
  const special = ['%', '_', '&page=2', '#x', '?a=b', '+', "O'Brien", '"<b>', '\\', '%25'];

  it.each(special)('«%s» viaja codificada y llega tal cual al servidor', (search) => {
    const params = partyListParams({ search, type: 'all', status: 'all', page: 1 });
    const back = new URLSearchParams(params.toString());
    expect(back.getAll('search')).toEqual([search]);
    expect(back.getAll('page')).toEqual(['1']);
  });

  it('«%» y «_» son literales (como icontains de Django), no comodines', async () => {
    const fake = new FakeParties({
      parties: {
        '1': [party(1, 'Descuento 50% SL'), party(2, 'Otro_Nombre SA'), party(3, 'Normal SA')],
      },
    });
    const { client } = clientFor(fake.routes());
    const percent = await fetchParties(client, {
      search: '%',
      type: 'all',
      status: 'all',
      page: 1,
    });
    expect(percent.results.map((p) => p.name)).toEqual(['Descuento 50% SL']);
    const underscore = await fetchParties(client, {
      search: '_',
      type: 'all',
      status: 'all',
      page: 1,
    });
    expect(underscore.results.map((p) => p.name)).toEqual(['Otro_Nombre SA']);
  });
});

describe('Saldo del tercero: recorrido de party-balance', () => {
  const period = { dateFrom: '2026-01-01', dateTo: '2026-12-31' };
  const zero = {
    opening_debit: '0',
    opening_credit: '0',
    period_debit: '0',
    period_credit: '0',
    closing_debit: '0',
    closing_credit: '0',
  };
  const row = (id: number) => ({
    party: {
      id,
      code: '',
      name: `T${String(id).padStart(5, '0')}`,
      tax_id: '',
      is_customer: true,
      is_supplier: false,
      is_active: true,
    },
    accounts: [{ account: 3, code: '411', name: 'Clientes', ...zero, period_debit: '1' }],
    totals: { ...zero, period_debit: '1' },
  });
  const body = (ids: number[], page: number, count: number, pageSize: number) => ({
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
    count,
    page,
    page_size: pageSize,
    num_pages: Math.max(1, Math.ceil(count / pageSize)),
    results: ids.map(row),
    totals: zero,
    without_party: null,
  });
  const pageOf = (request: RecordedRequest) =>
    Number(new URL(request.url, 'http://x').searchParams.get('page'));

  it('lo encuentra en la página 5 (la última que se mira)', async () => {
    const { client, requests } = clientFor({
      '/accounting/reports/party-balance/': (request) => {
        const page = pageOf(request);
        return json(body(page === 5 ? [7] : [100 + page], page, 30 * 500, 500));
      },
    });
    const result = await findPartyBalance(
      client,
      { id: '7', isCustomer: true, isSupplier: false },
      period,
    );
    expect(result.status).toBe('found');
    expect(requests.filter((r) => r.url.includes('party-balance'))).toHaveLength(5);
  });

  it('no aparece en 5 páginas y hay más: «demasiados», sin pedir la 6', async () => {
    const { client, requests } = clientFor({
      '/accounting/reports/party-balance/': (request) =>
        json(body([100 + pageOf(request)], pageOf(request), 11 * 500, 500)),
    });
    const result = await findPartyBalance(
      client,
      { id: '7', isCustomer: true, isSupplier: false },
      period,
    );
    expect(result.status).toBe('tooMany');
    const pages = requests.filter((r) => r.url.includes('party-balance')).map(pageOf);
    expect(pages).toEqual(Array.from({ length: PARTY_BALANCE_SCAN_MAX_PAGES }, (_, i) => i + 1));
  });

  it('un 404 a mitad del recorrido (las páginas han cambiado) es un error, no «sin saldo»', async () => {
    const { client } = clientFor({
      '/accounting/reports/party-balance/': (request) =>
        pageOf(request) === 1
          ? json(body([1, 2], 1, 1000, 500))
          : json({ detail: 'La página 2 no existe: hay 1.' }, 404),
    });
    await expect(
      findPartyBalance(client, { id: '7', isCustomer: true, isSupplier: false }, period),
    ).rejects.toMatchObject({ kind: 'notFound' });
  });

  // Carrera: el backend no filtra party-balance por tercero y cada página es una
  // petición distinta. Si entre la página 1 y la 2 otro usuario quita la marca «cliente»
  // a un tercero anterior en el orden, el buscado pasa de la primera fila de la página 2
  // a la última de la página 1 (ya leída). Al cambiar `count`, se empieza de nuevo.
  it('si el informe cambia entre páginas, no concluye «sin saldo» por error', async () => {
    const pageSize = 500;
    // 1001 terceros: el buscado (id 7) es el 501.º, primera fila de la página 2.
    const before = Array.from({ length: 500 }, (_, i) => 1000 + i);
    const after = Array.from({ length: 500 }, (_, i) => 2000 + i);
    let calls = 0;
    const { client } = clientFor({
      '/accounting/reports/party-balance/': (request) => {
        calls += 1;
        const page = pageOf(request);
        if (calls === 1) return json(body(before, 1, 1001, pageSize));
        // Desde aquí uno de los 500 primeros ya no cumple el filtro: el 7 sube a la página 1.
        const now = [...before.slice(1), 7, ...after];
        return json(body(now.slice((page - 1) * pageSize, page * pageSize), page, 1000, pageSize));
      },
    });
    const result = await findPartyBalance(
      client,
      { id: '7', isCustomer: true, isSupplier: false },
      period,
    );
    expect(result.status).not.toBe('none');
    expect(result.status).toBe('found');
  });

  it('si cambia entre páginas también al empezar de nuevo: «no se pudo determinar»', async () => {
    let calls = 0;
    const { client, requests } = clientFor({
      '/accounting/reports/party-balance/': (request) => {
        calls += 1;
        const page = pageOf(request);
        // Cada petición ve un informe distinto (asientos nuevos sin parar).
        return json({
          ...body([100 + page], page, 3 * 500, 500),
          last_posting_number: calls,
          last_registration_number: calls,
        });
      },
    });
    const result = await findPartyBalance(
      client,
      { id: '7', isCustomer: true, isSupplier: false },
      period,
    );
    expect(result.status).toBe('unstable');
    // Dos recorridos (el original y uno nuevo), cada uno cortado en la página 2.
    expect(requests.filter((r) => r.url.includes('party-balance')).map(pageOf)).toEqual([
      1, 2, 1, 2,
    ]);
  });

  it('asientos nuevos entre páginas (otro last_registration_number): empieza de nuevo', async () => {
    let calls = 0;
    const { client, requests } = clientFor({
      '/accounting/reports/party-balance/': (request) => {
        calls += 1;
        const page = pageOf(request);
        const registration = calls === 1 ? 1 : 2;
        return json({
          ...body(page === 2 ? [] : [100 + page], page, 2 * 500, 500),
          last_posting_number: registration,
          last_registration_number: registration,
        });
      },
    });
    const result = await findPartyBalance(
      client,
      { id: '7', isCustomer: true, isSupplier: false },
      period,
    );
    expect(result.status).toBe('none');
    expect(requests.filter((r) => r.url.includes('party-balance')).map(pageOf)).toEqual([
      1, 2, 1, 2,
    ]);
  });
});

describe('Id de tercero en las URL de la API', () => {
  it.each(['abc', '0', '007', '-1', '1.5', '..%2F..%2Fme', '../me', '', ' 1'])(
    '«%s» no es un id: no se construye la URL ni se pide nada',
    async (bad) => {
      const { client, requests } = clientFor({});
      expect(isPartyId(bad)).toBe(false);
      await expect(fetchParty(client, bad)).rejects.toThrow('Id de tercero no válido');
      await expect(
        fetchPartyLedger(client, bad, {
          dateFrom: '2026-01-01',
          dateTo: '2026-12-31',
          page: 1,
        }),
      ).rejects.toThrow('Id de tercero no válido');
      expect(requests.filter((r) => !r.url.startsWith('/api/auth/'))).toEqual([]);
    },
  );

  it('un id válido sí se pide', () => {
    expect(isPartyId('1')).toBe(true);
    expect(isPartyId('1234567890')).toBe(true);
  });
});

describe('Importes extremos en los informes (texto decimal, nunca number)', () => {
  it('mayor en EUR con importes enormes, negativos y con decimales: exactos', async () => {
    const big = '999999999999999999.99';
    const fake = new FakeParties({
      parties: { '2': [party(20, 'Cliente EUR', { is_customer: true })] },
      lines: {
        '2': [
          partyLine(20, 1, '2025-06-01', '0', '0.01'),
          partyLine(20, 2, '2026-01-02', big, '0'),
          partyLine(20, 3, '2026-01-03', '0', '1000000000000000000.00'),
        ],
      },
      currencies: { '2': 'EUR' },
    });
    const { client } = clientFor(fake.routes(), '2');
    const { fetchPartyLedger } = await import('./parties');
    const ledger = await fetchPartyLedger(client, '20', { ...period(), page: 1 });
    expect(ledger.openingBalance).toBe('-0.01');
    expect(ledger.lines.map((l) => [l.debit, l.credit, l.balance])).toEqual([
      [big, '0.00', '999999999999999999.98'],
      ['0.00', '1000000000000000000.00', '-0.02'],
    ]);
    expect(ledger.totals).toEqual({ debit: big, credit: '1000000000000000000.00' });
    expect(ledger.closingBalance).toBe('-0.02');
  });

  it('rechaza importes en notación científica o como número JSON', () => {
    const base = {
      date_from: '2026-01-01',
      date_to: '2026-12-31',
      currency: 'EUR',
      party: {
        id: 1,
        code: '',
        name: 'X',
        tax_id: '',
        is_customer: true,
        is_supplier: false,
        is_active: true,
      },
      opening_balance: '0.00',
      totals: { debit: '1e21', credit: '0.00' },
      closing_balance: '0.00',
      count: 0,
      page: 1,
      page_size: 100,
      num_pages: 1,
      results: [],
    };
    expect(() => parsePartyLedger(base)).toThrow(/importe decimal/);
    expect(() => parsePartyLedger({ ...base, totals: { debit: 1.5, credit: '0.00' } })).toThrow();
  });

  function period() {
    return { dateFrom: '2026-01-01', dateTo: '2026-12-31' };
  }
});
