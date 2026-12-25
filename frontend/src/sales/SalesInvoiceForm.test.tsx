/**
 * Alta y edición del borrador de factura de venta (`/sales-invoices/new` y
 * `/sales-invoices/:id/edit`): validación antes de enviar, fechas mal escritas que no se
 * envían, total en vivo exacto, `Idempotency-Key` del alta (doble clic y reintentos tras
 * 409/429 sin duplicar ni perder lo escrito), errores 400 junto a su campo, avisos del
 * servidor tras guardar (código conocido traducido, desconocido con su texto), edición
 * con solo los cambios, permisos por rol y peticiones siempre relativas al subdominio.
 */
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { defined, json, type RecordedRequest } from '../test/fakeApi';
import { emptyInvoicingSettings } from '../test/fakeSales';
import { draftSale, issuedSale, renderSales, salesWorld } from '../test/salesFixtures';

type User = ReturnType<typeof userEvent.setup>;
const BASE = '/api/invoicing/invoices/';
const NEW = 'Nueva factura de venta';
const EDIT = 'Editar borrador de factura de venta';
const DRAFT_PANEL = 'Borrador de factura de venta';

const calls = (requests: RecordedRequest[], method: string, path = BASE) =>
  requests.filter((r) => r.method === method && r.url.split('?')[0] === path);

const listOf = (input: HTMLElement) =>
  defined(document.getElementById(defined(input.getAttribute('aria-controls'))));

async function pickCustomer(user: User, text = 'Constru') {
  const input = screen.getByRole('combobox', { name: 'Cliente' });
  await user.click(input);
  await user.type(input, text);
  await user.click(
    await within(listOf(input)).findByRole('option', { name: /Construcciones Malabo SA/ }),
  );
}

/** Rellena un alta mínima válida: cliente y una línea de 2 × 50.000. */
async function fillMinimal(user: User) {
  await screen.findByRole('heading', { level: 1, name: NEW });
  await pickCustomer(user);
  await user.type(screen.getByLabelText('Descripción de la línea 1'), 'Consultoría');
  await user.clear(screen.getByLabelText('Cantidad de la línea 1'));
  await user.type(screen.getByLabelText('Cantidad de la línea 1'), '2');
  await user.type(screen.getByLabelText('Precio unitario de la línea 1'), '50000');
}

function deferred() {
  let resolve: (response: Response) => void = () => undefined;
  const promise = new Promise<Response>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-17T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Factura de venta: alta del borrador', () => {
  it('la lista tiene el botón «Nueva factura de venta» y lleva al alta', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices');
    await user.click(await screen.findByRole('button', { name: NEW }));
    expect(view.currentUrl()).toBe('/sales-invoices/new');
    expect(await screen.findByRole('heading', { level: 1, name: NEW })).toBeInTheDocument();
  });

  it('sin datos: dice qué falta y no envía nada', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices/new');
    await screen.findByRole('heading', { level: 1, name: NEW });
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    expect(await screen.findByText('Elige el cliente.')).toBeInTheDocument();
    expect(screen.getByText('Escribe la descripción de la línea.')).toBeInTheDocument();
    expect(screen.getByText('Escribe el precio unitario (0 si no tiene).')).toBeInTheDocument();
    expect(screen.getByText(/datos que corregir/)).toBeInTheDocument();
    expect(calls(view.requests, 'POST')).toHaveLength(0);
  });

  it('una fecha mal escrita bloquea el envío (nunca se trata como vacía)', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices/new');
    await fillMinimal(user);
    const delivery = screen.getByLabelText('Fecha de entrega');
    await user.type(delivery, '31/02/2026');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await waitFor(() => expect(delivery).toHaveAttribute('aria-invalid', 'true'));
    expect(screen.getByText('Hay 1 dato que corregir.')).toBeInTheDocument();
    expect(
      screen.getByText('Escribe la fecha como DD/MM/AAAA, por ejemplo 17/12/2026.'),
    ).toBeVisible();
    expect(calls(view.requests, 'POST')).toHaveLength(0);
  });

  it('solo ofrece cuentas de ingresos admitidas (70 salvo 709) y la 706 por defecto', async () => {
    const user = userEvent.setup();
    renderSales(salesWorld(), '/sales-invoices/new');
    await screen.findByRole('heading', { level: 1, name: NEW });
    const account = screen.getByRole('combobox', { name: 'Cuenta de ingresos de la línea 1' });
    await waitFor(() =>
      expect(account).toHaveAccessibleDescription('Vacía: cuenta por defecto 706'),
    );
    await user.click(account);
    await user.type(account, '7');
    const options = within(listOf(account))
      .getAllByRole('option')
      .map((option) => option.textContent);
    expect(options.some((text) => text.startsWith('701'))).toBe(true);
    expect(options.some((text) => text.startsWith('706'))).toBe(true);
    expect(options.some((text) => text.startsWith('709'))).toBe(false);
    expect(options.some((text) => /^70\s/.test(text))).toBe(false);
  });

  it('total en vivo exacto con importes enormes (sin float)', async () => {
    const user = userEvent.setup();
    renderSales(salesWorld(), '/sales-invoices/new');
    await screen.findByRole('heading', { level: 1, name: NEW });
    await user.type(screen.getByLabelText('Descripción de la línea 1'), 'Obra');
    await user.type(screen.getByLabelText('Precio unitario de la línea 1'), '9007199254740993');
    // Importe de la línea y total de la factura, ambos exactos (2^53 + 1).
    expect(await screen.findAllByText('9.007.199.254.740.993')).toHaveLength(2);
  });

  it('guarda con Idempotency-Key, va al panel y muestra los avisos en tono neutro', async () => {
    const user = userEvent.setup();
    const world = salesWorld({ invoices: [] });
    const view = renderSales(world, '/sales-invoices/new');
    await fillMinimal(user);
    await user.selectOptions(screen.getByLabelText('Idioma del documento'), 'Español / Francés');
    // Vencimiento ya pasado y sin fecha de emisión: el servidor avisa (draft_due_date_past).
    await user.type(screen.getByLabelText('Vencimiento'), '10/12/2026');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    const panel = await screen.findByRole('dialog', { name: DRAFT_PANEL });
    expect(within(panel).getByText('Borrador guardado.')).toBeInTheDocument();
    const warning = within(panel).getByText(
      /El vencimiento \(10\/12\/2026\) ya es anterior a hoy y el borrador no tiene fecha de emisión/,
    );
    expect(warning.closest('[role]')).toHaveAttribute('role', 'status');
    expect(within(panel).queryByRole('alert')).toBeNull();

    const [post] = calls(view.requests, 'POST');
    expect(defined(post).headers['idempotency-key']).toMatch(/.+/);
    expect(JSON.parse(defined(defined(post).body))).toEqual({
      customer: 1,
      due_date: '2026-12-10',
      language: 'fr',
      lines: [{ description: 'Consultoría', quantity: '2', unit_price: '50000' }],
    });
    expect(view.currentUrl()).toMatch(/^\/sales-invoices\?invoice=\d+$/);
  });

  it('un aviso con código desconocido muestra el texto del servidor', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld({ invoices: [] }), '/sales-invoices/new', '1', {
      '/invoicing/invoices/': (r) =>
        r.method === 'POST'
          ? json(
              {
                ...draftSale({ id: 777 }),
                warnings: ['Aviso nuevo del servidor.'],
                warning_codes: ['algo_nuevo'],
              },
              201,
            )
          : json({ count: 0, next: null, previous: null, results: [] }),
      '/invoicing/invoices/777/': () => json(draftSale({ id: 777 })),
    });
    await fillMinimal(user);
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    const panel = await screen.findByRole('dialog', { name: DRAFT_PANEL });
    expect(within(panel).getByText('Aviso nuevo del servidor.')).toBeInTheDocument();
    expect(view.currentUrl()).toBe('/sales-invoices?invoice=777');
  });

  it('doble clic: una sola petición', async () => {
    const user = userEvent.setup();
    const gate = deferred();
    const world = salesWorld({ invoices: [] });
    const routes = world.sales.routes();
    const view = renderSales(world, '/sales-invoices/new', '1', {
      '/invoicing/invoices/': (r) =>
        r.method === 'POST' ? gate.promise : defined(routes['/invoicing/invoices/'])(r),
    });
    await fillMinimal(user);
    const save = screen.getByRole('button', { name: 'Guardar borrador' });
    await user.dblClick(save);
    await user.keyboard('{Control>}s{/Control}');
    expect(calls(view.requests, 'POST')).toHaveLength(1);
    await act(async () => {
      gate.resolve(json({ ...draftSale({ id: 778 }), warnings: [], warning_codes: [] }, 201));
      await gate.promise;
    });
    expect(calls(view.requests, 'POST')).toHaveLength(1);
  });

  it.each([409, 429])(
    'un %i conserva lo escrito y la misma clave: el reintento no duplica',
    async (status) => {
      const user = userEvent.setup();
      const world = salesWorld({ invoices: [] });
      const routes = world.sales.routes();
      let fail = true;
      const view = renderSales(world, '/sales-invoices/new', '1', {
        '/invoicing/invoices/': (r) => {
          if (r.method === 'POST' && fail) {
            fail = false;
            return json({ detail: 'Ocupado, reinténtalo.' }, status);
          }
          return defined(routes['/invoicing/invoices/'])(r);
        },
      });
      await fillMinimal(user);
      await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
      expect(
        await screen.findByText(/No ha llegado una respuesta clara del servidor/),
      ).toBeInTheDocument();
      expect(screen.getByLabelText('Descripción de la línea 1')).toHaveValue('Consultoría');
      expect(screen.getByRole('combobox', { name: 'Cliente' })).toHaveValue(
        'Construcciones Malabo SA',
      );
      await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
      await screen.findByRole('dialog', { name: DRAFT_PANEL });
      const posts = calls(view.requests, 'POST');
      expect(posts).toHaveLength(2);
      expect(defined(posts[1]).headers['idempotency-key']).toBe(
        defined(posts[0]).headers['idempotency-key'],
      );
      expect(world.sales.invoices.get('1')).toHaveLength(1);
    },
  );

  it('un 400 con campo: el error va debajo del campo, se conserva lo escrito y la clave cambia', async () => {
    const user = userEvent.setup();
    const world = salesWorld({ invoices: [] });
    const routes = world.sales.routes();
    let fail = true;
    const view = renderSales(world, '/sales-invoices/new', '1', {
      '/invoicing/invoices/': (r) => {
        if (r.method === 'POST' && fail) {
          fail = false;
          return json(
            {
              detail: 'El tercero X no está marcado como cliente: márcalo antes de facturarle.',
              code: 'not_customer',
              field: 'customer',
            },
            400,
          );
        }
        return defined(routes['/invoicing/invoices/'])(r);
      },
    });
    await fillMinimal(user);
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    expect(
      await screen.findByText(
        'El tercero X no está marcado como cliente: márcalo antes de facturarle.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Cliente' })).toHaveAttribute(
      'aria-invalid',
      'true',
    );
    expect(screen.getByLabelText('Descripción de la línea 1')).toHaveValue('Consultoría');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await screen.findByRole('dialog', { name: DRAFT_PANEL });
    const posts = calls(view.requests, 'POST');
    expect(posts).toHaveLength(2);
    expect(defined(posts[1]).headers['idempotency-key']).not.toBe(
      defined(posts[0]).headers['idempotency-key'],
    );
  });

  it('un 400 de una línea (`lines.0.quantity`) va junto a la cantidad de esa línea', async () => {
    const user = userEvent.setup();
    renderSales(salesWorld({ invoices: [] }), '/sales-invoices/new', '1', {
      '/invoicing/invoices/': (r) =>
        r.method === 'POST'
          ? json(
              {
                detail: 'Línea 1: la cantidad supera el máximo admitido.',
                code: 'amount_limit',
                field: 'lines.0.quantity',
              },
              400,
            )
          : json({ count: 0, next: null, previous: null, results: [] }),
    });
    await fillMinimal(user);
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await waitFor(() =>
      expect(screen.getByLabelText('Cantidad de la línea 1')).toHaveAttribute(
        'aria-invalid',
        'true',
      ),
    );
  });

  it('lo escrito sigue ahí al salir y volver al alta (borrador de sesión)', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices/new');
    await fillMinimal(user);
    await user.click(screen.getByRole('link', { name: 'Volver a las facturas de venta' }));
    await screen.findByRole('heading', { level: 1, name: 'Facturas de venta' });
    await user.click(screen.getByRole('button', { name: NEW }));
    expect(await screen.findByLabelText('Descripción de la línea 1')).toHaveValue('Consultoría');
    expect(
      screen.getByText(/Se ha recuperado lo que escribiste antes en esta sesión/),
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Vaciar el formulario' }));
    expect(screen.getByLabelText('Descripción de la línea 1')).toHaveValue('');
    expect(view.currentUrl()).toBe('/sales-invoices/new');
  });

  it('sin configuración de facturación: lo avisa (se puede guardar, no emitir)', async () => {
    renderSales(salesWorld({ settings: emptyInvoicingSettings() }), '/sales-invoices/new');
    expect(
      await screen.findByText(
        /Falta la configuración de facturación: diario de ventas o cuenta de clientes/,
      ),
    ).toBeInTheDocument();
  });

  it('todas las peticiones van al /api relativo del subdominio de la empresa', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld({ invoices: [] }), '/sales-invoices/new', '3');
    await fillMinimal(user);
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await screen.findByRole('dialog', { name: DRAFT_PANEL });
    expect(view.requests.length).toBeGreaterThan(0);
    for (const request of view.requests) {
      expect(request.url.startsWith('/api/')).toBe(true);
      expect(request.headers).not.toHaveProperty('x-company');
    }
  });
});

describe('Factura de venta: edición del borrador', () => {
  it('carga el borrador y envía solo lo que cambia', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices/501/edit');
    await screen.findByRole('heading', { level: 1, name: EDIT });
    expect(screen.getByLabelText('Descripción de la línea 1')).toHaveValue('Servicio 1');
    expect(screen.getByLabelText('Idioma del documento')).toHaveValue('fr');
    await user.type(screen.getByLabelText('Fecha de entrega'), '15/12/2026');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    const panel = await screen.findByRole('dialog', { name: DRAFT_PANEL });
    expect(within(panel).getByText('Borrador guardado.')).toBeInTheDocument();
    const [post] = calls(view.requests, 'POST', `${BASE}501/edit/`);
    expect(JSON.parse(defined(defined(post).body))).toEqual({
      expected_version: 3,
      delivery_date: '2026-12-15',
    });
    expect(view.currentUrl()).toBe('/sales-invoices?invoice=501');
  });

  it('sin cambios no envía nada y vuelve al panel', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices/501/edit');
    await screen.findByRole('heading', { level: 1, name: EDIT });
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await screen.findByRole('dialog', { name: DRAFT_PANEL });
    expect(calls(view.requests, 'POST', `${BASE}501/edit/`)).toHaveLength(0);
  });

  it('vencimiento anterior a la emisión: lo dice el navegador y no envía', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices/501/edit');
    await screen.findByRole('heading', { level: 1, name: EDIT });
    await user.type(screen.getByLabelText('Fecha de emisión'), '15/12/2026');
    await user.type(screen.getByLabelText('Vencimiento'), '14/12/2026');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    expect(
      await screen.findByText('El vencimiento no puede ser anterior a la fecha de emisión.'),
    ).toBeInTheDocument();
    expect(calls(view.requests, 'POST', `${BASE}501/edit/`)).toHaveLength(0);
  });

  it('una factura emitida no se edita', async () => {
    renderSales(salesWorld(), '/sales-invoices/500/edit');
    expect(
      await screen.findByText('La factura FV-2026-000001 ya está emitida: no se puede cambiar.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Guardar borrador' })).toBeNull();
    expect(screen.getByRole('link', { name: 'Abrir la factura' })).toHaveAttribute(
      'href',
      '/sales-invoices?invoice=500',
    );
  });

  it('si otro usuario la emitió mientras tanto, el 400 lleva al aviso de factura emitida', async () => {
    const user = userEvent.setup();
    const world = salesWorld();
    renderSales(world, '/sales-invoices/501/edit');
    await screen.findByRole('heading', { level: 1, name: EDIT });
    const invoice = defined(world.sales.invoices.get('1')?.find((i) => i.id === 501));
    Object.assign(invoice, issuedSale({ id: 501, number: 'FV-2026-000009' }));
    await user.type(screen.getByLabelText('Fecha de entrega'), '15/12/2026');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    // Tras la respuesta se relee el borrador: ya está emitido y el formulario se cierra.
    expect(
      await screen.findByText('La factura FV-2026-000009 ya está emitida: no se puede cambiar.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Guardar borrador' })).toBeNull();
  });
});

describe('Factura de venta: permisos', () => {
  it.each([
    ['/sales-invoices/new', NEW],
    ['/sales-invoices/501/edit', EDIT],
  ])('el lector no accede a %s', async (path, title) => {
    const view = renderSales(salesWorld(), path, '2');
    expect(
      await screen.findByText('Tu rol solo permite consultar las facturas de venta.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1, name: title })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Guardar borrador' })).toBeNull();
    expect(view.requests.some((r) => r.method !== 'GET' && !r.url.startsWith('/api/auth/'))).toBe(
      false,
    );
  });

  it('el lector no ve el botón de alta en la lista', async () => {
    renderSales(salesWorld(), '/sales-invoices', '2');
    await screen.findByRole('link', { name: 'FV-2026-000001' });
    expect(screen.queryByRole('button', { name: NEW })).toBeNull();
  });

  it('el contador sí crea', async () => {
    const user = userEvent.setup();
    renderSales(salesWorld({ invoices: [] }), '/sales-invoices/new', '3');
    await fillMinimal(user);
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    expect(await screen.findByRole('dialog', { name: DRAFT_PANEL })).toBeInTheDocument();
  });
});

describe('Factura de venta: idiomas', () => {
  it('en francés', async () => {
    await i18n.changeLanguage('fr');
    renderSales(salesWorld(), '/sales-invoices/new');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Nouvelle facture de vente' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Enregistrer le brouillon' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Espagnol / Français' })).toBeInTheDocument();
  });

  it('en inglés', async () => {
    await i18n.changeLanguage('en');
    renderSales(salesWorld(), '/sales-invoices/new');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'New sales invoice' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Spanish / English' })).toBeInTheDocument();
  });
});
