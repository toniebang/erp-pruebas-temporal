/**
 * Pruebas adversariales del Plan de cuentas (sesión F2): cierre de sesión con peticiones
 * en vuelo, errores HTTP, contenido hostil, códigos raros, planes grandes y doble envío.
 * (Las carreras al cambiar de empresa desaparecen con D-111: la empresa es la de la
 * dirección y no se cambia dentro de una pestaña.)
 */
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';
import i18n from '../i18n';
import { account, FakeAccounting, type RawAccount, sampleChart } from '../test/fakeAccounting';
import { defined, json, ME_BODY, type RecordedRequest } from '../test/fakeApi';
import { assertFrench } from '../test/assertFrench';
import { renderApp } from '../test/renderApp';

type Route = (r: RecordedRequest) => Response | Promise<Response>;

function setup(fake: FakeAccounting, extra: Record<string, Route> = {}) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(ME_BODY),
      '/auth/logout/': () => new Response(null, { status: 204 }),
      ...fake.routes(),
      ...extra,
    },
    '/chart-of-accounts',
  );
}

function deferred() {
  let resolve: () => void = () => undefined;
  const promise = new Promise<void>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

/** Deja correr microtareas y temporizadores pendientes (respuestas ya liberadas). */
async function settle(ms = 30) {
  await act(async () => {
    await new Promise((r) => setTimeout(r, ms));
  });
}

const table = () => screen.findByRole('table', { name: 'Cuentas del plan' });

const accountPosts = (requests: RecordedRequest[]) =>
  requests.filter((r) => r.method === 'POST' && r.url === '/api/accounting/accounts/');

afterEach(async () => {
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

// ------------------------------------------------------------------ cierre de sesión

describe('Plan de cuentas: cierre de sesión con peticiones en vuelo', () => {
  it('la lista que llega después del cierre de sesión no se guarda ni se muestra', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    const routes = fake.routes();
    const gate = deferred();
    let calls = 0;
    const { services } = setup(fake, {
      '/accounting/accounts/': async (request) => {
        calls += 1;
        if (calls > 1) await gate.promise; // la segunda carga (Reintentar/refetch) queda en vuelo
        return defined(routes['/accounting/accounts/'])(request);
      },
    });
    const user = userEvent.setup();
    await table();
    // Fuerza una recarga que se queda en vuelo.
    act(() => {
      void services.queryClient.invalidateQueries();
    });
    await waitFor(() => expect(calls).toBe(2));
    await user.click(screen.getByRole('button', { name: 'Cerrar sesión' }));
    await user.click(screen.getByRole('button', { name: 'Sí, cerrar sesión' }));
    await screen.findByRole('heading', { name: 'Acceder' });
    gate.resolve();
    await settle();
    expect(services.queryClient.getQueryCache().getAll()).toHaveLength(0);
    expect(screen.queryByText('Clientes')).not.toBeInTheDocument();
  });

  it('una creación en vuelo al cerrar sesión no deja datos en la caché', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    const routes = fake.routes();
    const gate = deferred();
    const { services } = setup(fake, {
      '/accounting/accounts/': async (request) => {
        if (request.method === 'POST') await gate.promise;
        return defined(routes['/accounting/accounts/'])(request);
      },
    });
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear cuenta' });
    await user.type(within(dialog).getByLabelText('Código'), '4111');
    await user.type(within(dialog).getByLabelText('Nombre'), 'En vuelo');
    await user.click(within(dialog).getByRole('button', { name: 'Crear cuenta' }));
    // Con el diálogo ocupado, el usuario cierra sesión (en jsdom el modal no bloquea).
    await user.click(screen.getByRole('button', { name: 'Cerrar sesión' }));
    await user.click(screen.getByRole('button', { name: 'Sí, cerrar sesión' }));
    await screen.findByRole('heading', { name: 'Acceder' });
    gate.resolve();
    await settle();
    expect(
      services.queryClient
        .getQueryCache()
        .getAll()
        .filter((query) => query.state.data !== undefined),
    ).toHaveLength(0);
  });
});

// ------------------------------------------------------------------ errores HTTP

describe('Plan de cuentas: errores HTTP al cargar', () => {
  it.each([
    [403, 'forbidden'],
    [429, 'rateLimited'],
    [500, 'server'],
    [503, 'serverBusy'],
  ] as const)('%i al cargar: título, mensaje traducido y «Reintentar»', async (status, key) => {
    setup(new FakeAccounting(), {
      '/accounting/accounts/': () => json({ detail: 'x' }, status, { 'Retry-After': '1' }),
    });
    expect(await screen.findByText(i18n.t('chart.loadError'))).toBeInTheDocument();
    expect(screen.getByText(i18n.t(`errors.api.${key}`))).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reintentar' })).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('401 persistente (también tras renovar el token): vuelve al inicio de sesión y vacía la caché', async () => {
    const { services } = setup(new FakeAccounting(), {
      '/accounting/accounts/': () => json({ detail: 'Token inválido' }, 401),
    });
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    expect(services.queryClient.getQueryCache().getAll()).toHaveLength(0);
  });

  it('401 una vez y después 200 (token caducado): renueva y muestra el plan', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    const routes = fake.routes();
    let first = true;
    setup(fake, {
      '/accounting/accounts/': (request) => {
        if (first) {
          first = false;
          return json({ detail: 'Token caducado' }, 401);
        }
        return defined(routes['/accounting/accounts/'])(request);
      },
    });
    expect(await table()).toBeInTheDocument();
  });

  it('respuesta con forma inesperada: error de contrato, no pantalla en blanco', async () => {
    setup(new FakeAccounting(), {
      '/accounting/accounts/': () => json([{ id: 1 }]),
    });
    expect(await screen.findByText(i18n.t('errors.api.contract'))).toBeInTheDocument();
  });
});

describe('Plan de cuentas: errores HTTP al escribir', () => {
  it.each([
    [403, 'forbidden', 'Tu rol no permite esta acción.'],
    [429, 'rateLimited', null],
    [500, 'server', null],
    [409, 'conflict', 'La operación entra en conflicto con un registro existente.'],
  ] as const)(
    '%i al crear cuenta: aviso en el diálogo y se conserva lo escrito',
    async (status, key, detail) => {
      const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
      const routes = fake.routes();
      setup(fake, {
        '/accounting/accounts/': (request) =>
          request.method === 'POST'
            ? json(detail ? { detail } : { detail: 'Error interno del servidor.' }, status)
            : defined(routes['/accounting/accounts/'])(request),
      });
      const user = userEvent.setup();
      await table();
      await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
      const dialog = screen.getByRole('dialog', { name: 'Crear cuenta' });
      await user.type(within(dialog).getByLabelText('Código'), '4111');
      await user.type(within(dialog).getByLabelText('Nombre'), 'Conservar');
      await user.click(within(dialog).getByRole('button', { name: 'Crear cuenta' }));
      const alert = await within(dialog).findByRole('alert');
      expect(alert).toHaveTextContent(i18n.t(`errors.api.${key}`));
      if (detail) expect(alert).toHaveTextContent(detail);
      expect(within(dialog).getByLabelText('Nombre')).toHaveValue('Conservar');
      expect(within(dialog).getByLabelText('Código')).toHaveValue('4111');
    },
  );

  it('403 al desactivar: el motivo se muestra y la fila no cambia', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    setup(fake, {
      '/accounting/accounts/*/*/': () => json({ detail: 'Tu rol no permite esta acción.' }, 403),
    });
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Desactivar la cuenta 411 Clientes' }));
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Desactivar cuenta' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Tu rol no permite esta acción.',
    );
  });

  it('500 al cargar la plantilla: aviso en el diálogo, sin cerrar', async () => {
    setup(new FakeAccounting({ accounts: { '1': [] } }), {
      '/accounting/accounts/load-template/': () => json({ detail: 'x' }, 500),
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Cargar plantilla SYSCOHADA' }));
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Cargar plantilla' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(i18n.t('errors.api.server'));
  });
});

// ------------------------------------------------------------------ contenido hostil

const HOSTILE = '<img src=x onerror="window.__xss=1"><script>window.__xss=2</script>&amp;';

describe('Plan de cuentas: nombres con HTML o script', () => {
  it('se muestran como texto literal en la tabla, en las etiquetas y en los diálogos', async () => {
    const fake = new FakeAccounting({
      accounts: {
        '1': [
          account(1, '4', 'Terceros'),
          account(2, '41', HOSTILE, { parent: 1, allows_posting: true }),
        ],
      },
    });
    const { container } = setup(fake);
    const user = userEvent.setup();
    const list = await table();
    expect(within(list).getByText(HOSTILE)).toBeInTheDocument();
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('script')).toBeNull();
    expect((window as unknown as { __xss?: number }).__xss).toBeUndefined();

    // aria-label del botón con el nombre tal cual.
    const edit = screen.getByRole('button', { name: `Editar la cuenta 41 ${HOSTILE}` });
    await user.click(edit);
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByLabelText('Nombre')).toHaveValue(HOSTILE);
    expect(dialog.querySelector('img')).toBeNull();
    await user.click(within(dialog).getByRole('button', { name: 'Cancelar' }));

    // Pista de cuenta padre en «Crear cuenta».
    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const create = screen.getByRole('dialog', { name: 'Crear cuenta' });
    await user.type(within(create).getByLabelText('Código'), '411');
    expect(within(create).getByText(`Cuenta padre: 41 ${HOSTILE}.`)).toBeInTheDocument();
    expect(document.querySelector('img')).toBeNull();
  });

  it('el motivo del servidor con HTML se muestra como texto', async () => {
    const detail = '<b>negrita</b><img src=x onerror="window.__xss=3">';
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    const routes = fake.routes();
    setup(fake, {
      '/accounting/accounts/': (request) =>
        request.method === 'POST'
          ? json({ detail }, 400)
          : defined(routes['/accounting/accounts/'])(request),
    });
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear cuenta' });
    await user.type(within(dialog).getByLabelText('Código'), '4111');
    await user.type(within(dialog).getByLabelText('Nombre'), 'X');
    await user.click(within(dialog).getByRole('button', { name: 'Crear cuenta' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(detail);
    expect(document.querySelector('b, img')).toBeNull();
  });

  it('nombres con caracteres RTL, emojis y muy largos no rompen la búsqueda', async () => {
    const long = 'Ñ'.repeat(200);
    const fake = new FakeAccounting({
      accounts: {
        '1': [account(1, '4', '‮فاتورة‬'), account(2, '5', 'Caja 💰'), account(3, '6', long)],
      },
    });
    setup(fake);
    const user = userEvent.setup();
    await table();
    const search = screen.getByLabelText('Buscar por código o nombre');
    await user.type(search, '💰');
    expect(screen.getByText('Se muestran 1 de 3 cuentas.')).toBeInTheDocument();
    await user.clear(search);
    await user.type(search, 'n');
    // «Ñ» sin tilde es «n»: la normalización encuentra la cuenta larga.
    expect(screen.getByText('Se muestran 1 de 3 cuentas.')).toBeInTheDocument();
  });
});

// ------------------------------------------------------------------ códigos raros

describe('Plan de cuentas: códigos raros', () => {
  it('ordena por texto y calcula la jerarquía con códigos con ceros y de 20 dígitos', async () => {
    const twenty = '4'.repeat(20);
    const fake = new FakeAccounting({
      accounts: {
        '1': [
          account(1, '0', 'Cero'),
          account(2, '00', 'Doble cero', { parent: 1 }),
          account(3, '4', 'Cuatro'),
          account(4, twenty, 'Veinte dígitos', { parent: 3 }),
          account(5, '10', 'Diez'),
          account(6, '9', 'Nueve'),
        ],
      },
    });
    setup(fake);
    const list = await table();
    const codes = within(list)
      .getAllByRole('row')
      .slice(1)
      .map((row) => within(row).getAllByRole('cell')[0]?.textContent);
    expect(codes).toEqual(['0', '00', '10', '4', twenty, '9']);
  });

  it.each([
    ['４１１', 'dígitos de ancho completo'],
    ['٤١١', 'dígitos árabes'],
    ['41 1', 'espacio interior'],
    ['-411', 'signo'],
    ['4e1', 'exponente'],
    ['1'.repeat(21), '21 dígitos'],
  ])('rechaza «%s» (%s) en el navegador sin enviar nada', async (code) => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    const { requests } = setup(fake);
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear cuenta' });
    await user.type(within(dialog).getByLabelText('Código'), code);
    await user.type(within(dialog).getByLabelText('Nombre'), 'X');
    await user.click(within(dialog).getByRole('button', { name: 'Crear cuenta' }));
    await waitFor(() =>
      expect(within(dialog).getByLabelText('Código')).toHaveAttribute('aria-invalid', 'true'),
    );
    expect(accountPosts(requests)).toHaveLength(0);
  });

  it('un código con espacios alrededor se envía recortado', async () => {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    const { requests } = setup(fake);
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear cuenta' });
    await user.type(within(dialog).getByLabelText('Código'), '  4119  ');
    await user.type(within(dialog).getByLabelText('Nombre'), '  Recortado  ');
    await user.click(within(dialog).getByRole('button', { name: 'Crear cuenta' }));
    await screen.findByText('Cuenta 4119 creada.');
    expect(JSON.parse(accountPosts(requests)[0]?.body ?? '{}')).toEqual({
      code: '4119',
      name: 'Recortado',
    });
  });

  it('buscar caracteres especiales de regex no rompe la pantalla', async () => {
    setup(new FakeAccounting({ accounts: { '1': sampleChart() } }));
    const user = userEvent.setup();
    await table();
    const search = screen.getByLabelText('Buscar por código o nombre');
    for (const text of ['(', '.*', '[', '\\']) {
      await user.clear(search);
      await user.type(search, text.replace(/[[{]/g, '$&$&'));
      expect(screen.getByText(/^Se muestran \d+ de 6 cuentas\.$/)).toBeInTheDocument();
    }
  });
});

// ------------------------------------------------------------------ plan grande

describe('Plan de cuentas: plan con 1200 cuentas', () => {
  function bigChart(): RawAccount[] {
    const list: RawAccount[] = [];
    let id = 1;
    for (let cls = 1; cls <= 9; cls += 1) {
      const classId = id++;
      list.push(account(classId, String(cls), `Clase ${String(cls)}`));
      for (let sub = 0; sub < 133; sub += 1) {
        list.push(
          account(
            id++,
            `${String(cls)}${String(sub).padStart(3, '0')}`,
            `Cuenta ${String(cls)}-${String(sub)}`,
            {
              parent: classId,
              allows_posting: true,
            },
          ),
        );
      }
    }
    return list;
  }

  it('pide las 3 páginas una vez, al host de la empresa y sin X-Company, se abre plegado y busca con rapidez razonable', async () => {
    const chart = bigChart();
    expect(chart.length).toBe(1206);
    const fake = new FakeAccounting({ accounts: { '1': chart } });
    const t0 = performance.now();
    const { requests } = setup(fake);
    const list = await screen.findByRole(
      'table',
      { name: 'Cuentas del plan' },
      { timeout: 20_000 },
    );
    const loadMs = performance.now() - t0;
    // Plegado: las 9 clases abiertas; aquí todas sus hijas son de segundo nivel.
    expect(within(list).getAllByRole('row')).toHaveLength(1207);
    const first = screen.getByRole('button', { name: 'Subcuentas de 1 Clase 1' });
    fireEvent.click(first);
    expect(within(list).getAllByRole('row')).toHaveLength(1207 - 133);
    fireEvent.click(first);
    const pages = requests.filter((r) => r.url.startsWith('/api/accounting/accounts/?'));
    expect(pages).toHaveLength(3);
    expect(new Set(pages.map((r) => r.url)).size).toBe(3);
    expect(
      pages.every((r) => r.host === 'alfa.localhost:5173' && !('x-company' in r.headers)),
    ).toBe(true);

    const search = screen.getByLabelText('Buscar por código o nombre');
    const t1 = performance.now();
    fireEvent.change(search, { target: { value: '9132' } });
    expect(screen.getByText('Se muestran 1 de 1206 cuentas.')).toBeInTheDocument();
    const searchMs = performance.now() - t1;
    const t2 = performance.now();
    fireEvent.change(search, { target: { value: '' } });
    expect(screen.getByText('Se muestran 1206 de 1206 cuentas.')).toBeInTheDocument();
    const clearMs = performance.now() - t2;

    // Una búsqueda con muchas coincidencias se pinta por tandas de 100.
    fireEvent.change(search, { target: { value: 'cuenta' } });
    expect(screen.getByText('Se muestran 100 de 1206 cuentas.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Ver más (quedan 1097)' }));
    expect(screen.getByText('Se muestran 200 de 1206 cuentas.')).toBeInTheDocument();
    fireEvent.change(search, { target: { value: 'cuenta 1' } });
    expect(screen.getByText('Se muestran 100 de 1206 cuentas.')).toBeInTheDocument();
    console.info(
      `[rendimiento] carga ${loadMs.toFixed(0)} ms, búsqueda ${searchMs.toFixed(0)} ms, ` +
        `vaciar búsqueda ${clearMs.toFixed(0)} ms (jsdom)`,
    );
    // Umbrales generosos (jsdom es mucho más lento que un navegador).
    expect(searchMs).toBeLessThan(2_000);
    expect(clearMs).toBeLessThan(10_000);
  }, 60_000);

  it('más de 200 páginas: error claro y sin bucle infinito', async () => {
    const fake = new FakeAccounting({
      accounts: {
        '1': Array.from({ length: 201 }, (_, i) => account(i + 1, `1${String(i)}`, 'x')),
      },
    });
    fake.maxPageSize = 1;
    const { requests } = setup(fake);
    expect(
      await screen.findByText(i18n.t('errors.api.contract'), undefined, { timeout: 10_000 }),
    ).toBeInTheDocument();
    expect(requests.filter((r) => r.url.startsWith('/api/accounting/accounts/?'))).toHaveLength(
      200,
    );
  }, 30_000);
});

// ------------------------------------------------------------------ doble envío

describe('Plan de cuentas: doble clic en «Crear cuenta»', () => {
  async function openFilled() {
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    const routes = fake.routes();
    const gate = deferred();
    const view = setup(fake, {
      '/accounting/accounts/': async (request) => {
        if (request.method === 'POST') await gate.promise;
        return defined(routes['/accounting/accounts/'])(request);
      },
    });
    const user = userEvent.setup();
    await table();
    await user.click(screen.getByRole('button', { name: 'Crear cuenta' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear cuenta' });
    await user.type(within(dialog).getByLabelText('Código'), '4111');
    await user.type(within(dialog).getByLabelText('Nombre'), 'Doble');
    return { ...view, user, dialog, gate };
  }

  it('doble clic del usuario: una sola petición', async () => {
    const { user, dialog, gate, requests } = await openFilled();
    await user.dblClick(within(dialog).getByRole('button', { name: 'Crear cuenta' }));
    gate.resolve();
    await screen.findByText('Cuenta 4111 creada.');
    expect(accountPosts(requests)).toHaveLength(1);
  });

  it('Intro pulsado dos veces seguidas: una sola petición', async () => {
    const { user, dialog, gate, requests } = await openFilled();
    within(dialog).getByLabelText('Nombre').focus();
    await user.keyboard('{Enter}{Enter}');
    gate.resolve();
    await screen.findByText('Cuenta 4111 creada.');
    expect(accountPosts(requests)).toHaveLength(1);
  });

  // FALLO (BAJA): la guarda `if (mutation.isPending) return` lee el estado del último
  // render; dos envíos procesados antes de repintar mandan dos POST. El segundo recibe
  // «Ya existe la cuenta…» y, como TanStack solo llama a los callbacks del último
  // `mutate`, el diálogo muestra un error aunque la cuenta se haya creado.
  it('dos envíos en el mismo instante (sin repintar entre ellos): una sola petición', async () => {
    const { dialog, gate, requests } = await openFilled();
    const form = defined(dialog.querySelector('form'));
    act(() => {
      fireEvent.submit(form);
      fireEvent.submit(form);
    });
    await settle(50);
    expect(accountPosts(requests)).toHaveLength(1);
    gate.resolve();
    await screen.findByText('Cuenta 4111 creada.');
  });

  it('dos eventos de envío seguidos, cada uno en su propia tarea de React: una sola petición', async () => {
    const { dialog, gate, requests } = await openFilled();
    const form = defined(dialog.querySelector('form'));
    fireEvent.submit(form);
    fireEvent.submit(form);
    await settle(50);
    expect(accountPosts(requests)).toHaveLength(1);
    gate.resolve();
    await screen.findByText('Cuenta 4111 creada.');
  });
});

// ------------------------------------------------------------------ francés

describe('Plan de cuentas en francés', () => {
  it('ninguna clave sin traducir ni texto en español en el listado y los diálogos', async () => {
    await i18n.changeLanguage('fr');
    const fake = new FakeAccounting({ accounts: { '1': sampleChart() } });
    setup(fake);
    const user = userEvent.setup();
    await screen.findByRole('table');
    assertFrench('listado');
    await user.click(screen.getByRole('button', { name: /Créer un compte/i }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: /Créer/i }));
    assertFrench('crear (con errores)');
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Annuler' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await user.click(screen.getAllByRole('button', { name: /Modifier/i })[0] as HTMLElement);
    assertFrench('editar');
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Annuler' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await user.click(screen.getAllByRole('button', { name: /Désactiver/i })[0] as HTMLElement);
    assertFrench('desactivar');
  });

  it('plan vacío y diálogo de plantilla en francés', async () => {
    await i18n.changeLanguage('fr');
    setup(new FakeAccounting({ accounts: { '1': [] } }));
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Charger le modèle SYSCOHADA' }));
    assertFrench('plantilla');
  });
});
