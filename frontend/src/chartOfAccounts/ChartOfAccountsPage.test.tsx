import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import i18n from '../i18n';
import { account, FakeAccounting, sampleChart } from '../test/fakeAccounting';
import { defined, json, meFor, type RecordedRequest, type TestCompanyId } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

/**
 * Aplicación abierta en la dirección de la empresa `company`: Alfa (1) admin (XAF),
 * Beta (2) lector (EUR), Gamma (3) contador.
 */
function setup(
  fake: FakeAccounting,
  extra: Record<string, (r: RecordedRequest) => Response | Promise<Response>> = {},
  company: TestCompanyId = '1',
) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor(company)),
      ...fake.routes(),
      ...extra,
    },
    '/chart-of-accounts',
    { company },
  );
}

const table = () => screen.findByRole('table', { name: 'Cuentas del plan' });

function codes(tableElement: HTMLElement): string[] {
  return within(tableElement)
    .getAllByRole('row')
    .slice(1)
    .map((row) => within(row).getAllByRole('cell')[0]?.textContent ?? '');
}

function rowOf(tableElement: HTMLElement, code: string): HTMLElement {
  const row = within(tableElement)
    .getAllByRole('row')
    .find((r) => within(r).queryAllByRole('cell')[0]?.textContent === code);
  if (!row) throw new Error(`Sin fila para ${code}`);
  return row;
}

describe('Plan de cuentas: listado', () => {
  it('muestra el plan jerárquico ordenado por código con clase, asientos, tercero y estado', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    setup(fake);
    const list = await table();

    expect(screen.getByRole('heading', { level: 1, name: 'Plan de cuentas' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Plan de cuentas' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(
      within(list)
        .getAllByRole('columnheader')
        .map((h) => h.textContent),
    ).toEqual([
      'Código',
      'Nombre',
      'Clase',
      'Admite asientos',
      'Exige tercero',
      'Estado',
      'Acciones',
    ]);
    expect(codes(list)).toEqual(['4', '41', '411', '5', '52', '57']);

    // Sangrado por profundidad.
    const codeSpan = (code: string) =>
      within(rowOf(list, code)).getAllByRole('cell')[0]?.firstChild;
    expect(codeSpan('411')).toHaveAttribute('data-depth', '2');
    expect(codeSpan('41')).toHaveAttribute('data-depth', '1');
    expect(codeSpan('4')).toHaveAttribute('data-depth', '0');

    const r411 = within(rowOf(list, '411'));
    expect(r411.getByText('Clientes')).toBeInTheDocument();
    const cells411 = r411.getAllByRole('cell').map((c) => c.textContent);
    expect(cells411.slice(2, 6)).toEqual(['4', 'Sí', 'Sí', 'Activa']);

    const cells41 = within(rowOf(list, '41'))
      .getAllByRole('cell')
      .map((c) => c.textContent);
    expect(cells41.slice(2, 6)).toEqual(['4', 'No: solo agrupación', 'No', 'Activa']);
    const cells52 = within(rowOf(list, '52'))
      .getAllByRole('cell')
      .map((c) => c.textContent);
    expect(cells52.slice(3, 6)).toEqual(['No: desactivada', 'No', 'Desactivada']);

    expect(screen.getByText('Se muestran 6 de 6 cuentas.')).toBeInTheDocument();
  });

  it('pide todas las páginas de la lista, sin cabecera de empresa (la del Host)', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    fake.maxPageSize = 4;
    const { requests } = setup(fake);
    const list = await table();
    expect(codes(list)).toHaveLength(6);
    const listCalls = requests.filter((r) => r.url.startsWith('/api/accounting/accounts/?'));
    expect(listCalls.map((r) => r.url)).toEqual([
      '/api/accounting/accounts/?page=1&page_size=500',
      '/api/accounting/accounts/?page=2&page_size=500',
    ]);
    expect(listCalls.every((r) => r.host === 'alfa.localhost:5173')).toBe(true);
    expect(listCalls.every((r) => !('x-company' in r.headers))).toBe(true);
  });

  it('busca por prefijo de código y por nombre sin distinguir acentos', async () => {
    const fake = new FakeAccounting({
      accounts: { '1': [...sampleChart(), account(7, '4711', 'Débitos diversos', { parent: 1 })] },
    });
    setup(fake);
    const user = userEvent.setup();
    const list = await table();
    const search = screen.getByLabelText('Buscar por código o nombre');

    await user.type(search, '41');
    expect(codes(list)).toEqual(['41', '411']);
    expect(screen.getByText('Se muestran 2 de 7 cuentas.')).toBeInTheDocument();

    await user.clear(search);
    await user.type(search, 'debitos');
    expect(codes(list)).toEqual(['4711']);

    await user.clear(search);
    await user.type(search, 'CAJA');
    expect(codes(list)).toEqual(['57']);

    await user.clear(search);
    await user.type(search, 'no existe');
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.getByText(/Ninguna cuenta coincide con la búsqueda/)).toBeInTheDocument();
  });

  it('filtra por cuentas activas o desactivadas', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    setup(fake);
    const user = userEvent.setup();
    const list = await table();
    const filter = screen.getByLabelText('Estado');
    await user.selectOptions(filter, 'Solo desactivadas');
    expect(codes(list)).toEqual(['52']);
    await user.selectOptions(filter, 'Solo activas');
    expect(codes(list)).toEqual(['4', '41', '411', '5', '57']);
    await user.selectOptions(filter, 'Todos los estados');
    expect(codes(list)).toHaveLength(6);
  });

  it('si la carga falla muestra el error y «Reintentar» vuelve a pedirla', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    let fail = true;
    const routes = fake.routes();
    setup(fake, {
      '/accounting/accounts/': (request) =>
        fail
          ? json({ detail: 'Error interno del servidor.' }, 500)
          : defined(routes['/accounting/accounts/'])(request),
    });
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('No se ha podido cargar el plan de cuentas.');
    expect(alert).toHaveTextContent('El servidor no ha podido atender la petición.');
    fail = false;
    await userEvent.setup().click(within(alert).getByRole('button', { name: 'Reintentar' }));
    expect(codes(await table())).toHaveLength(6);
  });

  it('sin conexión lo dice en lugar de mostrar un error genérico', async () => {
    const fake = new FakeAccounting();
    setup(fake, {
      '/accounting/accounts/': () => Promise.reject(new TypeError('Failed to fetch')),
    });
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('No hay conexión con el servidor.');
  });
});

describe('Plan de cuentas: crear cuenta', () => {
  it('valida en el navegador antes de enviar', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    const { requests } = setup(fake);
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear cuenta' });
    await user.click(within(dialog).getByRole('button', { name: 'Crear cuenta' }));
    expect(within(dialog).getByText('Escribe el código de la cuenta.')).toBeInTheDocument();
    expect(within(dialog).getByText('Escribe el nombre de la cuenta.')).toBeInTheDocument();
    await waitFor(() => expect(within(dialog).getByLabelText('Código')).toHaveFocus());

    await user.type(within(dialog).getByLabelText('Código'), '41.1');
    await user.click(within(dialog).getByRole('button', { name: 'Crear cuenta' }));
    expect(within(dialog).getByText(/solo puede contener dígitos \(0 a 9\)/)).toBeInTheDocument();

    await user.clear(within(dialog).getByLabelText('Código'));
    await user.type(within(dialog).getByLabelText('Código'), '411');
    await user.click(within(dialog).getByRole('button', { name: 'Crear cuenta' }));
    expect(
      within(dialog).getByText('Ya existe la cuenta 411. Usa otro código.'),
    ).toBeInTheDocument();
    expect(requests.some((r) => r.method === 'POST' && r.url === '/api/accounting/accounts/')).toBe(
      false,
    );
  });

  it('muestra la cuenta padre que tendrá la nueva cuenta', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    setup(fake);
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear cuenta' });
    await user.type(within(dialog).getByLabelText('Código'), '4111');
    expect(within(dialog).getByText('Cuenta padre: 411 Clientes.')).toBeInTheDocument();
    await user.clear(within(dialog).getByLabelText('Código'));
    await user.type(within(dialog).getByLabelText('Código'), '521');
    expect(within(dialog).getByText(/La cuenta padre 52 está desactivada/)).toBeInTheDocument();
  });

  it('pone el error del servidor bajo su campo y conserva lo escrito', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    setup(fake, {
      '/accounting/accounts/': (request) =>
        request.method === 'POST'
          ? json(
              { name: ['El nombre no puede contener caracteres de control ni invisibles.'] },
              400,
            )
          : defined(fake.routes()['/accounting/accounts/'])(request),
    });
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear cuenta' });
    await user.type(within(dialog).getByLabelText('Código'), '4112');
    await user.type(within(dialog).getByLabelText('Nombre'), 'Clientes dudosos');
    await user.click(within(dialog).getByRole('button', { name: 'Crear cuenta' }));

    const name = within(dialog).getByLabelText('Nombre');
    await waitFor(() => expect(name).toHaveAttribute('aria-invalid', 'true'));
    expect(name).toHaveAccessibleDescription(
      'El nombre no puede contener caracteres de control ni invisibles.',
    );
    expect(name).toHaveValue('Clientes dudosos');
    expect(within(dialog).getByLabelText('Código')).toHaveValue('4112');
    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      'El servidor ha rechazado la operación.',
    );
  });

  it('muestra la regla de negocio del servidor (detail) en el diálogo', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    setup(fake, {
      '/accounting/accounts/': (request) =>
        request.method === 'POST'
          ? json({ detail: 'La cuenta 411 ya tiene movimientos: no admite subcuentas.' }, 400)
          : defined(fake.routes()['/accounting/accounts/'])(request),
    });
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear cuenta' });
    await user.type(within(dialog).getByLabelText('Código'), '4113');
    await user.type(within(dialog).getByLabelText('Nombre'), 'Clientes, efectos');
    await user.click(within(dialog).getByRole('button', { name: 'Crear cuenta' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Motivo indicado por el servidor: La cuenta 411 ya tiene movimientos: no admite subcuentas.',
    );
  });

  it('crea la cuenta, la añade al plan y lo anuncia', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    const { requests } = setup(fake);
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear cuenta' });
    await user.type(within(dialog).getByLabelText('Código'), '4111');
    await user.type(within(dialog).getByLabelText('Nombre'), 'Clientes nacionales');
    await user.click(within(dialog).getByLabelText('Exige tercero en cada línea'));
    await user.click(within(dialog).getByRole('button', { name: 'Crear cuenta' }));

    expect(await screen.findByText('Cuenta 4111 creada.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    const post = requests.find((r) => r.method === 'POST' && r.url.includes('/accounting/'));
    expect(JSON.parse(post?.body ?? '{}')).toEqual({
      code: '4111',
      name: 'Clientes nacionales',
      requires_party: true,
    });
    expect(post?.headers['x-company']).toBeUndefined();
    await waitFor(async () => expect(codes(await table())).toContain('4111'));
  });
});

describe('Plan de cuentas: activar y desactivar', () => {
  it('desactivar una cuenta con subcuentas activas muestra el motivo del servidor', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    setup(fake);
    const user = userEvent.setup();
    await table();
    await user.click(
      screen.getByRole('button', { name: 'Desactivar la cuenta 41 Clientes y cuentas asociadas' }),
    );
    const dialog = screen.getByRole('dialog', { name: 'Desactivar la cuenta 41' });
    expect(dialog).toHaveTextContent('Solo se puede desactivar si tiene saldo cero');
    await user.click(within(dialog).getByRole('button', { name: 'Desactivar cuenta' }));
    const alert = await within(dialog).findByRole('alert');
    expect(alert).toHaveTextContent(
      'La cuenta 41 tiene subcuentas activas (411): desactívalas antes.',
    );
    expect(screen.getByRole('dialog', { name: 'Desactivar la cuenta 41' })).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Cancelar' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('reactivar una subcuenta con el padre desactivado muestra el motivo', async () => {
    const chart = sampleChart();
    chart.push(account(8, '521', 'Banco A', { parent: 5, is_active: false }));
    const fake = new FakeAccounting({ accounts: { '1': chart } });
    setup(fake);
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Activar la cuenta 521 Banco A' }));
    const dialog = screen.getByRole('dialog', { name: 'Activar la cuenta 521' });
    await user.click(within(dialog).getByRole('button', { name: 'Activar cuenta' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'La cuenta 52 está desactivada: reactívala antes que su subcuenta 521.',
    );
  });

  it('desactiva una cuenta sin subcuentas ni saldo y actualiza la fila', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    setup(fake);
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Desactivar la cuenta 411 Clientes' }));
    const dialog = screen.getByRole('dialog', { name: 'Desactivar la cuenta 411' });
    await user.click(within(dialog).getByRole('button', { name: 'Desactivar cuenta' }));
    expect(await screen.findByText('Cuenta 411 desactivada.')).toBeInTheDocument();
    await waitFor(async () => {
      expect(within(rowOf(await table(), '411')).getByText('Desactivada')).toBeInTheDocument();
    });
    expect(
      screen.getByRole('button', { name: 'Activar la cuenta 411 Clientes' }),
    ).toBeInTheDocument();
  });
});

describe('Plan de cuentas: editar', () => {
  it('el administrador cambia nombre e indicadores con una petición por cambio', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    const { requests } = setup(fake);
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Editar la cuenta 57 Caja' }));
    const dialog = screen.getByRole('dialog', { name: 'Editar la cuenta 57' });
    expect(dialog).toHaveTextContent('El código 57 no se puede cambiar.');
    const name = within(dialog).getByLabelText('Nombre');
    await user.clear(name);
    await user.type(name, 'Caja central');
    await user.click(within(dialog).getByLabelText('Exige tercero en cada línea'));
    await user.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    expect(await screen.findByText('Cuenta 57 guardada.')).toBeInTheDocument();
    const posts = requests
      .filter((r) => r.method === 'POST' && r.url.includes('/accounting/'))
      .map((r) => [r.url, r.body]);
    expect(posts).toEqual([
      ['/api/accounting/accounts/6/rename/', JSON.stringify({ name: 'Caja central' })],
      ['/api/accounting/accounts/6/require-party/', '{}'],
    ]);
    await waitFor(async () =>
      expect(within(rowOf(await table(), '57')).getByText('Caja central')).toBeInTheDocument(),
    );
  });

  it('sin cambios no envía nada y lo dice', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    const { requests } = setup(fake);
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Editar la cuenta 57 Caja' }));
    const dialog = screen.getByRole('dialog', { name: 'Editar la cuenta 57' });
    await user.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    expect(within(dialog).getByText('No has cambiado nada.')).toBeInTheDocument();
    expect(requests.some((r) => r.method === 'POST' && r.url.includes('/accounting/'))).toBe(false);
  });
});

describe('Plan de cuentas: permisos por rol', () => {
  it('el lector no ve ningún botón de escritura ni la columna de acciones', async () => {
    const fake = new FakeAccounting({ accounts: { '2': sampleChart() } });
    setup(fake, {}, '2');
    const list = await table();
    expect(within(list).queryByRole('columnheader', { name: 'Acciones' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Crear cuenta' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Editar/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Desactivar/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Activar/ })).not.toBeInTheDocument();
  });

  it('el contador crea y edita el nombre, pero no activa ni cambia indicadores', async () => {
    const fake = new FakeAccounting({ accounts: { '3': sampleChart() } });
    setup(fake, {}, '3');
    const user = userEvent.setup();
    await table();
    expect(screen.getByRole('button', { name: 'Crear cuenta' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Desactivar/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Editar la cuenta 57 Caja' }));
    const dialog = screen.getByRole('dialog', { name: 'Editar la cuenta 57' });
    expect(within(dialog).getByLabelText('Nombre')).toBeEnabled();
    expect(within(dialog).getByLabelText('Admite asientos (cuenta de movimiento)')).toBeDisabled();
    expect(within(dialog).getByLabelText('Exige tercero en cada línea')).toBeDisabled();
    await user.click(within(dialog).getByRole('button', { name: 'Cancelar' }));

    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const create = screen.getByRole('dialog', { name: 'Crear cuenta' });
    expect(within(create).queryByLabelText(/Solo de agrupación/)).not.toBeInTheDocument();
    expect(within(create).queryByLabelText('Exige tercero en cada línea')).not.toBeInTheDocument();
  });

  it('si el servidor deniega la acción, se muestra el motivo', async () => {
    const fake = new FakeAccounting({
      accounts: { '1': sampleChart() },
      roles: { '1': 'accountant' },
    });
    setup(fake);
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Desactivar la cuenta 411 Clientes' }));
    const dialog = screen.getByRole('dialog', { name: 'Desactivar la cuenta 411' });
    await user.click(within(dialog).getByRole('button', { name: 'Desactivar cuenta' }));
    const alert = await within(dialog).findByRole('alert');
    expect(alert).toHaveTextContent('Tu rol no permite esta acción en esta empresa.');
    expect(alert).toHaveTextContent(
      'Motivo indicado por el servidor: Tu rol no permite esta acción.',
    );
  });
});

describe('Plan de cuentas: plan vacío', () => {
  it('el administrador carga la plantilla SYSCOHADA en el idioma de la interfaz', async () => {
    const fake = new FakeAccounting({ accounts: { '1': [] } });
    const { requests } = setup(fake);
    const user = userEvent.setup();
    expect(
      await screen.findByRole('heading', { name: 'El plan de cuentas está vacío' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('note')).toHaveTextContent('no son oficiales y están POR VERIFICAR');
    expect(screen.queryByRole('table')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Cargar plantilla SYSCOHADA' }));
    const dialog = screen.getByRole('dialog', { name: 'Cargar la plantilla SYSCOHADA' });
    expect(dialog).toHaveTextContent('se cargarán en español');
    await user.click(within(dialog).getByRole('button', { name: 'Cargar plantilla' }));

    expect(
      await screen.findByText('Plantilla SYSCOHADA cargada: 2 cuentas creadas.'),
    ).toBeInTheDocument();
    expect(codes(await table())).toEqual(['1', '10']);
    const post = requests.find((r) => r.url === '/api/accounting/accounts/load-template/');
    expect(JSON.parse(post?.body ?? '{}')).toEqual({ language: 'es' });
  });

  it('en francés pide la plantilla en francés', async () => {
    await i18n.changeLanguage('fr');
    try {
      const fake = new FakeAccounting({ accounts: { '1': [] } });
      const { requests } = setup(fake);
      const user = userEvent.setup();
      await user.click(await screen.findByRole('button', { name: 'Charger le modèle SYSCOHADA' }));
      const dialog = screen.getByRole('dialog', { name: 'Charger le modèle SYSCOHADA' });
      expect(dialog).toHaveTextContent('chargés en français');
      await user.click(within(dialog).getByRole('button', { name: 'Charger le modèle' }));
      expect(await screen.findByText('Comptes de ressources durables')).toBeInTheDocument();
      const post = requests.find((r) => r.url === '/api/accounting/accounts/load-template/');
      expect(JSON.parse(post?.body ?? '{}')).toEqual({ language: 'fr' });
    } finally {
      await i18n.changeLanguage('es');
    }
  });

  it('el lector ve el plan vacío sin botón de plantilla ni de crear', async () => {
    const fake = new FakeAccounting({ accounts: { '2': [] } });
    setup(fake, {}, '2');
    expect(
      await screen.findByText(
        'Solo un administrador de la empresa puede cargar la plantilla SYSCOHADA.',
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Cargar plantilla SYSCOHADA' }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Crear cuenta' })).not.toBeInTheDocument();
  });

  it('el contador no puede cargar la plantilla pero sí crear cuentas', async () => {
    const fake = new FakeAccounting({ accounts: { '3': [] } });
    setup(fake, {}, '3');
    expect(
      await screen.findByText(
        'Solo un administrador de la empresa puede cargar la plantilla SYSCOHADA.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Crear cuenta' })).toBeInTheDocument();
  });
});

describe('Plan de cuentas: fin de sesión', () => {
  it('al cerrar sesión se vacía la caché de datos', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    const { services } = setup(fake, {
      '/auth/logout/': () => new Response(null, { status: 204 }),
    });
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Cerrar sesión' }));
    await user.click(screen.getByRole('button', { name: 'Sí, cerrar sesión' }));
    await screen.findByRole('heading', { name: 'Acceder' });
    expect(services.queryClient.getQueryCache().getAll()).toHaveLength(0);
  });
});

describe('Plan de cuentas: añadir las cuentas oficiales que faltan', () => {
  const OPEN = 'Añadir cuentas oficiales';
  const official = [
    { code: '411', name: 'Clientes' },
    { code: '4111', name: 'Clientes oficiales' },
    { code: '521', name: 'Bancos locales' },
    { code: '42', name: 'Personal' },
    { code: '421', name: 'Personal, anticipos' },
  ];

  function withOfficial(role: 'admin' | 'accountant' | 'viewer' = 'admin') {
    const fake = new FakeAccounting({
      accounts: { '1': sampleChart() },
      roles: { '1': role },
    });
    fake.officialAccounts = official;
    return fake;
  }

  it('dice cuántas se añaden, cuáles no caben y por qué, y las añade', async () => {
    const { requests } = setup(withOfficial());
    const user = userEvent.setup();
    const list = await table();
    await user.click(await screen.findByRole('button', { name: OPEN }));
    const dialog = screen.getByRole('dialog', { name: 'Añadir las cuentas oficiales' });
    expect(within(dialog).getByText(/Se añadirán 2 cuentas del plan oficial/)).toBeInTheDocument();
    expect(within(dialog).getByText(/2 cuentas oficiales no se añaden/)).toBeInTheDocument();
    const branches = within(dialog)
      .getAllByRole('listitem')
      .map((item) => item.textContent);
    expect(branches[0]).toMatch(/^411 Clientes: admite asientos4111$/);
    expect(branches[1]).toMatch(/^52 .*: está desactivada521$/);

    await user.click(within(dialog).getByRole('button', { name: 'Añadir cuentas' }));
    expect(await screen.findByText('2 cuentas oficiales añadidas.')).toBeInTheDocument();
    await waitFor(() =>
      expect(codes(list)).toEqual(['4', '41', '411', '42', '421', '5', '52', '57']),
    );
    // Ya no falta ninguna que quepa: el botón desaparece.
    await waitFor(() => expect(screen.queryByRole('button', { name: OPEN })).toBeNull());
    const post = requests.find((r) => r.method === 'POST' && r.url.includes('complete-template'));
    expect(JSON.parse(post?.body ?? '')).toEqual({ language: 'es' });
  });

  it('avisa de las cuentas propias que cambian de sitio', async () => {
    const fake = withOfficial();
    fake.accounts.get('1')?.push(account(90, '4219', 'Anticipo de Juan', { parent: 1 }));
    setup(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: OPEN }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText(/Estas cuentas tuyas cambian de sitio/)).toBeInTheDocument();
    expect(
      within(dialog).getByText('Pasa a colgar de 421 Personal, anticipos'),
    ).toBeInTheDocument();
  });

  it('sin nada que añadir no hay botón', async () => {
    const fake = withOfficial();
    fake.officialAccounts = [{ code: '411', name: 'Clientes' }];
    const { requests } = setup(fake);
    await table();
    await waitFor(() =>
      expect(requests.some((r) => r.url.includes('complete-template'))).toBe(true),
    );
    expect(screen.queryByRole('button', { name: OPEN })).toBeNull();
  });

  it('si el servidor falla, lo dice en el diálogo y no lo cierra', async () => {
    const fake = withOfficial();
    const routes = fake.routes();
    setup(fake, {
      '/accounting/accounts/complete-template/': (request) =>
        request.method === 'POST'
          ? json({ detail: 'x' }, 500)
          : defined(routes['/accounting/accounts/complete-template/'])(request),
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: OPEN }));
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Añadir cuentas' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(i18n.t('errors.api.server'));
  });

  it('quien no es administrador ni lo pide ni lo ve', async () => {
    const { requests } = setup(withOfficial(), {}, '3');
    await screen.findByRole('heading', { level: 1, name: 'Plan de cuentas' });
    await waitFor(() =>
      expect(requests.some((r) => r.url.startsWith('/api/accounting/accounts/?'))).toBe(true),
    );
    expect(requests.some((r) => r.url.includes('complete-template'))).toBe(false);
    expect(screen.queryByRole('button', { name: OPEN })).toBeNull();
  });
});

describe('Plan de cuentas: plan largo', () => {
  /** 1 clase, 10 cuentas de dos cifras y 100 de tres. */
  function longChart() {
    const list = [account(1, '6', 'Gastos')];
    for (let main = 0; main < 10; main += 1) {
      const id = 10 + main;
      list.push(account(id, `6${String(main)}`, `Grupo ${String(main)}`, { parent: 1 }));
      for (let sub = 0; sub < 10; sub += 1) {
        list.push(
          account(100 + main * 10 + sub, `6${String(main)}${String(sub)}`, `Gasto ${String(sub)}`, {
            parent: id,
            allows_posting: true,
          }),
        );
      }
    }
    return list;
  }

  it('se abre por las cuentas de dos cifras y cada rama se despliega', async () => {
    setup(new FakeAccounting({ accounts: { '1': longChart() } }));
    const user = userEvent.setup();
    const list = await table();
    expect(codes(list)).toHaveLength(11);
    expect(screen.getByText('Se muestran 11 de 111 cuentas.')).toBeInTheDocument();

    const branch = screen.getByRole('button', { name: 'Subcuentas de 62 Grupo 2' });
    expect(branch).toHaveAttribute('aria-expanded', 'false');
    await user.click(branch);
    expect(branch).toHaveAttribute('aria-expanded', 'true');
    expect(codes(list)).toHaveLength(21);
    expect(codes(list)).toContain('625');
    expect(codes(list)).not.toContain('615');
  });

  it('al buscar lista todas las coincidencias, sin flechas, y al borrar vuelve a plegarse', async () => {
    setup(new FakeAccounting({ accounts: { '1': longChart() } }));
    const user = userEvent.setup();
    const list = await table();
    const search = screen.getByLabelText('Buscar por código o nombre');
    await user.type(search, '64');
    await waitFor(() => expect(codes(list)).toHaveLength(11));
    expect(screen.queryByRole('button', { name: /^Subcuentas de/ })).toBeNull();
    await user.clear(search);
    await waitFor(() => expect(codes(list)).toHaveLength(11));
    expect(codes(list)).toContain('69');
  });

  it('una cuenta recién creada se ve aunque su rama estuviera plegada', async () => {
    setup(new FakeAccounting({ accounts: { '1': longChart() } }));
    const user = userEvent.setup();
    const list = await table();
    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear cuenta' });
    await user.type(within(dialog).getByLabelText('Código'), '6251');
    await user.type(within(dialog).getByLabelText('Nombre'), 'Seguro del coche');
    await user.click(within(dialog).getByRole('button', { name: 'Crear cuenta' }));
    await waitFor(() => expect(codes(list)).toContain('6251'));
  });
});
