/**
 * Concurrencia optimista del borrador de compra: editar, registrar y borrar envían la
 * versión que el usuario tiene a la vista (`expected_version`); si otra persona cambió el
 * borrador entretanto, el 409 `version_conflict` se avisa, dice que no se ha hecho nada,
 * no se reintenta solo y «Recargar» trae la versión actual. La `Idempotency-Key` del
 * registro va ligada a la versión (otra versión, otra clave).
 */
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { fiscalYear } from '../test/fakeAccounting';
import { defined, type RecordedRequest } from '../test/fakeApi';
import { type PurchasesWorld, purchasesWorld, renderPurchases } from '../test/purchaseFixtures';

const BASE = '/api/invoicing/purchase-invoices/';
const EDIT = `${BASE}501/edit/`;
const REGISTER = `${BASE}501/register/`;
const CONFLICT = 'Otra persona ha modificado este borrador mientras lo tenías abierto.';

const calls = (requests: RecordedRequest[], method: string, path: string) =>
  requests.filter((r) => r.method === method && r.url.split('?')[0] === path);
const bodyOf = (request: RecordedRequest | undefined) =>
  JSON.parse(defined(defined(request).body)) as Record<string, unknown>;

/** Otra persona cambia el borrador 501 de Alfa: nuevas observaciones y versión 3. */
function otherPersonEdits(world: PurchasesWorld) {
  const draft = defined(world.purchases.invoices.get('1')?.find((i) => i.id === 501));
  draft.version += 1;
  draft.notes = 'Cambiado por Luis';
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-11T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Borrador de compra: edición con otra persona a la vez', () => {
  it('409: avisa, conserva lo escrito; «Recargar» trae la versión actual y la envía', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld();
    const view = renderPurchases(world, '/purchase-invoices/501/edit');
    const date = await screen.findByLabelText('Fecha de registro');
    otherPersonEdits(world);
    await user.type(date, '09/12/2026');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    const alert = await screen.findByText(CONFLICT);
    const notice = defined(alert.closest<HTMLElement>('[role="alert"]'));
    expect(within(notice).getByText(/Tus cambios no se han guardado/)).toBeInTheDocument();
    expect(screen.getByLabelText('Fecha de registro')).toHaveValue('09/12/2026');
    expect(calls(view.requests, 'POST', EDIT)).toHaveLength(1);
    expect(bodyOf(calls(view.requests, 'POST', EDIT)[0])).toEqual({
      expected_version: 2,
      registration_date: '2026-12-09',
    });

    await user.click(within(notice).getByRole('button', { name: 'Recargar' }));
    await waitFor(() =>
      expect(screen.getByLabelText('Observaciones internas')).toHaveValue('Cambiado por Luis'),
    );
    expect(screen.queryByText(CONFLICT)).toBeNull();
    await user.type(screen.getByLabelText('Fecha de registro'), '09/12/2026');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await screen.findByText('Borrador guardado.');
    const posts = calls(view.requests, 'POST', EDIT);
    expect(posts).toHaveLength(2);
    expect(bodyOf(posts[1])).toEqual({ expected_version: 3, registration_date: '2026-12-09' });
  });
});

it('confirma la fecha contable distinta de la fecha del proveedor antes de registrar', async () => {
  const user = userEvent.setup();
  const world = purchasesWorld();
  world.accounting.fiscalYears.set('1', [
    fiscalYear(1, '2026-01-01', '2026-12-31', ['closed', 'closed']),
  ]);
  const draft = defined(world.purchases.invoices.get('1')?.find((i) => i.id === 501));
  draft.supplier_invoice_date = '2026-01-15';
  const view = renderPurchases(world, '/purchase-invoices/501');
  await user.click(await screen.findByRole('button', { name: 'Registrar factura' }));
  const dialog = within(
    await screen.findByRole('dialog', { name: 'Registrar la factura de compra' }),
  );
  await dialog.findByText('01/03/2026');
  expect(dialog.getByText(/15\/01\/2026/)).toBeInTheDocument();
  expect(calls(view.requests, 'POST', REGISTER)).toHaveLength(0);
  await user.click(dialog.getByRole('button', { name: 'Registrar factura' }));
  await waitFor(() => expect(calls(view.requests, 'POST', REGISTER)).toHaveLength(1));
  expect(bodyOf(calls(view.requests, 'POST', REGISTER)[0])).toMatchObject({
    confirmed_posting_date: '2026-03-01',
  });
});

describe('Borrador de compra: registrar con otra persona a la vez', () => {
  it('409: no registra ni reintenta; tras «Recargar», otra versión y otra clave', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld();
    const view = renderPurchases(world, '/purchase-invoices/501');
    await screen.findByRole('heading', { level: 2, name: 'Borrador de factura de compra' });
    await user.click(screen.getByRole('button', { name: 'Registrar factura' }));
    const dialog = await screen.findByRole('dialog', { name: 'Registrar la factura de compra' });
    await within(dialog).findByRole('table');
    otherPersonEdits(world);
    await user.click(within(dialog).getByRole('button', { name: 'Registrar factura' }));
    expect(await within(dialog).findByText(CONFLICT)).toBeInTheDocument();
    expect(within(dialog).getByText(/La factura no se ha registrado/)).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Registrar factura' })).toBeDisabled();
    expect(calls(view.requests, 'POST', REGISTER)).toHaveLength(1);

    await user.click(within(dialog).getByRole('button', { name: 'Recargar' }));
    await waitFor(() =>
      expect(within(dialog).getByRole('button', { name: 'Registrar factura' })).toBeEnabled(),
    );
    await user.click(within(dialog).getByRole('button', { name: 'Registrar factura' }));
    expect(
      await screen.findByText('Factura registrada con el número FC-2026-000002.'),
    ).toBeInTheDocument();
    const posts = calls(view.requests, 'POST', REGISTER);
    expect(posts.map(bodyOf)).toEqual([
      { expected_version: 2, expected_total: '150000' },
      { expected_version: 3, expected_total: '150000' },
    ]);
    expect(defined(posts[1]).headers['idempotency-key']).not.toBe(
      defined(posts[0]).headers['idempotency-key'],
    );
  });
});

describe('Borrador de compra: borrar', () => {
  it('envía la versión que se ve; con 409 no borra y lo explica', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld();
    const view = renderPurchases(world, '/purchase-invoices/501');
    await user.click(await screen.findByRole('button', { name: 'Borrar borrador' }));
    const dialog = await screen.findByRole('dialog', { name: 'Borrar el borrador' });
    otherPersonEdits(world);
    await user.click(within(dialog).getByRole('button', { name: 'Borrar borrador' }));
    expect(await within(dialog).findByText(CONFLICT)).toBeInTheDocument();
    expect(within(dialog).getByText(/El borrador no se ha borrado/)).toBeInTheDocument();
    expect(world.purchases.invoices.get('1')?.some((i) => i.id === 501)).toBe(true);
    expect(calls(view.requests, 'DELETE', `${BASE}501/`).map(bodyOf)).toEqual([
      { expected_version: 2 },
    ]);
  });
});
