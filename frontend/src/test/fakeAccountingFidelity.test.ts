/**
 * Fidelidad del backend falso (fakeAccounting.ts) frente a las reglas REALES de
 * backend/apps/accounting (serializers.py, services.py, views.py).
 *
 * Cada prueba describe lo que hace el backend real. El segundo bloque recoge las 14
 * divergencias que tenía el falso (antes marcadas con `it.fails`), ya corregidas: si
 * alguna vuelve a fallar, las pruebas de pantalla que se apoyan en el falso dejarían de
 * detectar ese comportamiento del servidor.
 */
import { describe, expect, it, onTestFinished, vi } from 'vitest';
import { account, closeDeadline, FakeAccounting, fiscalYear, sampleChart } from './fakeAccounting';
import { defined, hostFor, type RecordedRequest, type TestCompanyId } from './fakeApi';

type Role = 'admin' | 'accountant' | 'viewer';

function call(
  fake: FakeAccounting,
  method: 'GET' | 'POST',
  url: string,
  body?: unknown,
  company: TestCompanyId = '1',
  headers: Record<string, string> = {},
): Response {
  const routes = fake.routes();
  const path = url.split('?')[0] ?? url;
  const request: RecordedRequest = {
    url: `/api${url}`,
    method,
    headers,
    body: body === undefined ? null : JSON.stringify(body),
    host: hostFor(company),
  };
  const exact = routes[path];
  if (exact) return exact(request);
  if (path.endsWith('/complete-template/')) {
    return defined(routes['/accounting/accounts/complete-template/'])(request);
  }
  if (path.endsWith('/load-template/')) {
    return defined(routes['/accounting/accounts/load-template/'])(request);
  }
  return defined(routes['/accounting/accounts/*/*/'])(request);
}

async function bodyOf(response: Response): Promise<Record<string, unknown>> {
  return (await response.json()) as Record<string, unknown>;
}

function fakeWith(role: Role, accounts = sampleChart()) {
  return new FakeAccounting({ accounts: { '1': accounts }, roles: { '1': role } });
}

describe('backend falso: reglas que SÍ reproduce', () => {
  it('desactivar una cuenta con subcuentas activas: 400 con las subcuentas', async () => {
    const response = call(fakeWith('admin'), 'POST', '/accounting/accounts/1/deactivate/');
    expect(response.status).toBe(400);
    expect((await bodyOf(response))['detail']).toMatch(/subcuentas activas \(41\)/);
  });

  it('desactivar el padre cuando todas sus hijas ya están desactivadas: 200', async () => {
    const fake = fakeWith('admin', [
      account(1, '6', 'Gastos'),
      account(2, '60', 'Compras', { parent: 1, is_active: false }),
    ]);
    const response = call(fake, 'POST', '/accounting/accounts/1/deactivate/');
    expect(response.status).toBe(200);
    expect((await bodyOf(response))['is_active']).toBe(false);
  });

  it('reactivar una subcuenta con el padre desactivado: 400', () => {
    const fake = fakeWith('admin', [
      account(1, '6', 'Gastos', { is_active: false }),
      account(2, '60', 'Compras', { parent: 1, is_active: false }),
    ]);
    const response = call(fake, 'POST', '/accounting/accounts/2/activate/');
    expect(response.status).toBe(400);
  });

  it('crear subcuenta bajo un padre desactivado: 400', () => {
    const response = call(fakeWith('admin'), 'POST', '/accounting/accounts/', {
      code: '521',
      name: 'Banco X',
    });
    expect(response.status).toBe(400);
  });

  it('plantilla: solo con el plan vacío', () => {
    const response = call(fakeWith('admin'), 'POST', '/accounting/accounts/load-template/', {
      language: 'es',
    });
    expect(response.status).toBe(400);
  });

  it.each<Role>(['accountant', 'viewer'])('plantilla: el rol %s recibe 403', (role) => {
    const response = call(fakeWith(role, []), 'POST', '/accounting/accounts/load-template/', {
      language: 'es',
    });
    expect(response.status).toBe(403);
  });

  it('ejercicios: el siguiente debe ser contiguo al último', () => {
    const fake = new FakeAccounting({
      fiscalYears: { '1': [fiscalYear(1, '2025-01-01', '2025-12-31')] },
    });
    expect(
      call(fake, 'POST', '/accounting/fiscal-years/', { start_date: '2027-01-01' }).status,
    ).toBe(400);
    expect(
      call(fake, 'POST', '/accounting/fiscal-years/', { start_date: '2026-01-01' }).status,
    ).toBe(201);
  });

  it('primer ejercicio del segundo semestre largo (hasta el 31-dic del año siguiente): 201 con 18 periodos', async () => {
    const fake = new FakeAccounting({ fiscalYears: { '1': [] } });
    const response = call(fake, 'POST', '/accounting/fiscal-years/', {
      start_date: '2026-07-01',
      end_date: '2027-12-31',
    });
    expect(response.status).toBe(201);
    expect(((await bodyOf(response))['periods'] as unknown[]).length).toBe(18);
  });

  it('crear ejercicio: el contador recibe 403', () => {
    const fake = new FakeAccounting({ fiscalYears: { '1': [] }, roles: { '1': 'accountant' } });
    expect(
      call(fake, 'POST', '/accounting/fiscal-years/', { start_date: '2026-01-01' }).status,
    ).toBe(403);
  });
});

describe('backend falso: plazo de cierre (models.close_deadline)', () => {
  it.each([
    ['2026-01-31', '2026-06-30'],
    ['2026-03-31', '2026-06-30'],
    ['2026-04-30', '2026-09-30'],
    ['2026-09-30', '2026-12-31'],
    ['2026-10-31', '2027-03-31'],
    ['2026-12-31', '2027-03-31'],
    ['2026-12-15', '2027-03-31'],
  ])('periodo que acaba el %s: plazo hasta el %s', (end, deadline) => {
    expect(closeDeadline(end)).toBe(deadline);
  });

  it('close_overdue: sin cerrar y con el plazo ya pasado (hoy del servidor)', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-04-01T10:00:00Z'));
    onTestFinished(() => {
      vi.useRealTimers();
    });
    const fake = new FakeAccounting({
      fiscalYears: { '1': [fiscalYear(1, '2025-01-01', '2025-12-31', ['closed'])] },
    });
    const body = await bodyOf(call(fake, 'GET', '/accounting/fiscal-years/?page=1'));
    const [year] = body['results'] as { periods: { close_overdue: boolean }[] }[];
    const overdue = year?.periods.map((p) => p.close_overdue);
    // Hoy 01-04-2026. Enero cerrado: nunca vencido. Los demás de 2025 vencieron, como
    // muy tarde, el 31-03-2026.
    expect(overdue?.[0]).toBe(false);
    expect(overdue?.slice(1).every(Boolean)).toBe(true);
  });
});

describe('backend falso: divergencias antes conocidas, ya reproducidas', () => {
  // services.create_account: allows_posting=False solo SET_ACCOUNT_POSTING_ROLES (admin).
  it('contador que crea una cuenta solo de agrupación: 403', () => {
    const response = call(fakeWith('accountant'), 'POST', '/accounting/accounts/', {
      code: '412',
      name: 'Agrupación',
      allows_posting: false,
    });
    expect(response.status).toBe(403);
  });

  // services.create_account: requires_party=True solo SET_ACCOUNT_PARTY_ROLES (admin).
  it('contador que crea una cuenta que exige tercero: 403', () => {
    const response = call(fakeWith('accountant'), 'POST', '/accounting/accounts/', {
      code: '412',
      name: 'Clientes dudosos',
      requires_party: true,
    });
    expect(response.status).toBe(403);
  });

  // StrictFieldsMixin: campos desconocidos -> 400 {campo: ["Campo no admitido."]}.
  it('crear cuenta con un campo desconocido: 400 «Campo no admitido.»', async () => {
    const response = call(fakeWith('admin'), 'POST', '/accounting/accounts/', {
      code: '412',
      name: 'X',
      parent: 2,
    });
    expect(response.status).toBe(400);
    expect((await bodyOf(response))['parent']).toEqual(['Campo no admitido.']);
  });

  // AccountCreateSerializer.code: max_length=20.
  it('crear cuenta con código de 21 dígitos: 400 en «code»', () => {
    const response = call(fakeWith('admin'), 'POST', '/accounting/accounts/', {
      code: '1'.repeat(21),
      name: 'Larga',
    });
    expect(response.status).toBe(400);
  });

  // AccountCreateSerializer.name: max_length=200.
  it('crear cuenta con nombre de 201 caracteres: 400 en «name»', () => {
    const response = call(fakeWith('admin'), 'POST', '/accounting/accounts/', {
      code: '412',
      name: 'x'.repeat(201),
    });
    expect(response.status).toBe(400);
  });

  // services._create_account: las cuentas que empiezan por el código nuevo y colgaban
  // del mismo padre pasan a colgar de la nueva (adopción).
  it('crear 41 cuando existe 411 bajo 4: 411 pasa a colgar de 41', async () => {
    const fake = fakeWith('admin', [
      account(1, '4', 'Terceros'),
      account(3, '411', 'Clientes', { parent: 1, allows_posting: true }),
    ]);
    const created = await bodyOf(
      call(fake, 'POST', '/accounting/accounts/', { code: '41', name: 'Clientes y asociadas' }),
    );
    const list = await bodyOf(call(fake, 'GET', '/accounting/accounts/?page=1'));
    const child = (list['results'] as Record<string, unknown>[]).find((a) => a['code'] === '411');
    expect(child?.['parent']).toBe(created['id']);
  });

  // services.set_account_allows_posting: hacia True solo sin subcuentas.
  it('marcar como de movimiento una cuenta con subcuentas: 400', () => {
    const response = call(fakeWith('admin'), 'POST', '/accounting/accounts/1/allow-posting/');
    expect(response.status).toBe(400);
  });

  // services.load_chart_template: idioma fuera de chart.languages (es, fr, en) -> 400.
  it('plantilla en un idioma no disponible («pt»): 400', () => {
    const response = call(fakeWith('admin', []), 'POST', '/accounting/accounts/load-template/', {
      language: 'pt',
    });
    expect(response.status).toBe(400);
  });

  // views/permissions: CompanyRolePermission deniega antes de buscar el objeto.
  it('lector que actúa sobre una cuenta inexistente: 403 (no 404)', () => {
    const response = call(fakeWith('viewer'), 'POST', '/accounting/accounts/99999/deactivate/');
    expect(response.status).toBe(403);
  });

  // services.create_fiscal_year: primer ejercicio del primer semestre solo hasta el 31-dic.
  it('primer ejercicio que empieza en marzo y termina el año siguiente: 400', () => {
    const fake = new FakeAccounting({ fiscalYears: { '1': [] } });
    const response = call(fake, 'POST', '/accounting/fiscal-years/', {
      start_date: '2026-03-01',
      end_date: '2027-12-31',
    });
    expect(response.status).toBe(400);
  });

  // services.create_fiscal_year: primer ejercicio del 2.º semestre, fin 31-dic de ese año
  // o del siguiente; ninguna otra fecha.
  it('primer ejercicio con fin que no es un 31-dic admitido: 400', () => {
    const fake = new FakeAccounting({ fiscalYears: { '1': [] } });
    const response = call(fake, 'POST', '/accounting/fiscal-years/', {
      start_date: '2026-07-01',
      end_date: '2027-06-30',
    });
    expect(response.status).toBe(400);
  });

  // services.create_fiscal_year: los siguientes terminan el 31-dic de su año.
  it('ejercicio siguiente con fin distinto del 31-dic: 400', () => {
    const fake = new FakeAccounting({
      fiscalYears: { '1': [fiscalYear(1, '2025-01-01', '2025-12-31')] },
    });
    const response = call(fake, 'POST', '/accounting/fiscal-years/', {
      start_date: '2026-01-01',
      end_date: '2027-12-31',
    });
    expect(response.status).toBe(400);
  });

  // services.MAX_YEARS_AHEAD = 1: no empieza después del año siguiente al actual
  // (hoy real del servidor: diciembre de 2026 en estas pruebas, por lo que 2099 no cabe).
  it('ejercicio que empieza en 2099: 400 (como mucho, el año siguiente)', () => {
    const fake = new FakeAccounting({ fiscalYears: { '1': [] } });
    const response = call(fake, 'POST', '/accounting/fiscal-years/', {
      start_date: '2099-01-01',
    });
    expect(response.status).toBe(400);
  });

  // FiscalYearCreateSerializer: StrictFieldsMixin.
  it('crear ejercicio con un campo desconocido: 400', () => {
    const fake = new FakeAccounting({ fiscalYears: { '1': [] } });
    const response = call(fake, 'POST', '/accounting/fiscal-years/', {
      start_date: '2026-01-01',
      periods: 12,
    });
    expect(response.status).toBe(400);
  });
});

describe('backend falso: la empresa sale del Host (D-111)', () => {
  const twoCompanies = () =>
    new FakeAccounting({
      accounts: { '1': sampleChart(), '2': [account(90, '6', 'Gastos de Beta')] },
    });

  it('cada Host ve solo las cuentas de su empresa', async () => {
    const fake = twoCompanies();
    const codes = async (company: TestCompanyId) =>
      (
        (await bodyOf(call(fake, 'GET', '/accounting/accounts/?page=1', undefined, company)))[
          'results'
        ] as { code: string }[]
      ).map((item) => item.code);
    expect(await codes('2')).toEqual(['6']);
    expect(await codes('1')).toContain('411');
  });

  it('X-Company no cuenta (ya no existe): manda el Host', async () => {
    const response = call(twoCompanies(), 'GET', '/accounting/accounts/?page=1', undefined, '2', {
      'x-company': '1',
    });
    const results = (await bodyOf(response))['results'] as { code: string }[];
    expect(results.map((item) => item.code)).toEqual(['6']);
  });

  it.each(['localhost:5173', 'api.localhost:5173', 'nadie.localhost', 'a.alfa.localhost'])(
    'en un Host sin empresa (%s) responde 401, como el backend',
    (host) => {
      const routes = twoCompanies().routes();
      const response = defined(routes['/accounting/accounts/'])({
        url: '/api/accounting/accounts/?page=1',
        method: 'GET',
        headers: {},
        body: null,
        host,
      });
      expect(response.status).toBe(401);
    },
  );
});
