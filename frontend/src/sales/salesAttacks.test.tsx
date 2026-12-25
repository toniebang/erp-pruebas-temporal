/**
 * Pruebas de ataque de la F6 (facturas de venta) sobre la aplicación montada: emisión
 * (clics repetidos, reintentos tras 503 y error de red con la misma clave, 403, factura
 * emitida por otro usuario, cerrar el diálogo a mitad, cerrar sesión o cambiar de usuario
 * con la emisión en curso, respuestas malformadas), formulario (403 sin perder lo
 * escrito, reintentos, fechas mal escritas al editar, textos con HTML o invisibles,
 * importes en francés, 200 líneas), borrador de sesión que no pasa de una empresa o de un
 * usuario a otro, permisos del rol consulta y peticiones siempre al subdominio.
 *
 * Complementa SalesIssue.test.tsx y SalesInvoiceForm.test.tsx (no repite sus casos).
 */
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { queryKeys } from '../data/queryKeys';
import i18n from '../i18n';
import { defined, json, meBody, type RecordedRequest } from '../test/fakeApi';
import { alreadyIssuedError } from '../test/fakeSales';
import { draftSale, issuedSale, line, renderSales, salesWorld } from '../test/salesFixtures';
import { emptySalesForm } from './salesForm';

type User = ReturnType<typeof userEvent.setup>;
type Extra = Parameters<typeof renderSales>[3];

const BASE = '/api/invoicing/invoices/';
const ISSUE = `${BASE}501/issue/`;
const ISSUE_ROUTE = '/invoicing/invoices/*/issue/';
const DRAFT = 'Borrador de factura de venta';
const DIALOG = 'Emitir la factura de venta';
const NEW = 'Nueva factura de venta';
const EDIT = 'Editar borrador de factura de venta';

const calls = (requests: RecordedRequest[], method: string, path: string) =>
  requests.filter((r) => r.method === method && r.url.split('?')[0] === path);
const keyOf = (request: RecordedRequest | undefined) => defined(request).headers['idempotency-key'];

function deferred() {
  let resolve: (response: Response) => void = () => undefined;
  let reject: (error: unknown) => void = () => undefined;
  const promise = new Promise<Response>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function openIssueDialog(world = salesWorld(), extra: Extra = {}, company: '1' | '3' = '1') {
  const user = userEvent.setup();
  const view = renderSales(world, '/sales-invoices?invoice=501', company, extra);
  const panel = await screen.findByRole('dialog', { name: DRAFT });
  await user.click(await within(panel).findByRole('button', { name: 'Emitir factura' }));
  const dialog = await screen.findByRole('dialog', { name: DIALOG });
  await within(dialog).findByRole('table');
  return { user, view, panel, dialog, world };
}

const issueButton = (dialog: HTMLElement) =>
  within(dialog).getByRole('button', { name: /^Emitir factura$|^Emitiendo…$/ });

/** Rutas de sesión con cambio de usuario: `who` decide quién es /me/. */
function sessionRoutes(company: '1' | '3', who: { current: 'ana' | 'bea' }): Extra {
  return {
    '/auth/logout/': () => new Response(null, { status: 204 }),
    '/auth/login/': () => json({ access: 'B1' }),
    '/me/': () =>
      json(
        who.current === 'ana'
          ? meBody(company)
          : meBody(company, 'admin', { id: 8, email: 'bea@example.com', full_name: 'Bea Obiang' }),
      ),
  };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-17T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

// ------------------------------------------------------------------------- emisión

describe('Emisión: regresión del número en el panel', () => {
  it.each([
    ['administrador', '1'],
    ['contador', '3'],
  ] as const)(
    'el %s ve «Factura emitida con el número …» aunque la caché pase a «emitida» antes del onSuccess del diálogo',
    async (_role, company) => {
      // Como en un navegador real: tras emitir, las relecturas (invalidate, que TanStack
      // espera antes de llamar al onSuccess de `mutate`) tardan; mientras, la caché ya
      // dice «emitida» y React vuelve a pintar el panel. Si el diálogo dependiera de
      // `isDraft`, se desmontaría y el aviso del número no llegaría nunca.
      const world = salesWorld();
      const routes = world.sales.routes();
      let issued = false;
      const slow = async (r: RecordedRequest, route: string) => {
        if (issued) await new Promise((resolve) => setTimeout(resolve, 60));
        return defined(routes[route])(r);
      };
      const { user, dialog, view } = await openIssueDialog(
        world,
        {
          '/invoicing/invoices/501/': (r: RecordedRequest) => slow(r, '/invoicing/invoices/*/'),
          '/invoicing/invoices/': (r: RecordedRequest) => slow(r, '/invoicing/invoices/'),
          '/invoicing/invoices/501/issue/': (r: RecordedRequest) => {
            issued = true;
            return defined(routes[ISSUE_ROUTE])(r);
          },
        },
        company,
      );
      await user.click(issueButton(dialog));
      const panel = await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
      expect(
        await within(panel).findByText('Factura emitida con el número FV-2026-000003.'),
      ).toBeInTheDocument();
      // El diálogo de confirmación se ha cerrado y la caché del detalle ya es la emitida.
      expect(screen.queryByRole('dialog', { name: DIALOG })).toBeNull();
      const cached = view.services.queryClient.getQueryData<{ status: string }>(
        queryKeys.salesInvoice(company, '501'),
      );
      expect(cached?.status).toBe('issued');
    },
  );
});

describe('Emisión: clics y reintentos', () => {
  it('triple clic y Enter repetido: una sola emisión', async () => {
    const gate = deferred();
    const world = salesWorld();
    const routes = world.sales.routes();
    const { user, dialog, view } = await openIssueDialog(world, {
      '/invoicing/invoices/501/issue/': () => gate.promise,
    });
    await user.tripleClick(issueButton(dialog));
    fireEvent.keyDown(issueButton(dialog), { key: 'Enter' });
    fireEvent.click(issueButton(dialog));
    expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(1);
    await act(async () => {
      gate.resolve(defined(routes[ISSUE_ROUTE])(defined(calls(view.requests, 'POST', ISSUE)[0])));
      await gate.promise;
    });
    await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
    expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(1);
    expect(world.sales.invoices.get('1')?.filter((i) => i.status === 'issued')).toHaveLength(3);
  });

  it.each([
    ['503', () => json({ detail: 'Servicio no disponible.' }, 503)],
    ['500', () => json({ detail: 'Error interno.' }, 500)],
    [
      'error de red',
      () => {
        throw new TypeError('Failed to fetch');
      },
    ],
  ])('tras un %s el reintento lleva la misma clave y no numera dos veces', async (_name, fail) => {
    const world = salesWorld();
    const routes = world.sales.routes();
    let failing = true;
    const { user, dialog, view } = await openIssueDialog(world, {
      '/invoicing/invoices/501/issue/': (r: RecordedRequest) => {
        if (failing) {
          failing = false;
          return fail();
        }
        return defined(routes[ISSUE_ROUTE])(r);
      },
    });
    await user.click(issueButton(dialog));
    expect(
      await within(dialog).findByText(/No ha llegado una respuesta clara del servidor/),
    ).toBeInTheDocument();
    await user.click(issueButton(dialog));
    await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
    const posts = calls(view.requests, 'POST', ISSUE);
    expect(posts).toHaveLength(2);
    expect(keyOf(posts[1])).toBe(keyOf(posts[0]));
  });

  it('el servidor emitió pero la respuesta se perdió (503): la relectura lo descubre y no deja emitir otra vez', async () => {
    const world = salesWorld();
    const routes = world.sales.routes();
    let lose = true;
    const { user, dialog, view } = await openIssueDialog(world, {
      '/invoicing/invoices/501/issue/': (r: RecordedRequest) => {
        const response = defined(routes[ISSUE_ROUTE])(r);
        if (lose) {
          lose = false;
          return json({ detail: 'Pasarela caída.' }, 503);
        }
        return response;
      },
    });
    await user.click(issueButton(dialog));
    await within(dialog).findByText(/No ha llegado una respuesta clara del servidor/);
    // Tras la respuesta dudosa se relee: ya está emitida, el diálogo lo dice y bloquea.
    expect(
      await within(dialog).findByText(/Esta factura ya está emitida con el número FV-2026-000003/),
    ).toBeInTheDocument();
    expect(issueButton(dialog)).toBeDisabled();
    await user.click(issueButton(dialog));
    expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(1);
    // Una sola factura numerada: sin hueco ni duplicado.
    const issued = (world.sales.invoices.get('1') ?? []).filter((i) => i.status === 'issued');
    expect(issued.map((i) => i.number).sort()).toEqual([
      'FV-2026-000001',
      'FV-2026-000002',
      'FV-2026-000003',
    ]);
  });

  it('un 403 (rol cambiado en el servidor): se muestra, la clave se renueva y el panel sigue', async () => {
    const world = salesWorld();
    const routes = world.sales.routes();
    let forbid = true;
    const { user, dialog, view, panel } = await openIssueDialog(world, {
      '/invoicing/invoices/501/issue/': (r: RecordedRequest) => {
        if (forbid) {
          forbid = false;
          return json({ detail: 'Tu rol no permite esta acción.' }, 403);
        }
        return defined(routes[ISSUE_ROUTE])(r);
      },
    });
    await user.click(issueButton(dialog));
    expect(await within(dialog).findByRole('alert')).toBeInTheDocument();
    expect(within(dialog).queryByText(/No ha llegado una respuesta clara/)).toBeNull();
    expect(panel).toBeInTheDocument();
    await user.click(issueButton(dialog));
    await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
    const posts = calls(view.requests, 'POST', ISSUE);
    expect(keyOf(posts[1])).not.toBe(keyOf(posts[0]));
  });
});

describe('Emisión: concurrencia con otro usuario', () => {
  it('otro usuario la emite después de abrir el diálogo: el 400 se muestra y luego el diálogo ya no deja emitir', async () => {
    const world = salesWorld();
    const { user, dialog, view } = await openIssueDialog(world);
    // Otro usuario la emite ahora, con el diálogo ya abierto (la relectura vio un borrador).
    const invoice = defined(world.sales.invoices.get('1')?.find((i) => i.id === 501));
    Object.assign(invoice, issuedSale({ id: 501, number: 'FV-2026-000009' }));
    await user.click(issueButton(dialog));
    expect(
      await within(dialog).findByText(alreadyIssuedError('FV-2026-000009', 'volver a emitir'), {
        exact: false,
      }),
    ).toBeInTheDocument();
    // Tras la respuesta se relee: el diálogo lo dice y el botón queda bloqueado.
    expect(
      await within(dialog).findByText(/Esta factura ya está emitida con el número FV-2026-000009/),
    ).toBeInTheDocument();
    expect(issueButton(dialog)).toBeDisabled();
    expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(1);
    // Nunca se dice que la emitió este usuario.
    expect(screen.queryByText(/Factura emitida con el número/)).toBeNull();
  });
});

describe('Emisión: cerrar a mitad y fin de sesión', () => {
  it('con la emisión en curso, Esc y «Volver sin emitir» no cierran; al responder se ve el número', async () => {
    const gate = deferred();
    const world = salesWorld();
    const routes = world.sales.routes();
    const { user, dialog, view } = await openIssueDialog(world, {
      '/invoicing/invoices/501/issue/': () => gate.promise,
    });
    await user.click(issueButton(dialog));
    expect(within(dialog).getByRole('button', { name: 'Volver sin emitir' })).toBeDisabled();
    await user.keyboard('{Escape}');
    expect(screen.getByRole('dialog', { name: DIALOG })).toBeInTheDocument();
    await act(async () => {
      gate.resolve(defined(routes[ISSUE_ROUTE])(defined(calls(view.requests, 'POST', ISSUE)[0])));
      await gate.promise;
    });
    const panel = await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
    expect(
      within(panel).getByText('Factura emitida con el número FV-2026-000003.'),
    ).toBeInTheDocument();
  });

  it('cerrar sesión con la emisión en curso: la respuesta tardía no escribe en la caché ni muestra nada', async () => {
    const gate = deferred();
    const world = salesWorld();
    const routes = world.sales.routes();
    const who = { current: 'ana' as 'ana' | 'bea' };
    const { dialog, view } = await openIssueDialog(world, {
      ...sessionRoutes('1', who),
      '/invoicing/invoices/501/issue/': () => gate.promise,
    });
    fireEvent.click(issueButton(dialog));
    await waitFor(() => expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(1));
    await act(async () => {
      await view.services.client.logout();
    });
    await screen.findByRole('heading', { name: 'Acceder' });
    await act(async () => {
      gate.resolve(defined(routes[ISSUE_ROUTE])(defined(calls(view.requests, 'POST', ISSUE)[0])));
      await gate.promise;
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(screen.queryByText(/Factura emitida con el número/)).toBeNull();
    expect(
      view.services.queryClient.getQueryData(queryKeys.salesInvoice('1', '501')),
    ).toBeUndefined();
  });

  it('otro usuario entra en la pestaña con la emisión de Ana en curso: no ve su resultado', async () => {
    const gate = deferred();
    const world = salesWorld();
    const routes = world.sales.routes();
    const who = { current: 'ana' as 'ana' | 'bea' };
    const { user, dialog, view } = await openIssueDialog(world, {
      ...sessionRoutes('1', who),
      '/invoicing/invoices/501/issue/': () => gate.promise,
    });
    fireEvent.click(issueButton(dialog));
    await waitFor(() => expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(1));
    await act(async () => {
      await view.services.client.logout();
    });
    who.current = 'bea';
    await user.type(await screen.findByLabelText('Correo electrónico'), 'bea@example.com');
    await user.type(screen.getByLabelText('Contraseña'), 'buena');
    await user.click(screen.getByRole('button', { name: 'Acceder' }));
    await screen.findByRole('navigation', { name: 'Menú principal' });
    await act(async () => {
      gate.resolve(defined(routes[ISSUE_ROUTE])(defined(calls(view.requests, 'POST', ISSUE)[0])));
      await gate.promise;
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(screen.queryByText(/Factura emitida con el número/)).toBeNull();
    expect(screen.queryByRole('dialog', { name: DIALOG })).toBeNull();
  });
});

describe('Emisión: respuestas malformadas', () => {
  it.each([
    ['sigue en borrador', () => json({ ...draftSale(), warnings: [] })],
    ['es otra factura', () => json({ ...issuedSale({ id: 777 }), warnings: [] })],
    ['total distinto de las líneas', () => json({ ...issuedSale({ id: 501, total: '1' }) })],
    ['no es JSON', () => new Response('<html>proxy</html>', { status: 200 })],
    ['es una lista', () => json([])],
  ])(
    'respuesta 200 que %s: error, no se da por emitida y el reintento usa la misma clave',
    async (_name, bad) => {
      const world = salesWorld();
      const { user, dialog, view } = await openIssueDialog(world, {
        '/invoicing/invoices/501/issue/': () => bad(),
      });
      await user.click(issueButton(dialog));
      expect(await within(dialog).findByRole('alert')).toBeInTheDocument();
      expect(screen.queryByText(/Factura emitida con el número/)).toBeNull();
      await user.click(issueButton(dialog));
      await waitFor(() => expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(2));
      const posts = calls(view.requests, 'POST', ISSUE);
      // Puede que el servidor sí la emitiera: no se arriesga una segunda numeración.
      expect(keyOf(posts[1])).toBe(keyOf(posts[0]));
    },
  );

  it('avisos con códigos desconocidos, sin códigos o con texto HTML: se muestran como texto', async () => {
    const world = salesWorld();
    const routes = world.sales.routes();
    const { user, dialog } = await openIssueDialog(world, {
      '/invoicing/invoices/501/issue/': async (r: RecordedRequest) => {
        const body = (await defined(routes[ISSUE_ROUTE])(r).json()) as Record<string, unknown>;
        return json({
          ...body,
          warnings: ['Aviso futuro.', '<img src=x onerror="alert(1)">', 'Otro'],
          warning_codes: ['codigo_futuro', 42],
        });
      },
    });
    await user.click(issueButton(dialog));
    const panel = await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
    expect(within(panel).getByText('Aviso futuro.')).toBeInTheDocument();
    expect(within(panel).getByText('<img src=x onerror="alert(1)">')).toBeInTheDocument();
    expect(panel.querySelector('img')).toBeNull();
  });

  it('la relectura del diálogo falla: no deja emitir sin datos frescos', async () => {
    const user = userEvent.setup();
    let reads = 0;
    const world = salesWorld();
    const routes = world.sales.routes();
    const view = renderSales(world, '/sales-invoices?invoice=501', '1', {
      '/invoicing/invoices/501/': (r: RecordedRequest) => {
        reads += 1;
        return reads === 1
          ? defined(routes['/invoicing/invoices/*/'])(r)
          : json({ detail: 'Error.' }, 500);
      },
    });
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    await user.click(await within(panel).findByRole('button', { name: 'Emitir factura' }));
    const dialog = await screen.findByRole('dialog', { name: DIALOG });
    expect(await within(dialog).findByRole('button', { name: 'Reintentar' })).toBeInTheDocument();
    expect(issueButton(dialog)).toBeDisabled();
    expect(within(dialog).queryByRole('table')).toBeNull();
    expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(0);
  });

  it('borrador con total cero: el diálogo no deja emitir', async () => {
    const world = salesWorld({
      invoices: [draftSale({ total: '0', lines: [line(1, '0', { unit_price: '0' })] })],
    });
    const { dialog, view } = await openIssueDialog(world);
    expect(await within(dialog).findByText(/No se puede emitir/)).toBeInTheDocument();
    expect(issueButton(dialog)).toBeDisabled();
    expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(0);
  });

  it('configuración malformada: se trata como ausente y no deja emitir', async () => {
    const world = salesWorld();
    const { dialog, view } = await openIssueDialog(world, {
      '/invoicing/settings/': () => json({ sales_journal: 'VE', receivable_account_code: '4x1' }),
    });
    expect(issueButton(dialog)).toBeDisabled();
    expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(0);
  });

  it('toda la emisión va al /api relativo del subdominio, sin X-Company ni otro host', async () => {
    const { user, dialog, view } = await openIssueDialog();
    await user.click(issueButton(dialog));
    await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
    for (const request of view.requests) {
      expect(request.url.startsWith('/api/')).toBe(true);
      expect(request.url).not.toMatch(/^\/\/|^https?:/);
      expect(request.headers).not.toHaveProperty('x-company');
    }
  });
});

// ---------------------------------------------------------------------- formulario

async function pickCustomer(user: User) {
  const input = screen.getByRole('combobox', { name: 'Cliente' });
  await user.click(input);
  await user.type(input, 'Constru');
  const list = defined(document.getElementById(defined(input.getAttribute('aria-controls'))));
  await user.click(await within(list).findByRole('option', { name: /Construcciones Malabo SA/ }));
}

async function fillMinimal(user: User, description = 'Consultoría') {
  await screen.findByRole('heading', { level: 1 });
  await pickCustomer(user);
  await user.type(
    screen.getByLabelText(/^(Descripción de la línea 1|Description de la ligne 1)$/),
    description,
  );
  await user.type(
    screen.getByLabelText(/^(Precio unitario de la línea 1|Prix unitaire de la ligne 1)$/),
    '50000',
  );
}

describe('Formulario: errores del servidor sin perder lo escrito', () => {
  it('un 403 al crear se muestra, conserva lo escrito y el siguiente intento lleva otra clave', async () => {
    const user = userEvent.setup();
    const world = salesWorld({ invoices: [] });
    const routes = world.sales.routes();
    let forbid = true;
    const view = renderSales(world, '/sales-invoices/new', '1', {
      '/invoicing/invoices/': (r: RecordedRequest) => {
        if (r.method === 'POST' && forbid) {
          forbid = false;
          return json({ detail: 'Tu rol no permite esta acción.' }, 403);
        }
        return defined(routes['/invoicing/invoices/'])(r);
      },
    });
    await fillMinimal(user);
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    expect(await screen.findByText('No se ha podido guardar el borrador.')).toBeInTheDocument();
    expect(screen.getByLabelText('Descripción de la línea 1')).toHaveValue('Consultoría');
    expect(screen.getByRole('combobox', { name: 'Cliente' })).toHaveValue(
      'Construcciones Malabo SA',
    );
    expect(screen.queryByText(/No ha llegado una respuesta clara/)).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await screen.findByRole('dialog', { name: DRAFT });
    const posts = calls(view.requests, 'POST', BASE);
    expect(keyOf(posts[1])).not.toBe(keyOf(posts[0]));
  });

  it('un 403 al editar se muestra y conserva lo escrito', async () => {
    const user = userEvent.setup();
    renderSales(salesWorld(), '/sales-invoices/501/edit', '1', {
      '/invoicing/invoices/501/edit/': () =>
        json({ detail: 'Tu rol no permite esta acción.' }, 403),
    });
    await screen.findByRole('heading', { level: 1, name: EDIT });
    const description = screen.getByLabelText('Descripción de la línea 1');
    await user.clear(description);
    await user.type(description, 'Texto nuevo que no debe perderse');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    expect(await screen.findByText('No se ha podido guardar el borrador.')).toBeInTheDocument();
    expect(screen.getByLabelText('Descripción de la línea 1')).toHaveValue(
      'Texto nuevo que no debe perderse',
    );
    expect(screen.getByRole('heading', { level: 1, name: EDIT })).toBeInTheDocument();
  });

  it('error de red al crear: misma clave al reintentar; si cambia el contenido, otra', async () => {
    const user = userEvent.setup();
    const world = salesWorld({ invoices: [] });
    const routes = world.sales.routes();
    let failures = 2;
    const view = renderSales(world, '/sales-invoices/new', '1', {
      '/invoicing/invoices/': (r: RecordedRequest) => {
        if (r.method === 'POST' && failures > 0) {
          failures -= 1;
          throw new TypeError('Failed to fetch');
        }
        return defined(routes['/invoicing/invoices/'])(r);
      },
    });
    await fillMinimal(user);
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await screen.findByText(/No ha llegado una respuesta clara del servidor/);
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await waitFor(() => expect(calls(view.requests, 'POST', BASE)).toHaveLength(2));
    await screen.findByText(/No ha llegado una respuesta clara del servidor/);
    await user.type(screen.getByLabelText('Descripción de la línea 1'), ' bis');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await screen.findByRole('dialog', { name: DRAFT });
    const posts = calls(view.requests, 'POST', BASE);
    expect(posts).toHaveLength(3);
    expect(keyOf(posts[1])).toBe(keyOf(posts[0]));
    expect(keyOf(posts[2])).not.toBe(keyOf(posts[0]));
  });
});

describe('Formulario: entradas hostiles', () => {
  it.each(['Fecha de emisión', 'Vencimiento'])(
    'al editar, «%s» mal escrita no se envía como vacía (no hay POST)',
    async (label) => {
      const user = userEvent.setup();
      const view = renderSales(
        salesWorld({ invoices: [draftSale({ issue_date: '2026-12-10', due_date: '2026-12-31' })] }),
        '/sales-invoices/501/edit',
      );
      await screen.findByRole('heading', { level: 1, name: EDIT });
      const field = screen.getByLabelText(label);
      await user.clear(field);
      await user.type(field, '31/02/2026');
      await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
      await waitFor(() => expect(field).toHaveAttribute('aria-invalid', 'true'));
      expect(calls(view.requests, 'POST', `${BASE}501/edit/`)).toHaveLength(0);
    },
  );

  it('descripción con un espacio de anchura cero pegado: error y no se envía', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld({ invoices: [] }), '/sales-invoices/new');
    await fillMinimal(user, 'Obra');
    const description = screen.getByLabelText('Descripción de la línea 1');
    await user.click(description);
    await user.paste('​falsa');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    expect(await screen.findByText('Quita los caracteres invisibles o de control.')).toBeVisible();
    expect(calls(view.requests, 'POST', BASE)).toHaveLength(0);
  });

  it('HTML en la descripción: se guarda como texto y el panel no crea elementos', async () => {
    const user = userEvent.setup();
    const html = '<img src=x onerror=alert(1)><script>x</script>';
    const view = renderSales(salesWorld({ invoices: [] }), '/sales-invoices/new');
    await fillMinimal(user, 'x');
    const description = screen.getByLabelText('Descripción de la línea 1');
    await user.clear(description);
    await user.click(description);
    await user.paste(html);
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    expect(within(panel).getByText(html)).toBeInTheDocument();
    expect(panel.querySelector('img, script')).toBeNull();
    const body = JSON.parse(defined(calls(view.requests, 'POST', BASE)[0]?.body)) as {
      lines: { description: string }[];
    };
    expect(body.lines[0]?.description).toBe(html);
  });

  it('en francés, «1 500 000,5» de precio se envía como «1500000.5» (sin perder ni redondear)', async () => {
    await i18n.changeLanguage('fr');
    const user = userEvent.setup();
    const view = renderSales(salesWorld({ invoices: [] }), '/sales-invoices/new');
    await screen.findByRole('heading', { level: 1, name: 'Nouvelle facture de vente' });
    const input = screen.getByRole('combobox', { name: 'Client' });
    await user.click(input);
    await user.type(input, 'Constru');
    const list = defined(document.getElementById(defined(input.getAttribute('aria-controls'))));
    await user.click(await within(list).findByRole('option', { name: /Construcciones Malabo SA/ }));
    await user.type(screen.getByLabelText('Description de la ligne 1'), 'Travaux');
    await user.type(screen.getByLabelText('Prix unitaire de la ligne 1'), '1 500 000,5');
    await user.click(screen.getByRole('button', { name: 'Enregistrer le brouillon' }));
    await waitFor(() => expect(calls(view.requests, 'POST', BASE)).toHaveLength(1));
    const body = JSON.parse(defined(calls(view.requests, 'POST', BASE)[0]?.body)) as {
      lines: { unit_price: string }[];
    };
    expect(body.lines[0]?.unit_price).toBe('1500000.5');
  });

  it('un borrador con 200 líneas no deja añadir la 201 (ni con el botón ni con Ctrl+Enter)', async () => {
    const lines = Array.from({ length: 200 }, (_, i) => line(i + 1, '1'));
    const user = userEvent.setup();
    renderSales(
      salesWorld({ invoices: [draftSale({ lines, total: '200' })] }),
      '/sales-invoices/501/edit',
    );
    await screen.findByRole('heading', { level: 1, name: EDIT });
    expect(screen.getByLabelText('Descripción de la línea 200')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Añadir línea' })).toBeDisabled();
    const last = screen.getByLabelText('Descripción de la línea 200');
    await user.click(last);
    await user.keyboard('{Control>}{Enter}{/Control}');
    expect(screen.queryByLabelText('Descripción de la línea 201')).toBeNull();
  }, 30000);
});

// ------------------------------------------------------------ borrador de sesión

describe('Borrador de sesión: aislamiento', () => {
  it('lo escrito en otra empresa no aparece en el alta de esta', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices', '3');
    await screen.findByRole('heading', { level: 1, name: 'Facturas de venta' });
    const foreign = { ...emptySalesForm(), customerText: 'De Alfa', notes: 'secreto de Alfa' };
    view.services.queryClient.setQueryData(queryKeys.salesNewDraft('1'), {
      values: foreign,
      touched: true,
      idempotencyKeys: new Map(),
    });
    await user.click(screen.getByRole('button', { name: NEW }));
    await screen.findByRole('heading', { level: 1, name: NEW });
    expect(screen.getByRole('combobox', { name: 'Cliente' })).toHaveValue('');
    expect(screen.queryByDisplayValue('secreto de Alfa')).toBeNull();
    expect(screen.queryByText(/Se ha recuperado lo que escribiste/)).toBeNull();
  });

  it('al cerrar sesión se borra; el siguiente usuario empieza vacío y con claves nuevas', async () => {
    const user = userEvent.setup();
    const who = { current: 'ana' as 'ana' | 'bea' };
    const view = renderSales(salesWorld({ invoices: [] }), '/sales-invoices/new', '1', {
      ...sessionRoutes('1', who),
    });
    await fillMinimal(user, 'Borrador de Ana');
    expect(view.services.queryClient.getQueryData(queryKeys.salesNewDraft('1'))).toBeDefined();
    await act(async () => {
      await view.services.client.logout();
    });
    await screen.findByRole('heading', { name: 'Acceder' });
    expect(view.services.queryClient.getQueryData(queryKeys.salesNewDraft('1'))).toBeUndefined();
    who.current = 'bea';
    await user.type(screen.getByLabelText('Correo electrónico'), 'bea@example.com');
    await user.type(screen.getByLabelText('Contraseña'), 'buena');
    await user.click(screen.getByRole('button', { name: 'Acceder' }));
    await screen.findByRole('navigation', { name: 'Menú principal' });
    await act(async () => {
      await view.services.client.logout();
    });
    // Alta directa tras volver a entrar como Bea.
    await user.type(await screen.findByLabelText('Correo electrónico'), 'bea@example.com');
    await user.type(screen.getByLabelText('Contraseña'), 'buena');
    await user.click(screen.getByRole('button', { name: 'Acceder' }));
    await screen.findByRole('navigation', { name: 'Menú principal' });
    expect(screen.queryByDisplayValue('Borrador de Ana')).toBeNull();
  });
});

// ------------------------------------------------------------------------ permisos

describe('Permisos: rol consulta', () => {
  it('Ctrl+S en el alta no envía nada y no hay campos que rellenar', async () => {
    const view = renderSales(salesWorld(), '/sales-invoices/new', '2');
    await screen.findByText('Tu rol solo permite consultar las facturas de venta.');
    fireEvent.keyDown(window, { key: 's', ctrlKey: true });
    expect(screen.queryByRole('combobox', { name: 'Cliente' })).toBeNull();
    expect(view.requests.some((r) => r.method === 'POST' && !r.url.startsWith('/api/auth/'))).toBe(
      false,
    );
  });

  it('no pide la configuración de emisión ni muestra acciones en un borrador', async () => {
    const view = renderSales(salesWorld(), '/sales-invoices?invoice=501', '2');
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    await within(panel).findByRole('button', { name: 'Descargar PDF' });
    expect(within(panel).queryByRole('button', { name: /Editar|Emitir|Borrar/ })).toBeNull();
    expect(calls(view.requests, 'GET', '/api/invoicing/settings/')).toHaveLength(0);
  });

  it('en la barra superior no hay menú de alta de facturas', async () => {
    renderSales(salesWorld(), '/sales-invoices', '2');
    await screen.findByRole('heading', { level: 1, name: 'Facturas de venta' });
    expect(screen.queryByRole('menuitem', { name: /Factura de venta/ })).toBeNull();
    expect(document.querySelector('[aria-haspopup="menu"][aria-controls*="menu"]')).toBeNull();
  });
});
