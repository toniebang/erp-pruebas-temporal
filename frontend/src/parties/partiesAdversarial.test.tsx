/**
 * Pruebas adversariales de las pantallas de Terceros (sesión F3): respuestas fuera de
 * orden en la búsqueda, caracteres raros y HTML en nombres, aislamiento por empresa en
 * la ficha (por dirección), mayor con miles de líneas, saldo no localizable, importes extremos en EUR,
 * doble envío e Idempotency-Key, edición sin cambios reales, lector y francés en los
 * estados de error. Los defectos que encontraron (antes marcados con `it.fails`) ya
 * están corregidos.
 */
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { assertFrench } from '../test/assertFrench';
import { defined, json, meFor, type RecordedRequest, type TestCompanyId } from '../test/fakeApi';
import {
  FakeParties,
  party,
  partyLine,
  type RawPartyLine,
  sampleParties,
} from '../test/fakeParties';
import { renderApp } from '../test/renderApp';

type Handler = (r: RecordedRequest) => Response | Promise<Response>;

/**
 * Aplicación abierta en la dirección de la empresa `company`: Alfa (1) admin (XAF),
 * Beta (2) lector (EUR), Gamma (3) contador (XAF).
 */
function setup(
  fake: FakeParties,
  path = '/parties',
  company: TestCompanyId = '1',
  extra: Record<string, Handler> = {},
) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor(company)),
      ...fake.routes(),
      ...extra,
    },
    path,
    { company },
  );
}

function fakeFor(lines: Record<string, RawPartyLine[]> = {}) {
  return new FakeParties({
    parties: {
      '1': sampleParties(),
      '2': [party(20, 'Beta Cliente Único', { is_customer: true, address: 'Secreta 1' })],
      '3': sampleParties(),
    },
    lines,
    roles: { '1': 'admin', '2': 'viewer', '3': 'accountant' },
    currencies: { '2': 'EUR' },
  });
}

/** Promesa que la prueba resuelve cuando quiere (respuesta que llega tarde). */
function deferred() {
  let release: () => void = () => undefined;
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { promise, release };
}

const listTable = () => screen.findByRole('table', { name: 'Terceros de la empresa' });
const searchBox = () => screen.getByLabelText('Buscar por nombre, código o NIF');
const searchOf = (r: RecordedRequest) => new URL(r.url, 'http://x').searchParams.get('search');
const pageOf = (r: RecordedRequest) => new URL(r.url, 'http://x').searchParams.get('page');
const posts = (requests: RecordedRequest[], url = '/api/parties/') =>
  requests.filter((r) => r.method === 'POST' && r.url === url);

function names(table: HTMLElement): string[] {
  return within(table)
    .getAllByRole('row')
    .slice(1)
    .map((row) => within(row).getAllByRole('cell')[1]?.querySelector('a')?.textContent ?? '');
}

function rowTexts(table: HTMLElement): string[][] {
  return within(table)
    .getAllByRole('row')
    .slice(1)
    .map((row) =>
      within(row)
        .queryAllByRole('cell')
        .map((cell) => cell.textContent),
    );
}

beforeEach(() => {
  // «Hoy» fijo (Africa/Malabo): el periodo por defecto es del 01-01-2026 al 09-12-2026.
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-09T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Búsqueda: respuestas fuera de orden y caracteres raros', () => {
  it('si la búsqueda anterior responde después que la nueva, se ve la nueva', async () => {
    const fake = fakeFor();
    const routes = fake.routes();
    const held = new Map<string, () => void>();
    setup(fake, '/parties', '1', {
      '/parties/': (request) => {
        const search = searchOf(request);
        const answer = () => defined(routes['/parties/'])(request);
        if (request.method !== 'GET' || search === null) return answer();
        const gate = deferred();
        held.set(search, gate.release);
        return gate.promise.then(answer);
      },
    });
    const user = userEvent.setup();
    const table = await listTable();
    await user.type(searchBox(), 'd');
    await waitFor(() => expect([...held.keys()]).toEqual(['d']));
    await user.type(searchBox(), 'is');
    await waitFor(() => expect([...held.keys()]).toContain('dis'));
    // Mientras tanto: los resultados anteriores, pero diciendo que se está buscando.
    expect(screen.getByRole('status')).toHaveTextContent('Buscando…');

    act(() => defined(held.get('dis'))());
    await waitFor(() => expect(names(table)).toEqual(['Distribuciones Bata SL']));
    // Llega tarde la respuesta de «d» (que también incluiría a Pedro Eyang).
    act(() => defined(held.get('d'))());
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(names(table)).toEqual(['Distribuciones Bata SL']);
    expect(screen.getByText('1 tercero encontrado.')).toBeInTheDocument();
  });

  it('busca con %, _, comillas, & y # sin romper la URL ni la pantalla', async () => {
    const fake = new FakeParties({
      parties: {
        '1': [
          party(1, 'Descuento 50% & Hijos SL'),
          party(2, 'Otro_Nombre SA'),
          party(3, `O'Brien "Hermanos" #1`),
          party(4, 'Normal SA'),
        ],
      },
    });
    const { requests } = setup(fake);
    const user = userEvent.setup();
    const table = await listTable();
    for (const [term, expected] of [
      ['50% &', ['Descuento 50% & Hijos SL']],
      ['_', ['Otro_Nombre SA']],
      [`'Brien "H`, [`O'Brien "Hermanos" #1`]],
      ['#1', [`O'Brien "Hermanos" #1`]],
    ] as const) {
      await user.clear(searchBox());
      await user.click(searchBox());
      await user.paste(term);
      await waitFor(() =>
        expect(
          searchOf(defined(requests.filter((r) => r.url.startsWith('/api/parties/?')).at(-1))),
        ).toBe(term),
      );
      await waitFor(() => expect(names(table)).toEqual(expected));
      await waitFor(() => expect(screen.getByRole('status')).not.toHaveTextContent('Buscando'));
      expect(names(table)).toEqual(expected);
      const last = requests.filter((r) => r.url.startsWith('/api/parties/?')).at(-1);
      expect(pageOf(defined(last))).toBe('1');
    }
  });

  it('solo espacios: no se envía `search`', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await listTable();
    await user.type(searchBox(), '    ');
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(requests.filter((r) => r.url.includes('search='))).toHaveLength(0);
  });

  it('nunca envía más de 100 caracteres de búsqueda (PartyFilterSerializer)', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await listTable();
    await user.click(searchBox());
    await user.paste('a'.repeat(150));
    await waitFor(() => expect(requests.some((r) => (searchOf(r) ?? '').length > 0)).toBe(true));
    const longest = Math.max(...requests.map((r) => (searchOf(r) ?? '').length));
    expect(longest).toBe(100);
  });

  // El backend rechaza con 400 los caracteres invisibles o de control en `search`
  // (no_control_chars: U+200B, guion blando U+00AD, tabulador...). Un texto pegado desde
  // un PDF los puede traer: la pantalla los quita antes de enviar la búsqueda.
  it('pegar «Bata» con un carácter invisible encuentra el tercero', async () => {
    const fake = fakeFor();
    const routes = fake.routes();
    setup(fake, '/parties', '1', {
      // Como el backend real (no_control_chars), que el falso no reproduce.
      '/parties/': (request) =>
        // eslint-disable-next-line no-control-regex -- se buscan justo los de control
        /[\u0000-\u001f\u00ad\u200b-\u200f\u2028\u2029\ufeff]/.test(searchOf(request) ?? '')
          ? json(
              { search: ['El texto no puede contener caracteres de control ni invisibles.'] },
              400,
            )
          : defined(routes['/parties/'])(request),
    });
    const user = userEvent.setup();
    const table = await listTable();
    await user.click(searchBox());
    await user.paste('Bata\u200b');
    await waitFor(() => expect(names(table)).toEqual(['Distribuciones Bata SL']), {
      timeout: 1500,
    });
  });

  it('ningún carácter de control o invisible llega al servidor (con el backend falso)', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await listTable();
    await user.click(searchBox());
    await user.paste('\u00adDistri\tbuciones\u200e Bata\ufeff');
    await waitFor(() => expect(requests.some((r) => searchOf(r) !== null)).toBe(true), {
      timeout: 1500,
    });
    const sent = requests.map(searchOf).filter((value) => value !== null);
    expect(sent).toEqual(['Distri buciones Bata']);
  });

  it('si el servidor rechaza la búsqueda (400): se explica el motivo, sin «Reintentar»', async () => {
    const fake = fakeFor();
    const routes = fake.routes();
    const { requests } = setup(fake, '/parties', '1', {
      '/parties/': (request) =>
        searchOf(request) === null
          ? defined(routes['/parties/'])(request)
          : json({ search: ['Motivo nuevo del servidor que la pantalla no conoce.'] }, 400),
    });
    const user = userEvent.setup();
    await listTable();
    await user.click(searchBox());
    await user.paste('Bata');
    expect(await screen.findByText('No se han podido cargar los terceros.')).toBeInTheDocument();
    expect(screen.getByText(/Motivo nuevo del servidor/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Reintentar' })).not.toBeInTheDocument();
    // Un 400 no se reintenta solo.
    expect(requests.filter((r) => searchOf(r) === 'Bata')).toHaveLength(1);
  });
});

describe('HTML en los nombres: siempre texto, nunca marcado', () => {
  const evil = `<img src=x onerror="window.__xss=1"><b>Hotel Sol</b> & "Co"`;

  it('lista, ficha, mayor, saldo y edición muestran el nombre literal', async () => {
    const fake = new FakeParties({
      parties: { '1': [party(1, evil, { is_customer: true, trade_name: '<script>x()</script>' })] },
      lines: { '1': [partyLine(1, 1, '2026-02-01', '100', '0')] },
    });
    setup(fake);
    const user = userEvent.setup();
    const table = await listTable();
    expect(names(table)).toEqual([evil]);
    expect(within(table).getByText('<script>x()</script>')).toBeInTheDocument();

    await user.click(within(table).getByRole('link', { name: evil }));
    expect(await screen.findByRole('heading', { level: 1, name: evil })).toBeInTheDocument();
    expect(await screen.findByRole('table', { name: /^Mayor de «/ })).toHaveAccessibleName(
      expect.stringContaining(`«${evil}»`) as string,
    );
    await user.click(screen.getByRole('tab', { name: 'Saldo' }));
    expect(await screen.findByRole('table', { name: /^Saldo de «/ })).toHaveAccessibleName(
      expect.stringContaining(`«${evil}»`) as string,
    );
    await user.click(screen.getByRole('button', { name: 'Editar datos' }));
    expect(screen.getByRole('dialog', { name: `Editar el tercero «${evil}»` })).toBeInTheDocument();

    expect(document.querySelector('main img, dialog img')).toBeNull();
    expect(document.querySelector('main b, dialog b, main script, dialog script')).toBeNull();
    expect((window as unknown as { __xss?: number }).__xss).toBeUndefined();
  });

  it('el aviso «creado» con HTML en el nombre es texto', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await listTable();
    await user.click(screen.getByRole('button', { name: 'Crear tercero' }));
    const form = within(screen.getByRole('dialog', { name: 'Crear tercero' }));
    await user.selectOptions(form.getByLabelText('Tipo de persona'), 'Persona jurídica');
    await user.click(form.getByLabelText('Razón social o nombre'));
    await user.paste('<i>Itálica</i> & <u>SA</u>');
    await user.click(form.getByRole('button', { name: 'Crear tercero' }));
    expect(
      await screen.findByText('Tercero «<i>Itálica</i> & <u>SA</u>» creado.'),
    ).toBeInTheDocument();
    expect(document.querySelector('main i, main u')).toBeNull();
    expect(posts(requests)).toHaveLength(1);
  });
});

describe('Ficha: tercero inexistente, de otra empresa o sin acceso', () => {
  const reports = (requests: RecordedRequest[]) =>
    requests.filter((r) => r.url.startsWith('/api/accounting/reports/'));

  it.each([
    ['de otra empresa (el 20 es de Beta)', '/parties/20', '/api/parties/20/'],
    ['que no existe', '/parties/999999', '/api/parties/999999/'],
  ])('tercero %s: 404, error claro y ningún informe pedido', async (_, path, url) => {
    const { requests } = setup(fakeFor(), path);
    expect(await screen.findByText('No se ha podido cargar el tercero.')).toBeInTheDocument();
    const detail = requests.filter((r) => r.url.startsWith('/api/parties/'));
    expect(detail.map((r) => r.url)).toContain(url);
    expect(detail.every((r) => r.host === 'alfa.localhost:5173')).toBe(true);
    expect(reports(requests)).toEqual([]);
    expect(screen.queryByRole('button', { name: 'Editar datos' })).not.toBeInTheDocument();
  });

  it.each([
    ['con id no numérico', '/parties/abc'],
    ['con barras codificadas', '/parties/..%2F..%2Fme'],
    ['con ceros a la izquierda', '/parties/007'],
    ['cero', '/parties/0'],
  ])('tercero %s: «no encontrado» sin pedir nada al servidor', async (_, path) => {
    const { requests } = setup(fakeFor(), path);
    expect(await screen.findByText('No se ha podido cargar el tercero.')).toBeInTheDocument();
    expect(screen.getByText(/El dato ya no existe/)).toBeInTheDocument();
    expect(requests.filter((r) => r.url.startsWith('/api/parties/'))).toEqual([]);
    expect(reports(requests)).toEqual([]);
    expect(screen.queryByRole('button', { name: 'Reintentar' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Editar datos' })).not.toBeInTheDocument();
  });

  it('403 (ya sin acceso a la empresa): el motivo, sin datos ni informes', async () => {
    const { requests } = setup(fakeFor(), '/parties/1', '1', {
      '/parties/*/': () => json({ detail: 'No tienes acceso a esta empresa.' }, 403),
    });
    expect(await screen.findByText('No se ha podido cargar el tercero.')).toBeInTheDocument();
    expect(screen.getByText(/No tienes acceso a esta empresa/)).toBeInTheDocument();
    expect(reports(requests)).toEqual([]);
  });

  it('cerrar sesión con el mayor en camino: la respuesta tardía no se ve ni queda en caché', async () => {
    const fake = fakeFor({ '1': [partyLine(1, 1, '2026-02-01', '777777', '0')] });
    const routes = fake.routes();
    const gate = deferred();
    const { services } = setup(fake, '/parties/1', '1', {
      '/auth/logout/': () => new Response(null, { status: 204 }),
      '/accounting/reports/party-ledger/': (request) =>
        gate.promise.then(() => defined(routes['/accounting/reports/party-ledger/'])(request)),
    });
    const user = userEvent.setup();
    await screen.findByRole('heading', { level: 1, name: 'Construcciones Malabo SA' });
    expect(screen.getByText('Cargando el mayor del tercero…')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cerrar sesión' }));
    await user.click(screen.getByRole('button', { name: 'Sí, cerrar sesión' }));
    await screen.findByRole('heading', { name: 'Acceder' });
    act(() => gate.release());
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(document.body.textContent).not.toContain('Malabo');
    expect(document.body.textContent).not.toContain('777');
    const cached = services.queryClient.getQueryCache().getAll();
    expect(JSON.stringify(cached.map((q) => q.state.data))).not.toContain('777777');
  });
});

describe('Mayor con miles de líneas', () => {
  function manyLines(count: number): RawPartyLine[] {
    return Array.from({ length: count }, (_, i) =>
      partyLine(1, i + 1, `2026-${String((i % 11) + 1).padStart(2, '0')}-01`, '1000', '0'),
    );
  }

  it('2 500 líneas: 25 páginas de 100, el saldo anterior solo en la 1 y totales de todo el periodo', async () => {
    const fake = fakeFor({ '1': [partyLine(1, 0, '2025-12-31', '5', '0'), ...manyLines(2500)] });
    const routes = fake.routes();
    const gate = deferred();
    const { requests } = setup(fake, '/parties/1', '1', {
      '/accounting/reports/party-ledger/': async (request) => {
        if (pageOf(request) === '2') await gate.promise;
        return defined(routes['/accounting/reports/party-ledger/'])(request);
      },
    });
    const user = userEvent.setup();
    const table = await screen.findByRole('table', { name: /^Mayor de «/ });
    const pager = screen.getByRole('navigation', { name: 'Páginas del mayor del tercero' });
    expect(pager).toHaveTextContent('Página 1 de 25');
    const rows = rowTexts(table);
    // Saldo anterior + 100 líneas + totales.
    expect(rows[0]?.[4]).toBe('Saldo anterior');
    expect(rows[0]?.[8]).toBe('5');
    expect(rows[100]?.[8]).toBe('100.005');
    expect(rows.at(-1)).toContain('2.500.000');
    expect(rows.at(-1)).toContain('2.500.005');

    // Doble clic en «Página siguiente»: una sola petición de la página 2.
    const next = within(pager).getByRole('button', { name: 'Página siguiente' });
    await user.dblClick(next);
    await user.click(next);
    const ledgerPages = () =>
      requests.filter((r) => r.url.startsWith('/api/accounting/reports/party-ledger/')).map(pageOf);
    expect(ledgerPages().filter((p) => p !== '1')).toEqual(['2']);
    act(() => gate.release());
    await waitFor(() => expect(pager).toHaveTextContent('Página 2 de 25'));
    const page2 = rowTexts(await screen.findByRole('table', { name: /^Mayor de «/ }));
    expect(page2.some((row) => row[4] === 'Saldo anterior')).toBe(false);
    expect(page2[0]?.[8]).toBe('101.005');
    expect(page2.at(-1)).toContain('2.500.005');
  });
});

describe('Importes en EUR: enormes, negativos y con decimales (lector)', () => {
  const big = '999999999999999999.99';
  const lines = {
    '2': [
      partyLine(20, 1, '2025-06-01', '0', '0.01'),
      partyLine(20, 2, '2026-01-02', big, '0'),
      partyLine(20, 3, '2026-01-03', '0', '1000000000000000000.00'),
    ],
  };

  it('el mayor y el saldo muestran los importes exactos, sin redondear por number', async () => {
    const { requests } = setup(fakeFor(lines), '/parties/20', '2');
    const user = userEvent.setup();
    const table = await screen.findByRole('table', { name: /^Mayor de «/ });
    const rows = rowTexts(table);
    expect(rows[0]?.[8]).toBe('-0,01');
    expect(rows[1]?.[6]).toBe('999.999.999.999.999.999,99');
    expect(rows[1]?.[8]).toBe('999.999.999.999.999.999,98');
    expect(rows[2]?.[7]).toBe('1.000.000.000.000.000.000,00');
    expect(rows[2]?.[8]).toBe('-0,02');
    expect(screen.getByText(/Importes en EUR/)).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: 'Saldo' }));
    const balance = await screen.findByRole('table', { name: /^Saldo de «/ });
    const [account] = rowTexts(balance);
    expect(account).toEqual([
      '411Clientes',
      '',
      '0,01',
      '999.999.999.999.999.999,99',
      '1.000.000.000.000.000.000,00',
      '',
      '0,02',
    ]);
    // Lector: nada de escritura ni de datos de contacto.
    expect(screen.queryByRole('button', { name: 'Editar datos' })).not.toBeInTheDocument();
    expect(screen.queryByText('Secreta 1')).not.toBeInTheDocument();
    expect(screen.queryByText('Dirección')).not.toBeInTheDocument();
    expect(screen.queryByText('Creado por')).not.toBeInTheDocument();
    expect(requests.filter((r) => r.method !== 'GET' && !r.url.startsWith('/api/auth/'))).toEqual(
      [],
    );
  });
});

describe('Saldo: tercero no localizable en las páginas que se miran', () => {
  it('lo dice con un aviso (no «sin saldo») tras 5 peticiones exactas', async () => {
    const zero = {
      opening_debit: '0',
      opening_credit: '0',
      period_debit: '0',
      period_credit: '0',
      closing_debit: '0',
      closing_credit: '0',
    };
    const { requests } = setup(fakeFor(), '/parties/1?tab=balance', '1', {
      '/accounting/reports/party-balance/': (request) =>
        json({
          date_from: '2026-01-01',
          date_to: '2026-12-09',
          currency: 'XAF',
          last_posting_number: 1,
          last_registration_number: 1,
          generated_at: '2026-12-09T10:00:00+00:00',
          account_code: null,
          is_customer: true,
          is_supplier: false,
          include_zero: false,
          count: 20 * 500,
          page: Number(pageOf(request)),
          page_size: 500,
          num_pages: 20,
          results: [
            {
              party: {
                id: 999,
                code: '',
                name: 'Otro',
                tax_id: '',
                is_customer: true,
                is_supplier: false,
                is_active: true,
              },
              accounts: [],
              totals: zero,
            },
          ],
          totals: zero,
          without_party: null,
        }),
    });
    expect(await screen.findByText(/demasiados terceros con saldo/)).toBeInTheDocument();
    expect(screen.getByText(/no significa que no tenga saldo/)).toBeInTheDocument();
    expect(screen.queryByText(/no tiene saldo ni movimientos/)).not.toBeInTheDocument();
    expect(requests.filter((r) => r.url.includes('party-balance'))).toHaveLength(5);
  });
});

describe('Alta: doble envío e Idempotency-Key', () => {
  async function openCreate() {
    const user = userEvent.setup();
    await listTable();
    await user.click(screen.getByRole('button', { name: 'Crear tercero' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear tercero' });
    return { user, form: within(dialog), dialog };
  }

  async function fillName(
    user: ReturnType<typeof userEvent.setup>,
    dialog: HTMLElement,
    name: string,
  ) {
    const form = within(dialog);
    await user.selectOptions(form.getByLabelText('Tipo de persona'), 'Persona jurídica');
    const field = form.getByLabelText('Razón social o nombre');
    await user.clear(field);
    await user.click(field);
    await user.paste(name);
  }

  it('doble clic, otro clic e Intro mientras se guarda: un solo POST', async () => {
    const fake = fakeFor();
    const routes = fake.routes();
    const gate = deferred();
    const { requests } = setup(fake, '/parties', '1', {
      '/parties/': async (request) => {
        if (request.method === 'POST') await gate.promise;
        return defined(routes['/parties/'])(request);
      },
    });
    const { user, form, dialog } = await openCreate();
    await fillName(user, dialog, 'Doble SA');
    const submit = form.getByRole('button', { name: 'Crear tercero' });
    await user.dblClick(submit);
    await user.click(form.getByRole('button', { name: 'Creando tercero…' }));
    await user.type(form.getByLabelText('Razón social o nombre'), '{Enter}');
    expect(posts(requests)).toHaveLength(1);
    act(() => gate.release());
    expect(await screen.findByText('Tercero «Doble SA» creado.')).toBeInTheDocument();
    expect(fake.parties.get('1')?.filter((p) => p.name === 'Doble SA')).toHaveLength(1);
  });

  it('corte de red, cerrar y volver a abrir: el reintento lleva la misma clave', async () => {
    const fake = fakeFor();
    const routes = fake.routes();
    let count = 0;
    const { requests } = setup(fake, '/parties', '1', {
      '/parties/': (request) => {
        const response = defined(routes['/parties/'])(request);
        if (request.method === 'POST' && (count += 1) === 1) throw new TypeError('Failed to fetch');
        return response;
      },
    });
    const { user, form, dialog } = await openCreate();
    await fillName(user, dialog, 'Cortes SA');
    await user.click(form.getByRole('button', { name: 'Crear tercero' }));
    expect(await form.findByText(/No hay conexión con el servidor/)).toBeInTheDocument();
    await user.click(form.getByRole('button', { name: 'Cancelar' }));
    await user.click(screen.getByRole('button', { name: 'Crear tercero' }));
    const again = within(screen.getByRole('dialog', { name: 'Crear tercero' }));
    await user.click(again.getByRole('button', { name: 'Crear tercero' }));
    expect(await screen.findByText('Tercero «Cortes SA» creado.')).toBeInTheDocument();
    const keys = posts(requests).map((r) => r.headers['idempotency-key']);
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBe(keys[1]);
    expect(fake.parties.get('1')?.filter((p) => p.name === 'Cortes SA')).toHaveLength(1);
  });

  it('tras crear, otro alta idéntica lleva clave nueva (es otro tercero)', async () => {
    const fake = fakeFor();
    const { requests } = setup(fake);
    const { user, form, dialog } = await openCreate();
    await fillName(user, dialog, 'Gemelo SA');
    await user.click(form.getByRole('button', { name: 'Crear tercero' }));
    await screen.findByText('Tercero «Gemelo SA» creado.');
    await user.click(screen.getByRole('button', { name: 'Crear tercero' }));
    const againDialog = screen.getByRole('dialog', { name: 'Crear tercero' });
    const again = within(againDialog);
    await fillName(user, againDialog, 'Gemelo SA');
    await user.click(again.getByRole('button', { name: 'Crear tercero' }));
    await waitFor(() => expect(posts(requests)).toHaveLength(2));
    const [first, second] = posts(requests).map((r) => r.headers['idempotency-key']);
    expect(first).not.toBe(second);
  });

  // Se recuerda la clave de cada contenido enviado, no solo del último: si el primer
  // envío (A) se guardó pero la respuesta se perdió, el usuario cambia algo (B, otro
  // corte) y vuelve a A, el tercer envío reutiliza la clave de A y no se duplica.
  it('A (corte), B (corte), otra vez A: A reutiliza su clave y no se duplica', async () => {
    const fake = fakeFor();
    const routes = fake.routes();
    let count = 0;
    const { requests } = setup(fake, '/parties', '1', {
      '/parties/': (request) => {
        const response = defined(routes['/parties/'])(request);
        if (request.method === 'POST' && (count += 1) <= 2) throw new TypeError('Failed to fetch');
        return response;
      },
    });
    const { user, form, dialog } = await openCreate();
    await fillName(user, dialog, 'Vaivén SA');
    await user.click(form.getByRole('button', { name: 'Crear tercero' }));
    await form.findByText(/No hay conexión con el servidor/);
    await fillName(user, dialog, 'Vaivén SL');
    await user.click(form.getByRole('button', { name: 'Crear tercero' }));
    await waitFor(() => expect(posts(requests)).toHaveLength(2));
    await fillName(user, dialog, 'Vaivén SA');
    await user.click(form.getByRole('button', { name: 'Crear tercero' }));
    await screen.findByText(/creado\./);
    const keys = posts(requests).map((r) => r.headers['idempotency-key']);
    expect(keys[2]).toBe(keys[0]);
    expect(fake.parties.get('1')?.filter((p) => p.name === 'Vaivén SA')).toHaveLength(1);
  });
});

describe('Edición sin cambios reales', () => {
  it('código en minúsculas, NIF con espacios y nombre con espacios: «No has cambiado nada», sin POST', async () => {
    const { requests } = setup(fakeFor(), '/parties/1');
    const user = userEvent.setup();
    await screen.findByRole('heading', { level: 1, name: 'Construcciones Malabo SA' });
    await user.click(screen.getByRole('button', { name: 'Editar datos' }));
    const form = within(screen.getByRole('dialog'));
    const replace = async (label: string, text: string) => {
      await user.clear(form.getByLabelText(label));
      await user.click(form.getByLabelText(label));
      await user.paste(text);
    };
    await replace('Código', 'cli001');
    await replace('NIF', ' gq 123 456 ');
    await replace('Razón social o nombre', '  Construcciones Malabo SA  ');
    await user.click(form.getByRole('button', { name: 'Guardar cambios' }));
    expect(form.getByText('No has cambiado nada.')).toBeInTheDocument();
    expect(requests.filter((r) => r.method === 'POST' && !r.url.startsWith('/api/auth/'))).toEqual(
      [],
    );
  });
});

describe('Francés en los estados de error y avisos', () => {
  const translate = i18n.t.bind(i18n) as unknown as (key: string, options?: object) => string;
  const tr = (key: string, options: Record<string, unknown> = {}) => translate(key, options);

  it('lista sin resultados, alta creada, 429 y ficha inexistente', async () => {
    await i18n.changeLanguage('fr');
    const fake = fakeFor();
    const routes = fake.routes();
    let limited = false;
    const { services } = setup(fake, '/parties', '1', {
      '/parties/': (request) =>
        limited && request.method === 'GET'
          ? json({ detail: 'Petición limitada.' }, 429, { 'Retry-After': '30' })
          : defined(routes['/parties/'])(request),
    });
    const user = userEvent.setup();
    await screen.findByRole('table');
    await user.type(screen.getByLabelText(tr('parties.search.label')), 'zzzz');
    expect(await screen.findByText(tr('parties.noResults'))).toBeInTheDocument();
    assertFrench('lista sin resultados');

    await user.clear(screen.getByLabelText(tr('parties.search.label')));
    // Espera a que el filtro diferido deje de consultar «zzzz» antes del alta y del 429.
    await screen.findByRole('table');
    await user.click(screen.getByRole('button', { name: tr('parties.create') }));
    const form = within(screen.getByRole('dialog'));
    await user.selectOptions(
      form.getByLabelText(tr('parties.form.kind')),
      tr('parties.kind.company'),
    );
    await user.type(form.getByLabelText(tr('parties.form.name')), 'Société Test');
    await user.click(form.getByRole('button', { name: tr('parties.createDialog.submit') }));
    expect(
      await screen.findByText(tr('parties.createDialog.done', { name: 'Société Test' })),
    ).toBeInTheDocument();
    assertFrench('alta creada');

    limited = true;
    await act(() => services.queryClient.invalidateQueries());
    expect(
      await screen.findByText(tr('data.rateLimited', { count: 30 }), { exact: false }),
    ).toBeInTheDocument();
    assertFrench('429 en la lista');
  });

  it('ficha inexistente, mayor y saldo vacíos, «sin cambios» y saldo no localizable', async () => {
    await i18n.changeLanguage('fr');
    const fake = fakeFor();
    const first = setup(fake, '/parties/999');
    expect(await screen.findByText(tr('parties.detail.loadError'))).toBeInTheDocument();
    assertFrench('ficha inexistente');
    first.unmount();

    const second = setup(fake, '/parties/2');
    const user = userEvent.setup();
    expect(await screen.findByText(/^Ce tiers n/)).toBeInTheDocument();
    assertFrench('mayor vacío');
    await user.click(screen.getByRole('tab', { name: tr('parties.tabs.balance') }));
    await waitFor(() => expect(screen.queryByText(tr('parties.balance.loading'))).toBeNull());
    assertFrench('saldo vacío');
    await user.click(screen.getByRole('button', { name: tr('parties.detail.edit') }));
    await user.click(
      within(screen.getByRole('dialog')).getByRole('button', {
        name: tr('parties.editDialog.submit'),
      }),
    );
    expect(screen.getByText(tr('parties.editDialog.noChanges'))).toBeInTheDocument();
    assertFrench('edición sin cambios');
    second.unmount();

    setup(fake, '/parties/1?tab=balance', '1', {
      '/accounting/reports/party-balance/': (request) =>
        json({
          date_from: '2026-01-01',
          date_to: '2026-12-09',
          currency: 'XAF',
          last_posting_number: 1,
          last_registration_number: 1,
          generated_at: '2026-12-09T10:00:00+00:00',
          account_code: null,
          is_customer: true,
          is_supplier: false,
          include_zero: false,
          count: 20 * 500,
          page: Number(pageOf(request)),
          page_size: 500,
          num_pages: 20,
          results: [],
          totals: {
            opening_debit: '0',
            opening_credit: '0',
            period_debit: '0',
            period_credit: '0',
            closing_debit: '0',
            closing_credit: '0',
          },
          without_party: null,
        }),
    });
    expect(await screen.findByText(tr('parties.balance.tooMany'))).toBeInTheDocument();
    assertFrench('saldo no localizable');
  });
});
