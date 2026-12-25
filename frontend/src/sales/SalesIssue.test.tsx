/**
 * Acciones del borrador en el panel de la factura de venta: Editar, Borrar y Emitir según
 * el rol; la emisión (IRREVERSIBLE) pide confirmación con el resumen y el asiento que se
 * contabilizará, envía `{ expected_version }` con `Idempotency-Key`, muestra el número asignado
 * y los avisos del servidor (neutros), no emite dos veces con doble clic ni al reintentar
 * tras 409/429, y renueva la clave cuando el servidor respondió sin emitir (400).
 */
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { fiscalYear } from '../test/fakeAccounting';
import { defined, json, type RecordedRequest } from '../test/fakeApi';
import { emptyInvoicingSettings } from '../test/fakeSales';
import { draftSale, issuedSale, lateSale, renderSales, salesWorld } from '../test/salesFixtures';

const BASE = '/api/invoicing/invoices/';
const ISSUE = `${BASE}501/issue/`;
const DRAFT = 'Borrador de factura de venta';
const DIALOG = 'Emitir la factura de venta';

const calls = (requests: RecordedRequest[], method: string, path: string) =>
  requests.filter((r) => r.method === method && r.url.split('?')[0] === path);

function deferred() {
  let resolve: (response: Response) => void = () => undefined;
  const promise = new Promise<Response>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

async function openIssueDialog(world = salesWorld(), company: '1' | '3' = '1', extra = {}) {
  const user = userEvent.setup();
  const view = renderSales(world, '/sales-invoices?invoice=501', company, extra);
  const panel = await screen.findByRole('dialog', { name: DRAFT });
  await user.click(await within(panel).findByRole('button', { name: 'Emitir factura' }));
  const dialog = await screen.findByRole('dialog', { name: DIALOG });
  await within(dialog).findByRole('table');
  return { user, view, panel, dialog };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-17T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Borrador de venta: acciones por rol', () => {
  it.each([
    ['administrador', '1'],
    ['contador', '3'],
  ] as const)('el %s ve Borrar, Editar y Emitir; Emitir es la acción principal', async (_r, c) => {
    renderSales(salesWorld(), '/sales-invoices?invoice=501', c);
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    expect(await within(panel).findByRole('button', { name: 'Emitir factura' })).toBeVisible();
    expect(within(panel).getByRole('button', { name: 'Editar borrador' })).toBeVisible();
    expect(within(panel).getByRole('button', { name: 'Borrar borrador' })).toBeVisible();
    expect(within(panel).getByRole('button', { name: 'Descargar PDF' })).toBeVisible();
  });

  it('el lector no ve Editar, Emitir ni Borrar', async () => {
    renderSales(salesWorld(), '/sales-invoices?invoice=501', '2');
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    await within(panel).findByRole('button', { name: 'Descargar PDF' });
    expect(within(panel).queryByRole('button', { name: /Editar|Emitir|Borrar/ })).toBeNull();
  });

  it('una factura emitida no tiene acciones de borrador', async () => {
    renderSales(salesWorld(), '/sales-invoices?invoice=500');
    const panel = await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000001' });
    await within(panel).findByRole('button', { name: 'Descargar PDF' });
    expect(within(panel).queryByRole('button', { name: /Editar|Emitir|Borrar/ })).toBeNull();
  });

  it('Editar lleva a la edición del borrador', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices?invoice=501');
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    await user.click(await within(panel).findByRole('button', { name: 'Editar borrador' }));
    expect(view.currentUrl()).toBe('/sales-invoices/501/edit');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Editar borrador de factura de venta' }),
    ).toBeInTheDocument();
  });
});

describe('Borrador de venta: emitir', () => {
  it('confirmación: irreversible, resumen y asiento que se contabilizará', async () => {
    const { dialog, view } = await openIssueDialog();
    expect(within(dialog).getByText(/Emitir no se puede deshacer/)).toBeInTheDocument();
    expect(
      within(dialog).getByText('Construcciones Malabo SA', { selector: 'dd *' }),
    ).toBeInTheDocument();
    expect(within(dialog).getByText('17/12/2026')).toBeInTheDocument();
    expect(
      within(dialog).getByText('Hoy: el borrador no tiene fecha de emisión.'),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByText(/El siguiente número correlativo, sin huecos/),
    ).toBeInTheDocument();
    const table = within(dialog).getByRole('table');
    expect(within(table).getByText('411')).toBeInTheDocument();
    expect(within(table).getByText('706')).toBeInTheDocument();
    expect(within(table).getAllByText('150.000').length).toBeGreaterThanOrEqual(2);
    expect(within(dialog).getByText('Debe y Haber cuadran.')).toBeInTheDocument();
    expect(within(dialog).getByText(/Diario VE, con la fecha de emisión/)).toBeInTheDocument();
    // Al abrir vuelve a leer la factura; todavía no se ha emitido nada.
    expect(calls(view.requests, 'GET', `${BASE}501/`).length).toBeGreaterThanOrEqual(2);
    expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(0);
  });

  it('«Volver sin emitir» cierra sin enviar nada', async () => {
    const { user, dialog, view } = await openIssueDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Volver sin emitir' }));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: DIALOG })).toBeNull());
    expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(0);
  });

  it('emite con la versión y clave, muestra el número y los avisos y refresca', async () => {
    const { user, dialog, view } = await openIssueDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Emitir factura' }));
    const panel = await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
    expect(
      within(panel).getByText('Factura emitida con el número FV-2026-000003.'),
    ).toBeInTheDocument();
    // Avisos: el del IVA siempre primero; luego la fecha de entrega que falta.
    const items = within(panel)
      .getByText('Avisos (no impiden guardar ni emitir):')
      .parentElement?.querySelectorAll('li');
    expect([...(items ?? [])].map((li) => li.textContent)).toEqual([
      expect.stringMatching(/^Esta factura no incluye el IVA/),
      expect.stringMatching(/^La factura no indica la fecha de entrega/),
    ]);
    expect(within(panel).queryByRole('alert')).toBeNull();
    const [post] = calls(view.requests, 'POST', ISSUE);
    expect(defined(post).body).toBe('{"expected_version":3}');
    expect(defined(post).headers['idempotency-key']).toMatch(/.+/);
    expect(within(panel).getByRole('link', { name: 'VE-2026-000003' })).toBeInTheDocument();
    expect(within(panel).queryByRole('button', { name: /Editar|Emitir|Borrar/ })).toBeNull();
    // La lista se refresca: la fila ya muestra el número.
    expect(await screen.findByRole('link', { name: 'FV-2026-000003' })).toBeInTheDocument();
  });

  it('cliente sin NIF y entrega tardía: avisos traducidos con los datos de la factura', async () => {
    const world = salesWorld({
      invoices: [
        issuedSale(),
        draftSale({
          customer_tax_id: '',
          delivery_date: '2026-11-20',
          delivery_notice: {
            code: 'late_invoice',
            message: 'servidor',
            days: 27,
            max_days: 15,
          },
        }),
        lateSale(),
      ],
    });
    const { user, dialog } = await openIssueDialog(world);
    await user.click(within(dialog).getByRole('button', { name: 'Emitir factura' }));
    const panel = await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
    expect(
      within(panel).getByText(
        /^El cliente Construcciones Malabo SA es una persona jurídica sin NIF\./,
      ),
    ).toBeInTheDocument();
    expect(
      within(panel).getByText(
        /^Entre la entrega \(20\/11\/2026\) y la fecha de la factura han pasado 27 días, más de los 15/,
      ),
    ).toBeInTheDocument();
  });

  it('doble clic: una sola emisión', async () => {
    const gate = deferred();
    const world = salesWorld();
    const routes = world.sales.routes();
    const { user, dialog, view } = await openIssueDialog(world, '1', {
      '/invoicing/invoices/501/issue/': () => gate.promise as unknown as Response,
    });
    const button = within(dialog).getByRole('button', { name: 'Emitir factura' });
    await user.dblClick(button);
    await user.click(button);
    expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(1);
    expect(within(dialog).getByRole('button', { name: 'Emitiendo…' })).toBeDisabled();
    await act(async () => {
      const request = defined(calls(view.requests, 'POST', ISSUE)[0]);
      gate.resolve(defined(routes['/invoicing/invoices/*/issue/'])(request));
      await gate.promise;
    });
    await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
    expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(1);
  });

  it.each([409, 429])(
    'un %i no pierde nada: el reintento usa la misma clave y emite una sola vez',
    async (status) => {
      const world = salesWorld();
      const routes = world.sales.routes();
      let fail = true;
      const { user, dialog, view } = await openIssueDialog(world, '1', {
        '/invoicing/invoices/501/issue/': (r: RecordedRequest) => {
          if (fail) {
            fail = false;
            return json({ detail: 'Ocupado, reinténtalo.' }, status);
          }
          return defined(routes['/invoicing/invoices/*/issue/'])(r);
        },
      });
      await user.click(within(dialog).getByRole('button', { name: 'Emitir factura' }));
      expect(
        await within(dialog).findByText(/No ha llegado una respuesta clara del servidor/),
      ).toBeInTheDocument();
      await user.click(within(dialog).getByRole('button', { name: 'Emitir factura' }));
      await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
      const posts = calls(view.requests, 'POST', ISSUE);
      expect(posts).toHaveLength(2);
      expect(defined(posts[1]).headers['idempotency-key']).toBe(
        defined(posts[0]).headers['idempotency-key'],
      );
    },
  );

  it('repetir la misma clave tras emitir devuelve la misma emisión (no numera dos veces)', async () => {
    const world = salesWorld();
    const routes = world.sales.routes();
    const { user, dialog, view } = await openIssueDialog(world);
    await user.click(within(dialog).getByRole('button', { name: 'Emitir factura' }));
    await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
    const [post] = calls(view.requests, 'POST', ISSUE);
    const again = defined(routes['/invoicing/invoices/*/issue/'])(defined(post));
    await waitFor(() => expect(world.sales.idempotency.size).toBe(1));
    const repeated = defined(routes['/invoicing/invoices/*/issue/'])(defined(post));
    expect(again.status).toBe(200);
    expect(((await repeated.json()) as { number: string }).number).toBe('FV-2026-000003');
    expect(world.sales.invoices.get('1')?.filter((i) => i.status === 'issued')).toHaveLength(3);
  });

  it('un 400 del servidor (fecha futura): se muestra el motivo y la clave se renueva', async () => {
    const world = salesWorld();
    const routes = world.sales.routes();
    let fail = true;
    const { user, dialog, view } = await openIssueDialog(world, '1', {
      '/invoicing/invoices/501/issue/': (r: RecordedRequest) => {
        if (fail) {
          fail = false;
          return json(
            {
              detail: 'La fecha de emisión (2026-12-20) no puede ser posterior a hoy (2026-12-17).',
              code: 'future_date',
              field: 'issue_date',
            },
            400,
          );
        }
        return defined(routes['/invoicing/invoices/*/issue/'])(r);
      },
    });
    await user.click(within(dialog).getByRole('button', { name: 'Emitir factura' }));
    expect(await within(dialog).findByText(/no puede ser posterior a hoy/)).toBeInTheDocument();
    expect(within(dialog).queryByText(/No ha llegado una respuesta clara/)).toBeNull();
    await user.click(within(dialog).getByRole('button', { name: 'Emitir factura' }));
    await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
    const posts = calls(view.requests, 'POST', ISSUE);
    expect(posts).toHaveLength(2);
    expect(defined(posts[1]).headers['idempotency-key']).not.toBe(
      defined(posts[0]).headers['idempotency-key'],
    );
  });

  it('sin configuración de facturación: aviso en el panel y no deja emitir', async () => {
    const world = salesWorld({ settings: emptyInvoicingSettings() });
    const { dialog, panel, view } = await openIssueDialog(world);
    expect(within(panel).getByText(/Falta la configuración de facturación/)).toBeInTheDocument();
    expect(
      within(dialog).getByText(/No se puede emitir: falta la configuración de facturación/),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Emitir factura' })).toBeDisabled();
    expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(0);
  });

  it('si otro usuario ya la emitió, el diálogo lo dice y no deja emitir', async () => {
    const world = salesWorld();
    const user = userEvent.setup();
    renderSales(world, '/sales-invoices?invoice=501');
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    const button = await within(panel).findByRole('button', { name: 'Emitir factura' });
    const invoice = defined(world.sales.invoices.get('1')?.find((i) => i.id === 501));
    Object.assign(invoice, issuedSale({ id: 501, number: 'FV-2026-000009' }));
    await user.click(button);
    const dialog = await screen.findByRole('dialog', { name: DIALOG });
    expect(
      await within(dialog).findByText(/Esta factura ya está emitida con el número FV-2026-000009/),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Emitir factura' })).toBeDisabled();
  });

  it('en francés', async () => {
    await i18n.changeLanguage('fr');
    const user = userEvent.setup();
    renderSales(salesWorld(), '/sales-invoices?invoice=501');
    const panel = await screen.findByRole('dialog', { name: 'Brouillon de facture de vente' });
    await user.click(await within(panel).findByRole('button', { name: 'Émettre la facture' }));
    const dialog = await screen.findByRole('dialog', { name: 'Émettre la facture de vente' });
    expect(within(dialog).getByText(/L’émission est irréversible/)).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Revenir sans émettre' })).toBeVisible();
  });
});

describe('Borrador de venta: borrar', () => {
  it('pide confirmación, borra con DELETE y cierra el panel', async () => {
    const user = userEvent.setup();
    const world = salesWorld();
    const view = renderSales(world, '/sales-invoices?invoice=501');
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    await user.click(await within(panel).findByRole('button', { name: 'Borrar borrador' }));
    const dialog = await screen.findByRole('dialog', { name: 'Borrar el borrador' });
    expect(
      within(dialog).getByText(/borrador n\.º 501 de Construcciones Malabo SA/),
    ).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Borrar borrador' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(calls(view.requests, 'DELETE', `${BASE}501/`)).toHaveLength(1);
    expect(world.sales.invoices.get('1')?.some((i) => i.id === 501)).toBe(false);
    await waitFor(() =>
      expect(screen.queryByRole('link', { name: 'Borrador n.º 501' })).toBeNull(),
    );
  });

  it('«Volver sin borrar» no envía nada', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices?invoice=501');
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    await user.click(await within(panel).findByRole('button', { name: 'Borrar borrador' }));
    const dialog = await screen.findByRole('dialog', { name: 'Borrar el borrador' });
    await user.click(within(dialog).getByRole('button', { name: 'Volver sin borrar' }));
    expect(screen.getByRole('dialog', { name: DRAFT })).toBeInTheDocument();
    expect(calls(view.requests, 'DELETE', `${BASE}501/`)).toHaveLength(0);
  });
});

describe('Borrador de venta con fecha en un periodo cerrado (4a-bis)', () => {
  const closedUntilNovember = Array.from({ length: 11 }, () => 'closed' as const);

  it('muestra las dos fechas y emite con la fecha de hoy confirmada', async () => {
    const world = salesWorld({ invoices: [draftSale({ issue_date: '2026-01-15' })] });
    world.accounting.fiscalYears.set('1', [
      fiscalYear(1, '2026-01-01', '2026-12-31', closedUntilNovember),
    ]);
    const { user, view, dialog } = await openIssueDialog(world);
    const scope = within(dialog);
    expect(await scope.findByText(/Periodo cerrado/)).toBeInTheDocument();
    expect(scope.getByText(/15\/01\/2026/)).toBeInTheDocument();
    expect(scope.getAllByText('17/12/2026').length).toBeGreaterThan(0);
    await user.click(scope.getByRole('button', { name: 'Emitir factura' }));
    await waitFor(() => expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(1));
    expect(defined(calls(view.requests, 'POST', ISSUE)[0]).body).toBe(
      '{"confirmed_issue_date":"2026-12-17","expected_version":3}',
    );
  });

  it('sin periodo abierto en el mismo ejercicio, no deja emitir', async () => {
    const world = salesWorld({ invoices: [draftSale({ issue_date: '2026-01-15' })] });
    world.accounting.fiscalYears.set('1', [
      fiscalYear(1, '2026-01-01', '2026-12-31', [...closedUntilNovember, 'locked']),
    ]);
    const { view, dialog } = await openIssueDialog(world);
    const scope = within(dialog);
    expect(await scope.findByText(/hoy no hay un periodo abierto/)).toBeInTheDocument();
    expect(scope.getByRole('button', { name: 'Emitir factura' })).toBeDisabled();
    expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(0);
  });

  it('con la fecha en un periodo abierto, no envía confirmación', async () => {
    const world = salesWorld({ invoices: [draftSale({ issue_date: '2026-12-10' })] });
    world.accounting.fiscalYears.set('1', [
      fiscalYear(1, '2026-01-01', '2026-12-31', closedUntilNovember),
    ]);
    const { user, view, dialog } = await openIssueDialog(world);
    const scope = within(dialog);
    await waitFor(() =>
      expect(scope.getByRole('button', { name: 'Emitir factura' })).toBeEnabled(),
    );
    expect(scope.queryByText(/Periodo cerrado/)).toBeNull();
    await user.click(scope.getByRole('button', { name: 'Emitir factura' }));
    await waitFor(() => expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(1));
    expect(defined(calls(view.requests, 'POST', ISSUE)[0]).body).toBe('{"expected_version":3}');
  });
});
