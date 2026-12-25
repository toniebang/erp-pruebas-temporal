/**
 * Fidelidad del backend falso de terceros (fakeParties.ts) frente a las reglas REALES de
 * backend/apps/parties (serializers.py, services.py, views.py) y de los informes
 * (backend/apps/accounting/report_views.py, reports.py, serializers.py).
 *
 * Cada prueba describe lo que hace el backend real. El último bloque comprueba que los
 * mensajes que devuelve el falso siguen escritos así en el código Python: si el backend
 * cambia un mensaje, las pruebas de pantalla dejarían de reflejarlo.
 */
import { describe, expect, it } from 'vitest';
import reportSerializersPy from '../../../backend/apps/accounting/serializers.py?raw';
import reportsPy from '../../../backend/apps/accounting/reports.py?raw';
import fieldsPy from '../../../backend/apps/core/fields.py?raw';
import idempotencyPy from '../../../backend/apps/core/idempotency.py?raw';
import partySerializersPy from '../../../backend/apps/parties/serializers.py?raw';
import partyServicesPy from '../../../backend/apps/parties/services.py?raw';
import { defined, hostFor, type RecordedRequest } from './fakeApi';
import { FakeParties, party, partyLine, sampleParties } from './fakeParties';

type Role = 'admin' | 'accountant' | 'viewer';

function call(
  fake: FakeParties,
  method: 'GET' | 'POST',
  url: string,
  body?: unknown,
  headers: Record<string, string> = {},
): Response {
  const routes = fake.routes();
  const path = url.split('?')[0] ?? url;
  const request: RecordedRequest = {
    url: `/api${url}`,
    method,
    headers,
    body: body === undefined ? null : JSON.stringify(body),
    host: hostFor('1'),
  };
  const segments = path.split('/').filter(Boolean);
  const route =
    routes[path] ??
    (segments[0] === 'parties' && segments.length === 2 ? routes['/parties/*/'] : undefined) ??
    routes['/parties/*/*/'];
  return defined(route)(request);
}

async function bodyOf(response: Response): Promise<Record<string, unknown>> {
  return (await response.json()) as Record<string, unknown>;
}

function fakeWith(role: Role = 'admin', lines = [partyLine(1, 1, '2026-03-01', '5000', '0')]) {
  return new FakeParties({
    parties: { '1': sampleParties() },
    lines: { '1': lines },
    roles: { '1': role },
  });
}

const VALID = { name: 'Nuevo', kind: 'company' };

describe('backend falso de terceros: lista', () => {
  it('ordena por razón social y filtra por marcas y estado (true | false)', async () => {
    const fake = fakeWith();
    const names = async (query: string) =>
      (
        (await bodyOf(call(fake, 'GET', `/parties/?${query}`)))['results'] as { name: string }[]
      ).map((p) => p.name);
    expect(await names('page=1')).toEqual([
      'Construcciones Malabo SA',
      'Distribuciones Bata SL',
      'Eyang Obiang, Pedro',
    ]);
    expect(await names('is_supplier=true')).toEqual([
      'Distribuciones Bata SL',
      'Eyang Obiang, Pedro',
    ]);
    expect(await names('is_customer=false&is_supplier=false')).toEqual([]);
    expect(await names('is_active=false')).toEqual(['Eyang Obiang, Pedro']);
  });

  it('busca en nombre, nombre comercial, código y NIF normalizado (sin espacios)', async () => {
    const fake = fakeWith();
    const count = async (search: string) =>
      (await bodyOf(call(fake, 'GET', `/parties/?search=${encodeURIComponent(search)}`)))['count'];
    expect(await count('comalsa')).toBe(1);
    expect(await count('prv0')).toBe(1);
    expect(await count('gq 6543')).toBe(1);
    expect(await count('nada')).toBe(0);
  });

  it('parámetros estrictos: desconocidos, repetidos y booleanos que no son true/false', async () => {
    const fake = fakeWith();
    expect(await bodyOf(call(fake, 'GET', '/parties/?kind=company'))).toEqual({
      kind: ['Parámetro no admitido.'],
    });
    expect(await bodyOf(call(fake, 'GET', '/parties/?page=1&page=2'))).toEqual({
      page: ['Parámetro repetido.'],
    });
    expect(await bodyOf(call(fake, 'GET', '/parties/?is_active=1'))).toEqual({
      is_active: ['Usa true o false.'],
    });
  });

  it('página inexistente: 404; búsqueda de más de 100 caracteres: 400', () => {
    const fake = fakeWith();
    expect(call(fake, 'GET', '/parties/?page=2').status).toBe(404);
    expect(call(fake, 'GET', `/parties/?search=${'x'.repeat(101)}`).status).toBe(400);
  });

  it('el lector recibe la ficha sin contacto ni el email de quien la creó (D-065)', async () => {
    const body = await bodyOf(call(fakeWith('viewer'), 'GET', '/parties/?page=1'));
    const first = (body['results'] as Record<string, unknown>[])[0] ?? {};
    for (const key of ['address', 'email', 'phone', 'notes', 'created_by_email']) {
      expect(first).not.toHaveProperty(key);
    }
    expect(first).toHaveProperty('city', 'Malabo');
  });
});

describe('backend falso de terceros: alta y edición', () => {
  it.each<Role>(['viewer'])('el rol %s recibe 403 al crear, editar o desactivar', (role) => {
    const fake = fakeWith(role);
    expect(call(fake, 'POST', '/parties/', VALID).status).toBe(403);
    // CompanyRolePermission deniega antes de buscar el tercero (403, no 404).
    expect(call(fake, 'POST', '/parties/99999/edit/', { city: 'x' }).status).toBe(403);
    expect(call(fake, 'POST', '/parties/99999/deactivate/').status).toBe(403);
  });

  it('el contador sí crea (MANAGE_PARTY_ROLES)', () => {
    expect(call(fakeWith('accountant'), 'POST', '/parties/', VALID).status).toBe(201);
  });

  it('nombre y tipo obligatorios: «Este campo es obligatorio.»', async () => {
    const response = call(fakeWith(), 'POST', '/parties/', {});
    expect(response.status).toBe(400);
    expect(await bodyOf(response)).toEqual({
      name: ['Este campo es obligatorio.'],
      kind: ['Este campo es obligatorio.'],
    });
  });

  it('campos desconocidos, tipo no válido y plazo fuera de rango (serializer)', async () => {
    const fake = fakeWith();
    expect(await bodyOf(call(fake, 'POST', '/parties/', { ...VALID, vat: 'x' }))).toEqual({
      vat: ['Campo no admitido.'],
    });
    expect(await bodyOf(call(fake, 'POST', '/parties/', { ...VALID, kind: 'entity' }))).toEqual({
      kind: ['Tipo no válido: usa company o individual.'],
    });
    expect(
      await bodyOf(call(fake, 'POST', '/parties/', { ...VALID, payment_term_days: 1000 })),
    ).toEqual({ payment_term_days: ['Asegúrese de que este valor es menor o igual a 999.'] });
    expect(
      await bodyOf(call(fake, 'POST', '/parties/', { ...VALID, payment_term_days: '30' })),
    ).toEqual({ payment_term_days: ['El plazo de pago debe ser un número entero de días.'] });
  });

  it('normaliza código, NIF y país como el servicio', async () => {
    const body = await bodyOf(
      call(fakeWith(), 'POST', '/parties/', {
        ...VALID,
        code: ' cli-9 ',
        tax_id: ' gq 99 88 ',
        country: 'cm',
        name: '  Nuevo  ',
      }),
    );
    expect(body).toMatchObject({ code: 'CLI-9', tax_id: 'GQ9988', country: 'CM', name: 'Nuevo' });
  });

  it('reglas del servicio con su mensaje (detail): código, NIF, país, email, repetidos', async () => {
    const fake = fakeWith();
    const detail = async (body: Record<string, unknown>) =>
      (await bodyOf(call(fake, 'POST', '/parties/', { ...VALID, ...body })))['detail'];
    expect(await detail({ code: 'ñ1' })).toMatch(/^El código del tercero tiene de 1 a 20/);
    expect(await detail({ tax_id: 'GQ€1' })).toMatch(/^El NIF solo puede contener/);
    expect(await detail({ country: 'XX' })).toBe(
      'El país debe ser un código ISO 3166-1 de 2 letras (p. ej. GQ).',
    );
    expect(await detail({ email: 'no-es-email' })).toBe('El email no es válido.');
    expect(await detail({ code: 'cli001' })).toBe('Ya existe un tercero con el código CLI001.');
    expect(await detail({ tax_id: 'gq 123456' })).toBe('Ya existe un tercero con el NIF GQ123456.');
    expect(await detail({ name: '   ' })).toBe('La razón social o nombre es obligatorio.');
    expect(await detail({ city: 'x'.repeat(101) })).toBe(
      'La ciudad admite como máximo 100 caracteres.',
    );
  });

  it('Idempotency-Key: misma clave y contenido, mismo tercero; otro contenido, 422', async () => {
    const fake = fakeWith();
    const headers = { 'idempotency-key': 'k1' };
    const first = await bodyOf(call(fake, 'POST', '/parties/', VALID, headers));
    const again = call(fake, 'POST', '/parties/', VALID, headers);
    expect(again.status).toBe(201);
    expect(again.headers.get('Idempotent-Replayed')).toBe('true');
    expect((await bodyOf(again))['id']).toBe(first['id']);
    expect(fake.parties.get('1')?.filter((p) => p.name === 'Nuevo')).toHaveLength(1);
    expect(call(fake, 'POST', '/parties/', { ...VALID, city: 'Bata' }, headers).status).toBe(422);
    expect(
      call(fake, 'POST', '/parties/', VALID, { 'idempotency-key': 'con espacio' }).status,
    ).toBe(400);
  });

  it('editar: solo lo indicado; vacío -> non_field_errors; NIF repetido de otro tercero', async () => {
    const fake = fakeWith();
    const edited = await bodyOf(call(fake, 'POST', '/parties/1/edit/', { city: 'Bata' }));
    expect(edited).toMatchObject({
      city: 'Bata',
      name: 'Construcciones Malabo SA',
      code: 'CLI001',
    });
    expect(await bodyOf(call(fake, 'POST', '/parties/1/edit/', {}))).toEqual({
      non_field_errors: ['Indica al menos un campo que cambiar.'],
    });
    expect(
      (await bodyOf(call(fake, 'POST', '/parties/1/edit/', { tax_id: 'GQ654321' })))['detail'],
    ).toBe('Ya existe un tercero con el NIF GQ654321.');
    // Su propio NIF no cuenta como repetido.
    expect(call(fake, 'POST', '/parties/1/edit/', { tax_id: 'GQ123456' }).status).toBe(200);
    expect(call(fake, 'POST', '/parties/999/edit/', { city: 'x' }).status).toBe(404);
  });
});

describe('backend falso de terceros: activar y desactivar', () => {
  it('desactivar con saldo: 400 con la cuenta y el saldo (moneda base)', async () => {
    const response = call(fakeWith(), 'POST', '/parties/1/deactivate/');
    expect(response.status).toBe(400);
    expect((await bodyOf(response))['detail']).toBe(
      'El tercero CLI001 Construcciones Malabo SA tiene saldo en la cuenta 411 (5000): no se puede desactivar hasta saldarlo.',
    );
  });

  it('desactivar con saldo cero y reactivar sin comprobar saldo', async () => {
    const fake = fakeWith('admin', [
      partyLine(1, 1, '2026-03-01', '5000', '0'),
      partyLine(1, 2, '2026-03-02', '0', '5000'),
    ]);
    expect((await bodyOf(call(fake, 'POST', '/parties/1/deactivate/')))['is_active']).toBe(false);
    expect((await bodyOf(call(fake, 'POST', '/parties/1/activate/')))['is_active']).toBe(true);
  });

  it('las acciones no admiten cuerpo (EmptyBodySerializer)', async () => {
    expect(
      await bodyOf(call(fakeWith(), 'POST', '/parties/2/deactivate/', { force: true })),
    ).toEqual({ force: ['Campo no admitido.'] });
  });
});

describe('backend falso de terceros: informes', () => {
  const lines = [
    partyLine(1, 1, '2025-11-01', '1000', '0'),
    partyLine(1, 2, '2026-01-05', '200', '0'),
    partyLine(1, 3, '2026-01-05', '0', '50', {
      account: 9,
      account_code: '4191',
      account_name: 'Anticipos',
    }),
    partyLine(2, 4, '2026-02-01', '0', '700', {
      account: 8,
      account_code: '401',
      account_name: 'Proveedores',
    }),
  ];
  const fake = () => new FakeParties({ parties: { '1': sampleParties() }, lines: { '1': lines } });
  const ledger = (query: string) =>
    call(fake(), 'GET', `/accounting/reports/party-ledger/?${query}`);
  const balance = (query: string) =>
    call(fake(), 'GET', `/accounting/reports/party-balance/?${query}`);

  it('mayor: saldo inicial antes del periodo, acumulado, totales y saldo final', async () => {
    const body = await bodyOf(ledger('party=1&date_from=2026-01-01&date_to=2026-12-31'));
    expect(body).toMatchObject({
      opening_balance: '1000',
      totals: { debit: '200', credit: '50' },
      closing_balance: '1150',
      count: 2,
      num_pages: 1,
      account: null,
      party: { id: 1, code: 'CLI001' },
    });
    expect((body['results'] as { balance: string }[]).map((l) => l.balance)).toEqual([
      '1200',
      '1150',
    ]);
  });

  it('mayor: party obligatorio, fechas estrictas, orden de fechas, tercero ajeno y página', async () => {
    expect(await bodyOf(ledger('date_from=2026-01-01'))).toEqual({
      party: ['Este campo es requerido.'],
    });
    expect(ledger('party=1&date_from=2026-1-1').status).toBe(400);
    expect(
      (await bodyOf(ledger('party=1&date_from=2026-02-01&date_to=2026-01-01')))['detail'],
    ).toBe('La fecha inicial (date_from) no puede ser posterior a la final (date_to).');
    expect(ledger('party=999').status).toBe(404);
    expect(ledger('party=1&date_from=2026-01-01&date_to=2026-12-31&page=2').status).toBe(404);
    expect(ledger('party=1&page_size=501').status).toBe(400);
  });

  it('mayor en EUR: importes con 2 decimales', async () => {
    const eur = new FakeParties({
      parties: { '1': sampleParties() },
      lines: { '1': [partyLine(1, 1, '2026-01-05', '12.5', '0')] },
      currencies: { '1': 'EUR' },
    });
    const body = await bodyOf(
      call(
        eur,
        'GET',
        '/accounting/reports/party-ledger/?party=1&date_from=2026-01-01&date_to=2026-12-31',
      ),
    );
    expect(body).toMatchObject({
      currency: 'EUR',
      opening_balance: '0.00',
      closing_balance: '12.50',
    });
  });

  it('balance: por tercero y cuenta, sin compensar, con totales; filtra por marcas', async () => {
    const body = await bodyOf(balance('date_from=2026-01-01&date_to=2026-12-31'));
    const rows = body['results'] as {
      party: { id: number };
      accounts: { code: string }[];
      totals: Record<string, string>;
    }[];
    expect(rows.map((r) => r.party.id)).toEqual([1, 2]);
    expect(rows[0]?.accounts.map((a) => a.code)).toEqual(['411', '4191']);
    expect(rows[0]?.totals).toEqual({
      opening_debit: '1000',
      opening_credit: '0',
      period_debit: '200',
      period_credit: '50',
      closing_debit: '1200',
      closing_credit: '50',
    });
    const suppliers = await bodyOf(balance('is_customer=false&is_supplier=true'));
    expect((suppliers['results'] as { party: { id: number } }[]).map((r) => r.party.id)).toEqual([
      2,
    ]);
    expect(suppliers['without_party']).toBeNull();
  });

  it('balance: include_zero muestra los terceros del filtro sin líneas', async () => {
    const body = await bodyOf(balance('include_zero=true&date_from=2026-01-01&date_to=2026-12-31'));
    expect((body['results'] as unknown[]).length).toBe(3);
    expect(balance('page_size=0').status).toBe(400);
    expect(balance('party=1').status).toBe(400);
  });

  it('un tercero de otra empresa no aparece: la empresa es la del Host', () => {
    const two = new FakeParties({
      parties: { '1': sampleParties(), '2': [party(50, 'Otra')] },
      lines: { '1': lines },
    });
    const routes = two.routes();
    const response = defined(routes['/accounting/reports/party-ledger/'])({
      url: '/api/accounting/reports/party-ledger/?party=1',
      method: 'GET',
      headers: {},
      body: null,
      host: hostFor('2'),
    });
    expect(response.status).toBe(404);
  });

  it('X-Company no cuenta (ya no existe): manda el Host', async () => {
    const two = new FakeParties({ parties: { '1': sampleParties(), '2': [party(50, 'Otra')] } });
    const routes = two.routes();
    const response = defined(routes['/parties/'])({
      url: '/api/parties/?page=1',
      method: 'GET',
      headers: { 'x-company': '1' },
      body: null,
      host: hostFor('2'),
    });
    const names = ((await bodyOf(response))['results'] as { name: string }[]).map((p) => p.name);
    expect(names).toEqual(['Otra']);
  });

  it.each(['localhost:5173', 'www.localhost:5173', 'otra.localhost', 'alfa.beta-sarl.localhost'])(
    'en un Host sin empresa (%s) responde 401, como el backend',
    (host) => {
      const routes = new FakeParties({ parties: { '1': sampleParties() } }).routes();
      const response = defined(routes['/parties/'])({
        url: '/api/parties/?page=1',
        method: 'GET',
        headers: {},
        body: null,
        host,
      });
      expect(response.status).toBe(401);
    },
  );
});

describe('backend falso de terceros: los mensajes siguen siendo los del backend', () => {
  it.each([
    ['Ya existe un tercero con el código', partyServicesPy],
    ['Ya existe un tercero con el NIF', partyServicesPy],
    ['El país debe ser un código ISO 3166-1 de 2 letras (p. ej. GQ).', partyServicesPy],
    ['El email no es válido.', partyServicesPy],
    // El backend compone el mensaje con la etiqueta (por defecto «El plazo de pago»).
    ['label: str = "El plazo de pago"', partyServicesPy],
    ['{label} debe estar entre 0 y {PAYMENT_TERM_MAX_DAYS} días.', partyServicesPy],
    ['tiene saldo en la cuenta', partyServicesPy],
    ['no se puede desactivar hasta saldarlo.', partyServicesPy],
    ['"El NIF solo puede contener letras sin acentos, dígitos y signos ASCII "', partyServicesPy],
    ['"La ciudad"', partyServicesPy],
    ['admite como máximo', partyServicesPy],
    ['Este campo es obligatorio.', partySerializersPy],
    ['Indica al menos un campo que cambiar.', partySerializersPy],
    ['Tipo no válido: usa company o individual.', partySerializersPy],
    ['El plazo de pago debe ser un número entero de días.', partySerializersPy],
    ['La fecha inicial (date_from) no puede ser posterior a la final (date_to).', reportsPy],
    ['no existe: hay', reportsPy],
    ['Fecha no válida: usa el formato AAAA-MM-DD (p. ej. 2026-03-31).', fieldsPy],
    ['El id del tercero debe ser un entero.', reportSerializersPy],
    ['PARTY_BALANCE_MAX_PAGE_SIZE', reportSerializersPy],
    ['PARTY_BALANCE_MAX_PAGE_SIZE = 500', reportsPy],
    ['ya se usó en las últimas 24 horas con una petición distinta.', idempotencyPy],
  ])('«%s»', (message, source) => {
    expect(source).toContain(message);
  });
});
