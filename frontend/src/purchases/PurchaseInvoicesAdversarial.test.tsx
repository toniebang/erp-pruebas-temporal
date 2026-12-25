/**
 * Pruebas adversariales de las pantallas de facturas de compra: doble envío e
 * Idempotency-Key, cambio de idioma con el formulario a medias, lector con datos
 * internos filtrados por error, registro con datos cambiados por otro o incoherentes,
 * errores del servidor, avisos con caracteres de control y libro de recibidas
 * descuadrado, fuera de orden o vacío.
 *
 * Las pruebas `it.fails` documentan defectos reales (ver el comentario de cada una).
 */
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { defined, json, type RecordedRequest } from '../test/fakeApi';
import { draftInvoice, purchasesWorld, renderPurchases } from '../test/purchaseFixtures';

type User = ReturnType<typeof userEvent.setup>;
const API = '/invoicing/purchase-invoices/';
const BASE = `/api${API}`;
const BOOK = '/invoicing/reports/received-invoices/';

const calls = (requests: RecordedRequest[], method: string, path = BASE) =>
  requests.filter((r) => r.method === method && r.url.split('?')[0] === path);

const listOf = (input: HTMLElement) =>
  defined(document.getElementById(defined(input.getAttribute('aria-controls'))));

function deferred() {
  let resolve: () => void = () => undefined;
  const promise = new Promise<void>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

async function fillDraft(user: User, base: string, price: string) {
  await screen.findByRole('heading', { level: 1, name: 'Nueva factura de compra' });
  const supplier = screen.getByRole('combobox', { name: 'Proveedor' });
  await user.click(supplier);
  await user.type(supplier, 'Distri');
  await user.click(
    await within(listOf(supplier)).findByRole('option', { name: /Distribuciones Bata SL/ }),
  );
  await user.type(screen.getByLabelText('Número de la factura del proveedor'), 'DB-99');
  await user.type(screen.getByLabelText('Fecha de la factura del proveedor'), '10/12/2026');
  await user.type(
    screen.getByLabelText('Base (total sin IVA) según la factura del proveedor, en XAF'),
    base,
  );
  await user.type(screen.getByLabelText('Descripción de la línea 1'), 'Papel');
  await user.type(screen.getByLabelText('Precio unitario de la línea 1'), price);
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-11T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('alta de compra: doble envío e Idempotency-Key', () => {
  it('doble clic en «Guardar borrador» mientras se envía: un solo POST', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld({ invoices: [] });
    const gate = deferred();
    const create = defined(world.purchases.routes()[API]);
    const view = renderPurchases(world, '/purchase-invoices/new', '1', {
      [API]: async (r) => {
        if (r.method === 'POST') await gate.promise;
        return create(r);
      },
    });
    await fillDraft(user, '1000', '1000');
    const save = screen.getByRole('button', { name: 'Guardar borrador' });
    await user.click(save);
    await user.click(save);
    await user.keyboard('{Control>}s{/Control}');
    gate.resolve();
    expect(await screen.findByText('Borrador guardado.')).toBeInTheDocument();
    expect(calls(view.requests, 'POST')).toHaveLength(1);
    expect(world.purchases.invoices.get('1')).toHaveLength(1);
  });

  it('sin respuesta (502): el reintento usa la misma clave; si cambia el contenido, otra', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld({ invoices: [] });
    const create = defined(world.purchases.routes()[API]);
    let fail = true;
    const view = renderPurchases(world, '/purchase-invoices/new', '1', {
      [API]: (r) =>
        r.method === 'POST' && fail ? json({ detail: 'Error interno.' }, 502) : create(r),
    });
    const save = () => user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    const keysFor = (total: string) =>
      new Set(
        calls(view.requests, 'POST')
          .filter(
            (r) =>
              (JSON.parse(defined(r.body)) as { supplier_total: string }).supplier_total === total,
          )
          .map((r) => r.headers['idempotency-key']),
      );
    await fillDraft(user, '1000', '1000');
    await save();
    await waitFor(() => expect(keysFor('1000').size).toBe(1));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Guardar borrador' })).toBeEnabled(),
    );
    await save();
    await waitFor(() => expect(calls(view.requests, 'POST').length).toBeGreaterThanOrEqual(2));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Guardar borrador' })).toBeEnabled(),
    );
    expect(keysFor('1000').size).toBe(1);

    // Cambia el contenido: otra factura, otra clave; el reintento de esta, la misma.
    const base = screen.getByLabelText(
      'Base (total sin IVA) según la factura del proveedor, en XAF',
    );
    await user.clear(base);
    await user.type(base, '2000');
    const price = screen.getByLabelText('Precio unitario de la línea 1');
    await user.clear(price);
    await user.type(price, '2000');
    await save();
    await waitFor(() => expect(keysFor('2000').size).toBe(1));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Guardar borrador' })).toBeEnabled(),
    );
    fail = false;
    await save();
    expect(await screen.findByText('Borrador guardado.')).toBeInTheDocument();
    expect(keysFor('2000').size).toBe(1);
    expect(keysFor('1000').has([...keysFor('2000')][0])).toBe(false);
    expect(world.purchases.invoices.get('1')).toHaveLength(1);
  });

  it('400 del servidor (respondió sin crear): el siguiente intento lleva otra clave', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld({ invoices: [] });
    const create = defined(world.purchases.routes()[API]);
    let first = true;
    const view = renderPurchases(world, '/purchase-invoices/new', '1', {
      [API]: (r) => {
        if (r.method === 'POST' && first) {
          first = false;
          return json({ supplier_invoice_number: ['Número no válido.'] }, 400);
        }
        return create(r);
      },
    });
    await fillDraft(user, '1000', '1000');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    expect(await screen.findByText('Número no válido.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    expect(await screen.findByText('Borrador guardado.')).toBeInTheDocument();
    const [a, b] = calls(view.requests, 'POST');
    expect(defined(a).headers['idempotency-key']).not.toBe(defined(b).headers['idempotency-key']);
  });
});

describe('alta de compra: cambio de idioma con el formulario a medias', () => {
  it('lo escrito en español («1.500.000») se envía igual tras pasar a francés', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld({ invoices: [] });
    const view = renderPurchases(world, '/purchase-invoices/new');
    await fillDraft(user, '1.500.000', '1.500.000');
    await user.tab();
    await i18n.changeLanguage('fr');
    await user.click(await screen.findByRole('button', { name: 'Sauvegarder le brouillon' }));
    await waitFor(() => expect(calls(view.requests, 'POST')).toHaveLength(1));
    const body = JSON.parse(defined(calls(view.requests, 'POST')[0]?.body)) as {
      supplier_total: string;
      lines: { unit_price: string }[];
    };
    expect(body.supplier_total).toBe('1500000');
    expect(body.lines[0]?.unit_price).toBe('1500000');
  });

  it('«1,500» en la base (ambiguo) sigue sin enviarse tras cambiar de idioma', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld({ invoices: [] });
    const view = renderPurchases(world, '/purchase-invoices/new');
    await fillDraft(user, '1,500', '1500');
    await user.tab();
    await i18n.changeLanguage('fr');
    await user.click(await screen.findByRole('button', { name: 'Sauvegarder le brouillon' }));
    await waitFor(() => expect(document.querySelector('[aria-invalid="true"]')).not.toBeNull());
    expect(calls(view.requests, 'POST')).toHaveLength(0);
  });
});

describe('lector', () => {
  // DEFECTO (BAJA, defensa en profundidad): PurchaseInvoicePanel.tsx (InvoiceHeader) muestra
  // dirección, emails y observaciones si llegan del servidor, sin mirar el permiso
  // `viewPurchaseInternalData` (que sí usa el formulario). Si el backend los filtrara
  // mal para el lector, la pantalla los enseñaría.
  it('no ve observaciones ni dirección aunque el servidor las envíe por error', async () => {
    const world = purchasesWorld();
    const serialize = world.purchases.serialize.bind(world.purchases);
    world.purchases.serialize = (raw, _role, list) => serialize(raw, 'admin', list);
    renderPurchases(world, '/purchase-invoices/501', '2');
    await screen.findByRole('heading', { level: 2, name: 'Borrador de factura de compra' });
    expect(screen.queryByText('Pedido urgente')).toBeNull();
    expect(screen.queryByText('Avenida de Bata 1')).toBeNull();
  });

  it('el lector no ve acciones en la lista, el detalle ni el formulario de edición', async () => {
    renderPurchases(purchasesWorld(), '/purchase-invoices/501/edit', '2');
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Guardar borrador' })).toBeNull(),
    );
    expect(screen.queryByLabelText('Descripción de la línea 1')).toBeNull();
  });
});

describe('registro: datos del servidor', () => {
  it('error 500 al registrar: lo dice, avisa de que puede estar registrada y reintenta con la misma clave', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld();
    const action = defined(world.purchases.routes()[`${API}*/*/`]);
    let first = true;
    const view = renderPurchases(world, '/purchase-invoices/501', '1', {
      [`${API}501/register/`]: (r) => {
        if (first) {
          first = false;
          return json({ detail: 'Error interno.' }, 500);
        }
        return action(r);
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Registrar factura' }));
    const dialog = await screen.findByRole('dialog', { name: 'Registrar la factura de compra' });
    await within(dialog).findByRole('table');
    await user.click(within(dialog).getByRole('button', { name: 'Registrar factura' }));
    expect(
      await within(dialog).findByText('No se ha podido registrar la factura.'),
    ).toBeInTheDocument();
    expect(within(dialog).getByText(/puede que la factura ya esté registrada/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Registrar factura' }));
    expect(
      await screen.findByText('Factura registrada con el número FC-2026-000002.'),
    ).toBeInTheDocument();
    const [a, b] = calls(view.requests, 'POST', `${BASE}501/register/`);
    expect(defined(a).headers['idempotency-key']).toBe(defined(b).headers['idempotency-key']);
  });

  it('doble clic en «Registrar factura»: un solo POST', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld();
    const action = defined(world.purchases.routes()[`${API}*/*/`]);
    const gate = deferred();
    const view = renderPurchases(world, '/purchase-invoices/501', '1', {
      [`${API}501/register/`]: async (r) => {
        await gate.promise;
        return action(r);
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Registrar factura' }));
    const dialog = await screen.findByRole('dialog', { name: 'Registrar la factura de compra' });
    await within(dialog).findByRole('table');
    const button = within(dialog).getByRole('button', { name: 'Registrar factura' });
    await user.click(button);
    await user.click(button);
    gate.resolve();
    expect(
      await screen.findByText('Factura registrada con el número FC-2026-000002.'),
    ).toBeInTheDocument();
    expect(calls(view.requests, 'POST', `${BASE}501/register/`)).toHaveLength(1);
  });

  it('avisos del servidor con controles bidi y de formato: se muestran sin ellos', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld();
    const action = defined(world.purchases.routes()[`${API}*/*/`]);
    renderPurchases(world, '/purchase-invoices/501', '1', {
      [`${API}501/register/`]: async (r) => {
        const response = action(r);
        const body = (await response.json()) as Record<string, unknown>;
        return json({ ...body, warnings: ['Proveedor \u202Eetnatropmi\u202C X\u0007', 'Otro'] });
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Registrar factura' }));
    const dialog = await screen.findByRole('dialog', { name: 'Registrar la factura de compra' });
    await within(dialog).findByRole('table');
    await user.click(within(dialog).getByRole('button', { name: 'Registrar factura' }));
    const shown = await screen.findByText(/^Proveedor .*etnatropmi/);
    expect(shown.textContent).toBe('Proveedor etnatropmi X');
    expect(shown.closest('bdi')).not.toBeNull();
    expect(screen.getByText('Otro')).toBeInTheDocument();
  });

  // DEFECTO (BAJA): ServerWarnings.tsx:23 usa el texto como `key`; dos avisos iguales
  // dan claves repetidas (React avisa por consola y puede reconciliar mal la lista).
  it('dos avisos idénticos se muestran los dos sin claves repetidas de React', async () => {
    const user = userEvent.setup();
    const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const world = purchasesWorld();
    const action = defined(world.purchases.routes()[`${API}*/*/`]);
    renderPurchases(world, '/purchase-invoices/501', '1', {
      [`${API}501/register/`]: async (r) => {
        const body = (await action(r).json()) as Record<string, unknown>;
        return json({ ...body, warnings: ['Repetido', 'Repetido'] });
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Registrar factura' }));
    const dialog = await screen.findByRole('dialog', { name: 'Registrar la factura de compra' });
    await within(dialog).findByRole('table');
    await user.click(within(dialog).getByRole('button', { name: 'Registrar factura' }));
    await screen.findByText('Factura registrada con el número FC-2026-000002.');
    try {
      expect(screen.getAllByText('Repetido')).toHaveLength(2);
      expect(errors.mock.calls.some((c) => String(c[0]).includes('same key'))).toBe(false);
    } finally {
      errors.mockRestore();
    }
  });

  // DEFECTO (MEDIA): RegisterPurchaseDialog.tsx `blocked` no incluye `!balanced` ni el
  // estado de la factura releída. Si la relectura trae una factura cuyo total no es la
  // suma de las líneas, el diálogo dice «Debe y Haber no cuadran» pero deja pulsar
  // «Registrar factura».
  it('relectura con total distinto de la suma de líneas: no deja registrar', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld();
    renderPurchases(world, '/purchase-invoices/501');
    await screen.findByRole('heading', { level: 2, name: 'Borrador de factura de compra' });
    const invoice = defined(world.purchases.invoices.get('1')?.find((i) => i.id === 501));
    invoice.total = '150001';
    invoice.supplier_total = '150001';
    await user.click(screen.getByRole('button', { name: 'Registrar factura' }));
    const dialog = await screen.findByRole('dialog', { name: 'Registrar la factura de compra' });
    // El contrato rechaza la relectura (total ≠ Σ líneas): no se puede comprobar ni registrar.
    expect(
      await within(dialog).findByText(/No se pudo volver a leer la factura/),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Registrar factura' })).toBeDisabled();
  });

  // DEFECTO (BAJA): la relectura del diálogo puede traer la factura ya registrada por
  // otro usuario; el diálogo sigue ofreciendo registrarla (el servidor lo rechaza).
  it('relectura: otro usuario ya la registró; el diálogo no ofrece registrarla', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld();
    renderPurchases(world, '/purchase-invoices/501');
    await screen.findByRole('heading', { level: 2, name: 'Borrador de factura de compra' });
    const invoice = defined(world.purchases.invoices.get('1')?.find((i) => i.id === 501));
    Object.assign(invoice, {
      status: 'registered',
      number: 'FC-2026-000009',
      registration_date: '2026-12-11',
      supplier_data_is_snapshot: true,
      journal_entry: 99,
      journal_entry_number: 'CO-2026-000009',
      registered_at: '2026-12-11T09:00:00Z',
    });
    await user.click(screen.getByRole('button', { name: 'Registrar factura' }));
    const dialog = await screen.findByRole('dialog', { name: 'Registrar la factura de compra' });
    await within(dialog).findByRole('table');
    expect(within(dialog).getByRole('button', { name: 'Registrar factura' })).toBeDisabled();
  });

  // DEFECTO (MEDIA): fetchPurchaseInvoice (purchaseInvoices.ts:59-65) no comprueba que la
  // factura devuelta sea la pedida (sí lo hace sameInvoice al editar y registrar). Si
  // GET /501/ devolviera la 502, el detalle la mostraría bajo la URL de la 501 y el
  // diálogo de registro registraría la 502 (usa `invoice.id` de la relectura).
  it('GET de la 501 que devuelve otra factura: no se muestra', async () => {
    const world = purchasesWorld();
    renderPurchases(world, '/purchase-invoices/501', '1', {
      [`${API}501/`]: () => json(draftInvoice({ id: 502, supplier_invoice_number: 'OTRA-502' })),
    });
    expect(await screen.findByText('No se ha podido cargar la factura de compra.')).toBeVisible();
    expect(screen.queryByText('OTRA-502')).toBeNull();
  });
});

describe('libro de facturas recibidas', () => {
  function bookBody(overrides: Record<string, unknown> = {}, check: Record<string, unknown> = {}) {
    const row = {
      id: 500,
      number: 'FC-2026-000001',
      supplier_invoice_number: 'DB-2026-10',
      supplier_invoice_date: '2026-11-20',
      registration_date: '2026-11-20',
      due_date: '2026-12-20',
      supplier: 2,
      supplier_name: 'Distribuciones Bata SL',
      supplier_tax_id: 'GQ654321',
      base: '150000',
      total: '150000',
      supplier_total: '150000',
      journal_entry: 77,
      journal_entry_number: 'CO-2026-000001',
      out_of_date_order: false,
    };
    return {
      notice: 'Informe interno.',
      date_from: '2026-01-01',
      date_to: '2026-12-11',
      currency: 'XAF',
      last_posting_number: 2,
      last_registration_number: 2,
      generated_at: '2026-12-11T12:00:00Z',
      count: 2,
      page: 1,
      page_size: 100,
      num_pages: 1,
      totals: { count: 2, base: '300000', total: '300000' },
      out_of_date_order: { count: 0, notice: null },
      ledger_check: {
        book_total: '300000',
        invoice_entries_credit: '300000',
        difference: '0',
        balanced: true,
        journal_code: 'CO',
        manual_movements: {
          journal_codes: [],
          count: 0,
          debit_total: '0',
          credit_total: '0',
          net: '0',
          truncated: false,
          results: [],
        },
        ...check,
      },
      results: [
        row,
        {
          ...row,
          id: 502,
          number: 'FC-2026-000002',
          supplier_invoice_number: 'DB-2026-11',
          registration_date: '2026-11-01',
          journal_entry: 78,
          journal_entry_number: 'CO-2026-000002',
          out_of_date_order: true,
        },
      ],
      ...overrides,
    };
  }

  it('descuadre negativo: dice el importe en valor absoluto y no «cuadra»', async () => {
    renderPurchases(purchasesWorld(), '/purchase-invoices?tab=book', '1', {
      [BOOK]: () =>
        json(
          bookBody({}, { invoice_entries_credit: '305000', difference: '-5000', balanced: false }),
        ),
    });
    expect(
      await screen.findByText(/^Descuadre de 5\.000 XAF entre el libro y la contabilidad/),
    ).toBeInTheDocument();
    expect(screen.queryByText('El libro cuadra con la contabilidad.')).toBeNull();
  });

  it('fuera del orden de fechas: aviso con el número y marca en la fila', async () => {
    renderPurchases(purchasesWorld(), '/purchase-invoices?tab=book', '1', {
      [BOOK]: () => json(bookBody({ out_of_date_order: { count: 1, notice: 'x' } })),
    });
    expect(
      await screen.findByText(/^1 factura de este periodo se registró con una fecha anterior/),
    ).toBeInTheDocument();
    const table = screen.getByRole('table', { name: /Facturas recibidas del/ });
    expect(within(table).getAllByText('Fuera del orden de fechas')).toHaveLength(1);
  });

  it('periodo vacío: lo dice y sin tabla; el cuadre a cero sigue visible', async () => {
    renderPurchases(purchasesWorld(), '/purchase-invoices?tab=book', '1', {
      [BOOK]: () =>
        json(
          bookBody(
            { count: 0, totals: { count: 0, base: '0', total: '0' }, results: [] },
            { book_total: '0', invoice_entries_credit: '0' },
          ),
        ),
    });
    expect(await screen.findByText(/^Ninguna factura registrada del/)).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: /Facturas recibidas del/ })).toBeNull();
    expect(screen.getByText('El libro cuadra con la contabilidad.')).toBeInTheDocument();
  });

  it('respuesta incoherente (balanced true con diferencia): error, nunca «cuadra»', async () => {
    renderPurchases(purchasesWorld(), '/purchase-invoices?tab=book', '1', {
      [BOOK]: () => json(bookBody({}, { difference: '1', balanced: true })),
    });
    expect(
      await screen.findByText('No se ha podido cargar el libro de facturas recibidas.'),
    ).toBeInTheDocument();
    expect(screen.queryByText('El libro cuadra con la contabilidad.')).toBeNull();
  });
});
