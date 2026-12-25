import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { defined, type RecordedRequest } from '../test/fakeApi';
import { emptySettings, fullSettings, VAT_NOT_REGISTERED_WARNING } from '../test/fakePurchases';
import { draftInvoice, purchasesWorld, renderPurchases } from '../test/purchaseFixtures';

type User = ReturnType<typeof userEvent.setup>;
const BASE = '/api/invoicing/purchase-invoices/';

const calls = (requests: RecordedRequest[], method: string, path = BASE) =>
  requests.filter((r) => r.method === method && r.url.split('?')[0] === path);

const listOf = (input: HTMLElement) =>
  defined(document.getElementById(defined(input.getAttribute('aria-controls'))));

async function pickSupplier(user: User, text: string, option: RegExp) {
  const input = screen.getByRole('combobox', { name: 'Proveedor' });
  await user.click(input);
  await user.type(input, text);
  await user.click(await within(listOf(input)).findByRole('option', { name: option }));
}

async function pickAccount(user: User, line: number, text: string, option: RegExp) {
  const input = screen.getByRole('combobox', {
    name: `Cuenta de gasto de la línea ${String(line)}`,
  });
  await user.click(input);
  await user.type(input, text);
  await user.click(within(listOf(input)).getByRole('option', { name: option }));
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-11T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Facturas de compra: lista', () => {
  it('busca en el servidor por número de proveedor', async () => {
    const user = userEvent.setup();
    const view = renderPurchases(purchasesWorld(), '/purchase-invoices');
    await screen.findByRole('link', { name: 'DB-2026-10' });
    await user.type(
      screen.getByRole('searchbox', { name: 'Buscar por número o proveedor' }),
      'db-2026-77',
    );
    await waitFor(() =>
      expect(view.requests.some((r) => r.url.includes('search=db-2026-77'))).toBe(true),
    );
    await waitFor(() => expect(screen.queryByRole('link', { name: 'DB-2026-10' })).toBeNull());
    expect(await screen.findByRole('link', { name: 'DB-2026-77' })).toBeVisible();
  });

  it('muestra las facturas, el botón de alta y filtra por estado en el servidor', async () => {
    const user = userEvent.setup();
    const view = renderPurchases(purchasesWorld(), '/purchase-invoices');
    expect(await screen.findByRole('link', { name: 'DB-2026-77' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'DB-2026-10' })).toBeInTheDocument();
    expect(screen.getByText('FC-2026-000001')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Nueva factura de compra' })).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Estado'), 'Borradores');
    await waitFor(() =>
      expect(view.requests.some((r) => r.url.includes('status=draft'))).toBe(true),
    );
    expect(await screen.findByText('1 factura.')).toBeInTheDocument();
  });

  it('el lector no ve el botón de alta', async () => {
    renderPurchases(purchasesWorld(), '/purchase-invoices', '2');
    await screen.findByRole('link', { name: 'DB-2026-77' });
    expect(screen.queryByRole('button', { name: 'Nueva factura de compra' })).toBeNull();
  });

  it('el libro de recibidas muestra los totales del servidor y el cuadre', async () => {
    renderPurchases(purchasesWorld(), '/purchase-invoices?tab=book');
    expect(await screen.findByText('El libro cuadra con la contabilidad.')).toBeInTheDocument();
    const table = screen.getByRole('table', { name: /Facturas recibidas del/ });
    expect(within(table).getByRole('link', { name: 'FC-2026-000001' })).toBeInTheDocument();
    expect(within(table).getByText('Total (1 factura)')).toBeInTheDocument();
  });
});

describe('Facturas de compra: alta del borrador', () => {
  it('sin datos: dice qué falta y no envía nada', async () => {
    const user = userEvent.setup();
    const view = renderPurchases(purchasesWorld(), '/purchase-invoices/new');
    await screen.findByRole('heading', { level: 1, name: 'Nueva factura de compra' });
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    expect(await screen.findByText('Elige el proveedor.')).toBeInTheDocument();
    expect(screen.getByText('Escribe el número de la factura del proveedor.')).toBeInTheDocument();
    expect(
      screen.getByText('Escribe la base sin IVA que figura en la factura del proveedor.'),
    ).toBeInTheDocument();
    expect(screen.getByText('Escribe la descripción de la línea.')).toBeInTheDocument();
    expect(calls(view.requests, 'POST')).toHaveLength(0);
  });

  it('solo ofrece cuentas de gasto admitidas y avisa si la base no cuadra; guarda con Idempotency-Key', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld({ invoices: [] });
    const view = renderPurchases(world, '/purchase-invoices/new');
    await screen.findByRole('heading', { level: 1, name: 'Nueva factura de compra' });
    await pickSupplier(user, 'Distri', /Distribuciones Bata SL/);
    await user.type(screen.getByLabelText('Número de la factura del proveedor'), 'DB-99');
    await user.type(screen.getByLabelText('Fecha de la factura del proveedor'), '10/12/2026');
    await user.type(
      screen.getByLabelText('Base (total sin IVA) según la factura del proveedor, en XAF'),
      '120000',
    );

    const account = screen.getByRole('combobox', { name: 'Cuenta de gasto de la línea 1' });
    await user.click(account);
    await user.type(account, '6');
    const options = within(listOf(account))
      .getAllByRole('option')
      .map((option) => option.textContent);
    expect(options.some((text) => text.startsWith('601'))).toBe(true);
    expect(options.some((text) => text.startsWith('603'))).toBe(false);
    expect(options.some((text) => text.startsWith('681'))).toBe(false);
    await user.clear(account);
    await pickAccount(user, 1, '605', /^605 Otras compras/);

    await user.type(screen.getByLabelText('Descripción de la línea 1'), 'Papel');
    await user.clear(screen.getByLabelText('Cantidad de la línea 1'));
    await user.type(screen.getByLabelText('Cantidad de la línea 1'), '2');
    await user.type(screen.getByLabelText('Precio unitario de la línea 1'), '50000');
    expect(
      await screen.findByText(/La suma de las líneas \(100\.000 XAF\) no coincide/),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    expect(await screen.findByText('Borrador guardado.')).toBeInTheDocument();
    const [post] = calls(view.requests, 'POST');
    expect(defined(post).headers['idempotency-key']).toMatch(/.+/);
    expect(JSON.parse(defined(defined(post).body))).toEqual({
      supplier: 2,
      supplier_invoice_number: 'DB-99',
      supplier_invoice_date: '2026-12-10',
      supplier_total: '120000',
      lines: [{ description: 'Papel', quantity: '2', unit_price: '50000', account: 22 }],
    });
    // La ficha muestra un único aviso con los importes localizados y la diferencia.
    expect(
      await screen.findByText(
        /no coincide con la suma de las líneas \(100\.000 XAF\)\. La diferencia es de 20\.000 XAF/,
      ),
    ).toBeVisible();
  });

  it('sin cuenta de gasto por defecto: aviso arriba y la línea sin cuenta lo dice', async () => {
    const user = userEvent.setup();
    const settings = {
      ...fullSettings(),
      default_expense_account: null,
      default_expense_account_code: null,
    };
    const view = renderPurchases(purchasesWorld({ settings }), '/purchase-invoices/new');
    expect(
      await screen.findByText(
        'Falta la configuración de compras: diario, cuenta de proveedores o cuenta de gasto por defecto. Pide a un administrador que la complete.',
      ),
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    expect(
      await screen.findByText('Elige la cuenta de gasto (no hay cuenta por defecto configurada).'),
    ).toBeInTheDocument();
    expect(calls(view.requests, 'POST')).toHaveLength(0);
  });

  it('aviso de configuración en francés', async () => {
    await i18n.changeLanguage('fr');
    renderPurchases(purchasesWorld({ settings: emptySettings() }), '/purchase-invoices/new');
    expect(
      await screen.findByText(
        /La configuration des achats est incomplète : journal, compte fournisseurs ou compte de charge par défaut/,
      ),
    ).toBeInTheDocument();
  });

  it('el lector no puede crear: aviso sin formulario', async () => {
    renderPurchases(purchasesWorld(), '/purchase-invoices/new', '2');
    expect(
      await screen.findByText('Tu rol solo permite consultar las facturas de compra.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Guardar borrador' })).toBeNull();
  });

  it('error del servidor en el número del proveedor: va debajo de su campo', async () => {
    const user = userEvent.setup();
    const view = renderPurchases(purchasesWorld(), '/purchase-invoices/501/edit');
    const number = await screen.findByLabelText('Número de la factura del proveedor');
    await user.clear(number);
    await user.type(number, '###');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    expect(
      await screen.findByText('El número debe contener al menos una letra o una cifra.'),
    ).toBeInTheDocument();
    expect(calls(view.requests, 'POST', `${BASE}501/edit/`)).toHaveLength(0);
  });

  it('editar envía solo lo que cambia', async () => {
    const user = userEvent.setup();
    const view = renderPurchases(purchasesWorld(), '/purchase-invoices/501/edit');
    const date = await screen.findByLabelText('Fecha de registro');
    await user.type(date, '09/12/2026');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await screen.findByText('Borrador guardado.');
    const [post] = calls(view.requests, 'POST', `${BASE}501/edit/`);
    expect(JSON.parse(defined(defined(post).body))).toEqual({
      expected_version: 2,
      registration_date: '2026-12-09',
    });
  });

  it('una fecha opcional mal escrita no se envía como vacía (que sería «hoy»)', async () => {
    const user = userEvent.setup();
    const view = renderPurchases(purchasesWorld(), '/purchase-invoices/501/edit');
    const date = await screen.findByLabelText('Fecha de registro');
    await user.type(date, '31/02/2026');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await waitFor(() => expect(date).toHaveAttribute('aria-invalid', 'true'));
    expect(calls(view.requests, 'POST', `${BASE}501/edit/`)).toHaveLength(0);
  });
});

describe('Facturas de compra: detalle, registro y borrado', () => {
  it('registrar: confirma con el asiento que se generará y muestra los avisos', async () => {
    const user = userEvent.setup();
    const view = renderPurchases(purchasesWorld(), '/purchase-invoices/501');
    await screen.findByRole('heading', { level: 2, name: 'Borrador de factura de compra' });
    expect(screen.getByText('Pedido urgente')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Registrar factura' }));
    const dialog = await screen.findByRole('dialog', { name: 'Registrar la factura de compra' });
    expect(within(dialog).getByText('Debe y Haber cuadran.')).toBeInTheDocument();
    const table = within(dialog).getByRole('table');
    expect(within(table).getByText('601')).toBeInTheDocument();
    expect(within(table).getByText('628')).toBeInTheDocument();
    expect(within(table).getByText('401')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Registrar factura' }));
    expect(
      await screen.findByText('Factura registrada con el número FC-2026-000002.'),
    ).toBeInTheDocument();
    expect(screen.getByText(VAT_NOT_REGISTERED_WARNING)).toBeInTheDocument();
    const [post] = calls(view.requests, 'POST', `${BASE}501/register/`);
    expect(JSON.parse(defined(defined(post).body))).toEqual({
      expected_version: draftInvoice().version,
      expected_total: draftInvoice().total,
    });
    expect(defined(post).headers['idempotency-key']).toMatch(/.+/);
    expect(screen.getByRole('link', { name: 'CO-2026-000002' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Registrar factura' })).toBeNull();
  });

  it('registrar: vuelve a leer la factura y la vista previa usa los datos nuevos', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld();
    const view = renderPurchases(world, '/purchase-invoices/501');
    await screen.findByRole('heading', { level: 2, name: 'Borrador de factura de compra' });
    // Otro usuario cambia la factura: la caché tiene 601 y 628; el servidor, solo 605.
    const invoice = defined(world.purchases.invoices.get('1')?.find((i) => i.id === 501));
    invoice.lines = [
      {
        ...defined(invoice.lines[0]),
        account: 22,
        account_code: '605',
        account_name: 'Otras compras',
        amount: '150000',
        unit_price: '150000',
      },
    ];
    invoice.lines.splice(1);
    const before = calls(view.requests, 'GET', `${BASE}501/`).length;
    await user.click(screen.getByRole('button', { name: 'Registrar factura' }));
    const dialog = await screen.findByRole('dialog', { name: 'Registrar la factura de compra' });
    const table = await within(dialog).findByRole('table');
    expect(within(table).getByText('605')).toBeInTheDocument();
    expect(within(table).queryByText('628')).toBeNull();
    expect(calls(view.requests, 'GET', `${BASE}501/`).length).toBeGreaterThan(before);
    expect(within(dialog).getByRole('button', { name: 'Registrar factura' })).toBeEnabled();
  });

  it('registrar: si no se puede volver a leer la factura, lo dice y no deja registrar', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld();
    renderPurchases(world, '/purchase-invoices/501');
    await screen.findByRole('heading', { level: 2, name: 'Borrador de factura de compra' });
    world.purchases.invoices.set('1', []);
    await user.click(screen.getByRole('button', { name: 'Registrar factura' }));
    const dialog = await screen.findByRole('dialog', { name: 'Registrar la factura de compra' });
    expect(
      await within(dialog).findByText(
        'No se pudo volver a leer la factura. No se puede registrar sin comprobar los datos actuales.',
      ),
    ).toBeInTheDocument();
    expect(within(dialog).queryByRole('table')).toBeNull();
    expect(within(dialog).getByRole('button', { name: 'Registrar factura' })).toBeDisabled();
  });

  it('registrar con la base distinta de las líneas: bloqueado en el diálogo', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld({ invoices: [draftInvoice({ supplier_total: '160000' })] });
    renderPurchases(world, '/purchase-invoices/501');
    expect(await screen.findByText(/no coincide con la suma de las líneas/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Registrar factura' }));
    const dialog = await screen.findByRole('dialog', { name: 'Registrar la factura de compra' });
    expect(within(dialog).getByRole('button', { name: 'Registrar factura' })).toBeDisabled();
  });

  it('sin configuración de compras: lo dice y el servidor rechaza el registro', async () => {
    const user = userEvent.setup();
    renderPurchases(purchasesWorld({ settings: emptySettings() }), '/purchase-invoices/501');
    expect(await screen.findByText(/Falta la configuración de compras/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Registrar factura' }));
    const dialog = await screen.findByRole('dialog', { name: 'Registrar la factura de compra' });
    await user.click(within(dialog).getByRole('button', { name: 'Registrar factura' }));
    expect(
      await within(dialog).findByText(/Falta configurar el diario de compras/),
    ).toBeInTheDocument();
  });

  it('borrar el borrador pide confirmación y vuelve a la lista', async () => {
    const user = userEvent.setup();
    const view = renderPurchases(purchasesWorld(), '/purchase-invoices/501');
    await user.click(await screen.findByRole('button', { name: 'Borrar borrador' }));
    const dialog = await screen.findByRole('dialog', { name: 'Borrar el borrador' });
    await user.click(within(dialog).getByRole('button', { name: 'Borrar borrador' }));
    await screen.findByRole('heading', { level: 1, name: 'Facturas de compra' });
    expect(calls(view.requests, 'DELETE', `${BASE}501/`)).toHaveLength(1);
    expect(screen.queryByRole('link', { name: 'DB-2026-77' })).toBeNull();
  });

  it('el lector: sin acciones, sin observaciones ni dirección', async () => {
    renderPurchases(purchasesWorld(), '/purchase-invoices/501', '2');
    await screen.findByRole('heading', { level: 2, name: 'Borrador de factura de compra' });
    expect(screen.queryByRole('button', { name: 'Registrar factura' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Editar borrador' })).toBeNull();
    expect(screen.queryByText('Pedido urgente')).toBeNull();
    expect(screen.queryByText('Avenida de Bata 1')).toBeNull();
  });

  it('registrada: número FC, enlace al asiento y sin acciones', async () => {
    renderPurchases(purchasesWorld(), '/purchase-invoices/500');
    await screen.findByRole('heading', { level: 2, name: 'Factura de compra FC-2026-000001' });
    expect(screen.getByRole('link', { name: 'CO-2026-000001' })).toHaveAttribute(
      'href',
      '/entries/77',
    );
    expect(screen.queryByRole('button', { name: 'Borrar borrador' })).toBeNull();
  });

  it('en francés', async () => {
    await i18n.changeLanguage('fr');
    renderPurchases(purchasesWorld(), '/purchase-invoices/501');
    expect(
      await screen.findByRole('heading', { level: 2, name: "Brouillon de facture d'achat" }),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Enregistrer la facture' })).toBeInTheDocument();
  });
});
