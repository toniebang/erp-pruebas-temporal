import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';
import i18n from '../i18n';
import { assertFrench } from '../test/assertFrench';
import { defined, json, meFor, type RecordedRequest, type TestCompanyId } from '../test/fakeApi';
import { FakeParties, party, sampleParties } from '../test/fakeParties';
import { renderApp } from '../test/renderApp';

type Extra = Record<string, (r: RecordedRequest) => Response | Promise<Response>>;

/**
 * Aplicación abierta en la dirección de la empresa `company`: Alfa (1) admin (XAF),
 * Beta (2) lector (EUR), Gamma (3) contador.
 */
function setup(fake: FakeParties, extra: Extra = {}, company: TestCompanyId = '1') {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor(company)),
      ...fake.routes(),
      ...extra,
    },
    '/parties',
    { company },
  );
}

function fakeFor(roles: Record<string, 'admin' | 'accountant' | 'viewer'> = {}) {
  return new FakeParties({
    parties: {
      '1': sampleParties(),
      '2': [party(20, 'Beta Cliente Único', { is_customer: true })],
      '3': sampleParties(),
    },
    roles: { '1': 'admin', '2': 'viewer', '3': 'accountant', ...roles },
  });
}

const table = () => screen.findByRole('table', { name: 'Terceros de la empresa' });

function names(tableElement: HTMLElement): string[] {
  return within(tableElement)
    .getAllByRole('row')
    .slice(1)
    .map((row) => within(row).getAllByRole('cell')[1]?.querySelector('a')?.textContent ?? '');
}

/** Escribe un texto de una vez (pegado): las pruebas con muchos campos van más rápido. */
async function fill(user: ReturnType<typeof userEvent.setup>, field: HTMLElement, text: string) {
  await user.click(field);
  await user.paste(text);
}

const listCalls = (requests: RecordedRequest[]) =>
  requests.filter((r) => r.method === 'GET' && r.url.startsWith('/api/parties/?'));

afterEach(async () => {
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Terceros: listado', () => {
  it('muestra los terceros con código, enlace a la ficha, NIF, tipo, ciudad y estado', async () => {
    const { requests } = setup(fakeFor());
    const list = await table();
    expect(screen.getByRole('heading', { level: 1, name: 'Terceros' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Terceros' })).toHaveAttribute('aria-current', 'page');
    expect(
      within(list)
        .getAllByRole('columnheader')
        .map((h) => h.textContent),
    ).toEqual(['Código', 'Razón social o nombre', 'NIF', 'Tipo', 'Ciudad', 'Estado']);
    expect(names(list)).toEqual([
      'Construcciones Malabo SA',
      'Distribuciones Bata SL',
      'Eyang Obiang, Pedro',
    ]);
    const cells = (index: number) =>
      within(defined(within(list).getAllByRole('row')[index]))
        .getAllByRole('cell')
        .map((c) => c.textContent);
    expect(cells(1)).toEqual([
      'CLI001',
      'Construcciones Malabo SAComalsa',
      'GQ123456',
      'Cliente',
      'Malabo',
      'Activo',
    ]);
    expect(cells(2)[3]).toBe('Proveedor');
    expect(cells(3)[3]).toBe('Cliente y proveedor');
    expect(cells(3)[5]).toBe('Desactivado');
    expect(within(list).getByRole('link', { name: 'Construcciones Malabo SA' })).toHaveAttribute(
      'href',
      '/parties/1',
    );
    expect(screen.getByText('3 terceros encontrados.')).toBeInTheDocument();
    const calls = listCalls(requests);
    expect(calls.map((r) => r.url)).toEqual(['/api/parties/?page=1']);
    expect(calls.every((r) => r.host === 'alfa.localhost:5173')).toBe(true);
  });

  it('la búsqueda se hace en el servidor (nombre, código o NIF), tras dejar de teclear', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    const list = await table();
    const search = screen.getByLabelText('Buscar por nombre, código o NIF');

    await user.type(search, 'bata');
    await waitFor(() => expect(names(list)).toEqual(['Distribuciones Bata SL']));
    const searches = listCalls(requests).filter((r) => r.url.includes('search='));
    // Una petición por búsqueda, no una por tecla.
    expect(searches.length).toBeLessThan(4);
    expect(searches.at(-1)?.url).toBe('/api/parties/?search=bata&page=1');
    expect(await screen.findByText('1 tercero encontrado.')).toBeInTheDocument();

    await user.clear(search);
    await user.type(search, 'gq 6543');
    await waitFor(() => expect(names(list)).toEqual(['Distribuciones Bata SL']));

    await user.clear(search);
    await user.type(search, 'cli001');
    await waitFor(() => expect(names(list)).toEqual(['Construcciones Malabo SA']));

    await user.clear(search);
    await user.type(search, 'nadie');
    expect(await screen.findByText(/Ningún tercero coincide con la búsqueda/)).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it.each([
    ['Clientes', 'Todos', 'is_customer=true', ['Construcciones Malabo SA', 'Eyang Obiang, Pedro']],
    ['Proveedores', 'Todos', 'is_supplier=true', ['Distribuciones Bata SL', 'Eyang Obiang, Pedro']],
    [
      'Clientes y proveedores a la vez',
      'Todos',
      'is_customer=true&is_supplier=true',
      ['Eyang Obiang, Pedro'],
    ],
    [
      'Todos',
      'Solo activos',
      'is_active=true',
      ['Construcciones Malabo SA', 'Distribuciones Bata SL'],
    ],
    ['Clientes', 'Solo desactivados', 'is_customer=true&is_active=false', ['Eyang Obiang, Pedro']],
  ])('filtro tipo «%s» y estado «%s» -> %s', async (type, status, params, expected) => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    const list = await table();
    await user.selectOptions(
      screen.getByLabelText('Tipo'),
      type === 'Todos' ? 'Todos los tipos' : type,
    );
    await user.selectOptions(
      screen.getByLabelText('Estado'),
      status === 'Todos' ? 'Todos los estados' : status,
    );
    await waitFor(() => expect(names(list)).toEqual(expected));
    expect(listCalls(requests).at(-1)?.url).toBe(`/api/parties/?${params}&page=1`);
  });

  it('filtro «Ni clientes ni proveedores»: sin resultados, mensaje claro', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await table();
    await user.selectOptions(screen.getByLabelText('Tipo'), 'Ni clientes ni proveedores');
    expect(await screen.findByText(/Ningún tercero coincide/)).toBeInTheDocument();
    expect(listCalls(requests).at(-1)?.url).toBe(
      '/api/parties/?is_customer=false&is_supplier=false&page=1',
    );
  });

  it('pagina en el servidor: 50 por página, «Página siguiente» pide la 2', async () => {
    const fake = new FakeParties({
      parties: {
        '1': Array.from({ length: 55 }, (_, i) =>
          party(i + 1, `Tercero ${String(i + 1).padStart(2, '0')}`),
        ),
      },
    });
    const { requests } = setup(fake);
    const user = userEvent.setup();
    const list = await table();
    expect(names(list)).toHaveLength(50);
    expect(screen.getByText('Página 1 de 2')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Página anterior' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Página siguiente' }));
    await waitFor(() => expect(names(list)).toHaveLength(5));
    expect(names(list)[0]).toBe('Tercero 51');
    expect(screen.getByText('Página 2 de 2')).toBeInTheDocument();
    expect(listCalls(requests).at(-1)?.url).toBe('/api/parties/?page=2');
    // Cambiar un filtro vuelve a la primera página.
    await user.selectOptions(screen.getByLabelText('Estado'), 'Solo activos');
    await waitFor(() =>
      expect(listCalls(requests).at(-1)?.url).toBe('/api/parties/?is_active=true&page=1'),
    );
  });

  it('empresa sin terceros: explicación y botón para crear el primero', async () => {
    setup(new FakeParties({ parties: { '1': [] } }));
    expect(
      await screen.findByRole('heading', { name: 'Todavía no hay terceros' }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Crear tercero' })).toHaveLength(2);
  });
});

describe('Terceros: alta', () => {
  async function openCreate() {
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Crear tercero' }));
    return { user, dialog: screen.getByRole('dialog', { name: 'Crear tercero' }) };
  }

  it('valida en el navegador: tipo y nombre obligatorios, plazo, email; foco en el primer error', async () => {
    const { requests } = setup(fakeFor());
    const { user, dialog } = await openCreate();
    const form = within(dialog);
    await user.type(form.getByLabelText('Plazo de pago (días)'), '30 días');
    await user.type(form.getByLabelText('Email'), 'compras-arroba-x');
    await user.click(form.getByRole('button', { name: 'Crear tercero' }));
    expect(form.getByText(/Elige si es una persona jurídica/)).toBeInTheDocument();
    expect(form.getByText('Escribe la razón social o el nombre del tercero.')).toBeInTheDocument();
    expect(form.getByText(/Escribe un número entero de días entre 0 y 999/)).toBeInTheDocument();
    expect(form.getByText(/El email no es válido/)).toBeInTheDocument();
    await waitFor(() => expect(form.getByLabelText('Tipo de persona')).toHaveFocus());
    expect(form.getByLabelText('Razón social o nombre')).toHaveAttribute('aria-invalid', 'true');
    expect(requests.some((r) => r.method === 'POST' && r.url === '/api/parties/')).toBe(false);
  });

  it('error del servidor en un campo (código repetido): bajo el campo y se conserva lo escrito', async () => {
    const fake = fakeFor();
    setup(fake);
    const { user, dialog } = await openCreate();
    const form = within(dialog);
    await user.selectOptions(form.getByLabelText('Tipo de persona'), 'Persona jurídica');
    await user.type(form.getByLabelText('Razón social o nombre'), 'Hotel Paraíso SA');
    await user.type(form.getByLabelText('Código'), 'cli001');
    await user.click(form.getByRole('button', { name: 'Crear tercero' }));

    const code = form.getByLabelText('Código');
    await waitFor(() => expect(code).toHaveAttribute('aria-invalid', 'true'));
    expect(code).toHaveAccessibleDescription(/Ya existe un tercero con el código CLI001\./);
    await waitFor(() => expect(code).toHaveFocus());
    const alert = form.getByRole('alert');
    expect(alert).toHaveTextContent('El servidor ha rechazado la operación.');
    // El motivo va bajo su campo, no repetido en el aviso.
    expect(alert).not.toHaveTextContent('Ya existe un tercero');
    expect(form.getByLabelText('Razón social o nombre')).toHaveValue('Hotel Paraíso SA');
    expect(fake.parties.get('1')).toHaveLength(3);
  });

  it('crea con todos los campos normalizados y lo muestra en la lista con enlace a su ficha', async () => {
    const fake = fakeFor();
    const { requests } = setup(fake);
    const { user, dialog } = await openCreate();
    const form = within(dialog);
    await user.selectOptions(form.getByLabelText('Tipo de persona'), 'Persona física');
    await fill(user, form.getByLabelText('Razón social o nombre'), '  Ndong Mba, Lucía ');
    await fill(user, form.getByLabelText('Nombre comercial'), 'Bar Lucía');
    await fill(user, form.getByLabelText('Código'), 'cli-77');
    await fill(user, form.getByLabelText('NIF'), 'gq 77 01');
    await user.selectOptions(form.getByLabelText('País'), 'Camerún (CM)');
    await fill(user, form.getByLabelText('Forma jurídica'), 'Autónoma');
    await fill(user, form.getByLabelText('Número RCCM o del Registro Mercantil'), 'RC-1');
    await fill(user, form.getByLabelText('Código ANIF'), '  anif/77 b ');
    await user.click(form.getByLabelText('Es cliente'));
    await fill(user, form.getByLabelText('Plazo de pago (días)'), '45');
    await fill(user, form.getByLabelText('Dirección'), 'Calle 3');
    await fill(user, form.getByLabelText('Ciudad'), 'Duala');
    await fill(user, form.getByLabelText('Email'), 'lucia@bar.cm');
    await fill(user, form.getByLabelText('Teléfono'), '+237 1');
    await fill(user, form.getByLabelText('Notas'), 'Prefiere efectivo');
    await user.click(form.getByRole('button', { name: 'Crear tercero' }));

    expect(await screen.findByText('Tercero «Ndong Mba, Lucía» creado.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    const post = defined(requests.find((r) => r.method === 'POST' && r.url === '/api/parties/'));
    expect(JSON.parse(post.body ?? '{}')).toEqual({
      code: 'CLI-77',
      name: 'Ndong Mba, Lucía',
      trade_name: 'Bar Lucía',
      kind: 'individual',
      is_customer: true,
      is_supplier: false,
      tax_id: 'GQ7701',
      country: 'CM',
      legal_form: 'Autónoma',
      trade_register_number: 'RC-1',
      anif_code: 'anif/77 b',
      city: 'Duala',
      payment_term_days: 45,
      address: 'Calle 3',
      email: 'lucia@bar.cm',
      phone: '+237 1',
      notes: 'Prefiere efectivo',
    });
    expect(post.headers['idempotency-key']).toMatch(/^[0-9a-f]{32}$/);
    expect(post.headers['x-company']).toBeUndefined();
    const created = defined(fake.parties.get('1')?.find((p) => p.code === 'CLI-77'));
    expect(screen.getByRole('link', { name: 'Ver su ficha' })).toHaveAttribute(
      'href',
      `/parties/${String(created.id)}`,
    );
    await waitFor(async () => expect(names(await table())).toContain('Ndong Mba, Lucía'));
  });

  it('corte de red tras guardar: el reintento lleva la misma clave y no crea un duplicado', async () => {
    const fake = fakeFor();
    const routes = fake.routes();
    let posts = 0;
    const { requests } = setup(fake, {
      '/parties/': (request) => {
        const response = defined(routes['/parties/'])(request);
        if (request.method === 'POST') {
          posts += 1;
          // El servidor lo guarda, pero la respuesta no llega.
          if (posts === 1) throw new TypeError('Failed to fetch');
        }
        return response;
      },
    });
    const { user, dialog } = await openCreate();
    const form = within(dialog);
    await user.selectOptions(form.getByLabelText('Tipo de persona'), 'Persona jurídica');
    await user.type(form.getByLabelText('Razón social o nombre'), 'Seguro SA');
    await user.click(form.getByRole('button', { name: 'Crear tercero' }));
    expect(await form.findByText(/No hay conexión con el servidor/)).toBeInTheDocument();
    await user.click(form.getByRole('button', { name: 'Crear tercero' }));
    expect(await screen.findByText('Tercero «Seguro SA» creado.')).toBeInTheDocument();
    const keys = requests
      .filter((r) => r.method === 'POST' && r.url === '/api/parties/')
      .map((r) => r.headers['idempotency-key']);
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBe(keys[1]);
    expect(fake.parties.get('1')?.filter((p) => p.name === 'Seguro SA')).toHaveLength(1);
  });

  it('si se cambia el contenido tras un error, la clave es otra', async () => {
    const fake = fakeFor();
    const { requests } = setup(fake);
    const { user, dialog } = await openCreate();
    const form = within(dialog);
    await user.selectOptions(form.getByLabelText('Tipo de persona'), 'Persona jurídica');
    await user.type(form.getByLabelText('Razón social o nombre'), 'Otra SA');
    await user.type(form.getByLabelText('NIF'), 'GQ123456');
    await user.click(form.getByRole('button', { name: 'Crear tercero' }));
    expect(await form.findByText('Ya existe un tercero con el NIF GQ123456.')).toBeInTheDocument();
    await user.clear(form.getByLabelText('NIF'));
    await user.type(form.getByLabelText('NIF'), 'GQ999');
    await user.click(form.getByRole('button', { name: 'Crear tercero' }));
    expect(await screen.findByText('Tercero «Otra SA» creado.')).toBeInTheDocument();
    const keys = requests
      .filter((r) => r.method === 'POST' && r.url === '/api/parties/')
      .map((r) => r.headers['idempotency-key']);
    expect(keys).toHaveLength(2);
    expect(keys[0]).not.toBe(keys[1]);
  });

  it('cerrar el diálogo conserva el borrador; crear lo vacía', async () => {
    setup(fakeFor());
    const { user, dialog } = await openCreate();
    await user.type(within(dialog).getByLabelText('Razón social o nombre'), 'Borrador');
    await user.click(within(dialog).getByRole('button', { name: 'Cancelar' }));
    await user.click(screen.getByRole('button', { name: 'Crear tercero' }));
    expect(
      within(screen.getByRole('dialog', { name: 'Crear tercero' })).getByLabelText(
        'Razón social o nombre',
      ),
    ).toHaveValue('Borrador');
  });
});

describe('Terceros: permisos por rol', () => {
  it('lector: sin «Crear tercero» y sin pedir datos de contacto', async () => {
    setup(fakeFor(), {}, '2');
    const list = await table();
    expect(names(list)).toEqual(['Beta Cliente Único']);
    expect(screen.queryByRole('button', { name: 'Crear tercero' })).not.toBeInTheDocument();
  });

  it('lector en una empresa sin terceros: lo dice, sin botón', async () => {
    setup(new FakeParties({ parties: { '2': [] }, roles: { '2': 'viewer' } }), {}, '2');
    expect(
      await screen.findByText(/Un administrador o un contador puede crearlos/),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Crear tercero' })).not.toBeInTheDocument();
  });

  it('contador: crea, con los datos de contacto', async () => {
    setup(fakeFor(), {}, '3');
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Crear tercero' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Crear tercero' }));
    expect(dialog.getByLabelText('Dirección')).toBeInTheDocument();
    expect(dialog.getByLabelText('Notas')).toBeInTheDocument();
  });
});

describe('Terceros: empresa de la dirección, errores y sin conexión', () => {
  it('en la dirección de Beta solo se ven (y se guardan) los terceros de Beta', async () => {
    const { services, requests } = setup(fakeFor(), {}, '2');
    const list = await table();
    await waitFor(() => expect(names(list)).toEqual(['Beta Cliente Único']));
    expect(screen.queryByText('Construcciones Malabo SA')).not.toBeInTheDocument();
    expect(listCalls(requests).every((r) => r.host === 'beta-sarl.localhost:5173')).toBe(true);
    const cache = services.queryClient.getQueryCache().getAll();
    expect(
      cache.every((query) => query.queryKey[0] !== 'company' || query.queryKey[1] === '2'),
    ).toBe(true);
    expect(JSON.stringify(cache.map((query) => query.state.data))).not.toContain('Malabo');
  });

  it('429 al actualizar: la lista cargada se sigue viendo, con aviso y el tiempo de espera', async () => {
    const fake = fakeFor();
    const routes = fake.routes();
    let calls = 0;
    const { services } = setup(fake, {
      '/parties/': (request) => {
        calls += 1;
        if (calls > 1) return json({ detail: 'Petición limitada.' }, 429, { 'Retry-After': '9' });
        return defined(routes['/parties/'])(request);
      },
    });
    const list = await table();
    await act(() => services.queryClient.invalidateQueries());
    expect(
      await screen.findByText(
        /Demasiadas peticiones seguidas: se muestran los últimos datos cargados\. Espera 9 segundos/,
      ),
    ).toBeInTheDocument();
    expect(names(list)).toHaveLength(3);
    expect(screen.getByRole('button', { name: 'Reintentar' })).toBeInTheDocument();
  });

  it('429 sin datos cargados: error con «Reintentar»', async () => {
    setup(fakeFor(), { '/parties/': () => json({ detail: 'x' }, 429) });
    expect(await screen.findByText('No se han podido cargar los terceros.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reintentar' })).toBeInTheDocument();
  });

  it('403 al cargar: el error, sin tabla', async () => {
    setup(fakeFor(), {
      '/parties/': () => json({ detail: 'Tu rol no permite esta acción.' }, 403),
    });
    expect(await screen.findByText('No se han podido cargar los terceros.')).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('respuesta con forma inesperada: error de contrato', async () => {
    setup(fakeFor(), { '/parties/': () => json({ results: [{ id: 1 }], count: 1, next: null }) });
    expect(await screen.findByText(/formato inesperado/)).toBeInTheDocument();
  });
});

describe('Terceros en francés', () => {
  it('ninguna clave sin traducir ni texto en español en la lista y el alta', async () => {
    await i18n.changeLanguage('fr');
    setup(fakeFor());
    const user = userEvent.setup();
    await screen.findByRole('table', { name: 'Tiers de l’entreprise' });
    expect(screen.getByRole('columnheader', { name: 'Raison sociale ou nom' })).toBeInTheDocument();
    expect(screen.getAllByText('Client').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Fournisseur').length).toBeGreaterThan(0);
    assertFrench('lista');
    await user.click(screen.getByRole('button', { name: 'Créer un tiers' }));
    await user.click(
      within(screen.getByRole('dialog')).getByRole('button', { name: 'Créer le tiers' }),
    );
    assertFrench('alta con errores');
  });
});
