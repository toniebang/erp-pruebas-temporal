/**
 * Ataques ligeros al control de concurrencia optimista de los borradores en la interfaz
 * (completan `sales/salesVersion.test.tsx` y `purchases/purchaseVersion.test.tsx`):
 *
 * - con el aviso de versión a la vista, «Guardar borrador» está desactivado y ni el
 *   doble clic ni Ctrl+S envían otra edición (repetiría el mismo 409);
 * - un 409 que no es de versión no muestra el aviso de versión ni bloquea el guardado;
 *   un 409 de versión con `current_version` raro sigue siendo de versión;
 * - una respuesta con `version` inválida no se acepta como guardado limpio ni deja
 *   editar con una versión inventada;
 * - «Recargar» que falla lo dice y se puede volver a pulsar; un doble clic no pide dos
 *   recargas.
 */
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { defined, json, type RecordedRequest } from '../test/fakeApi';
import { type PurchasesWorld, purchasesWorld, renderPurchases } from '../test/purchaseFixtures';
import { renderSales, type SalesWorld, salesWorld } from '../test/salesFixtures';

const SALES = '/api/invoicing/invoices/';
const SALE_EDIT = `${SALES}501/edit/`;
const PURCHASES = '/api/invoicing/purchase-invoices/';
const PURCHASE_EDIT = `${PURCHASES}501/edit/`;
const CONFLICT = 'Otra persona ha modificado este borrador mientras lo tenías abierto.';
const RELOAD_ERROR = /No se ha podido recargar/;
const SAVE = 'Guardar borrador';

type Handler = (request: RecordedRequest) => Response | Promise<Response>;

const calls = (requests: RecordedRequest[], method: string, path: string) =>
  requests.filter((r) => r.method === method && r.url.split('?')[0] === path);
const bodyOf = (request: RecordedRequest | undefined) =>
  JSON.parse(defined(defined(request).body)) as Record<string, unknown>;

function otherPersonEditsSale(world: SalesWorld) {
  const draft = defined(world.sales.invoices.get('1')?.find((i) => i.id === 501));
  draft.version += 1;
  defined(draft.lines[0]).description = 'Cambiado por Luis';
}

function otherPersonEditsPurchase(world: PurchasesWorld) {
  const draft = defined(world.purchases.invoices.get('1')?.find((i) => i.id === 501));
  draft.version += 1;
  draft.notes = 'Cambiado por Luis';
}

/** Respuesta del manejador original con el JSON retocado por `patch`. */
function patched(original: Handler, patch: (data: Record<string, unknown>) => void): Handler {
  return async (request) => {
    const response = await original(request);
    const data = (await response.json()) as Record<string, unknown>;
    patch(data);
    return json(data, response.status);
  };
}

/** GET del detalle que falla por red mientras `state.fail` sea true. */
function flakyDetail(original: Handler, state: { fail: boolean }): Handler {
  return (request) => {
    if (request.method === 'GET' && state.fail) throw new TypeError('Failed to fetch');
    return original(request);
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

async function saleConflict(extra: Record<string, Handler> = {}, world = salesWorld()) {
  const user = userEvent.setup();
  const view = renderSales(world, '/sales-invoices/501/edit', '1', extra);
  await screen.findByRole('heading', { level: 1, name: /Editar borrador/ });
  otherPersonEditsSale(world);
  await user.type(screen.getByLabelText('Fecha de entrega'), '15/12/2026');
  await user.click(screen.getByRole('button', { name: SAVE }));
  const alert = await screen.findByText(CONFLICT);
  const notice = defined(alert.closest<HTMLElement>('[role="alert"]'));
  return { user, world, view, notice };
}

async function purchaseConflict(extra: Record<string, Handler> = {}, world = purchasesWorld()) {
  const user = userEvent.setup();
  const view = renderPurchases(world, '/purchase-invoices/501/edit', '1', extra);
  const date = await screen.findByLabelText('Fecha de registro');
  otherPersonEditsPurchase(world);
  await user.type(date, '09/12/2026');
  await user.click(screen.getByRole('button', { name: SAVE }));
  const alert = await screen.findByText(CONFLICT);
  const notice = defined(alert.closest<HTMLElement>('[role="alert"]'));
  return { user, world, view, notice };
}

describe('Aviso de versión a la vista: no se puede volver a guardar', () => {
  it('venta: «Guardar» desactivado; doble clic y Ctrl+S no envían otra edición', async () => {
    const { user, view, notice } = await saleConflict();
    const save = screen.getByRole('button', { name: SAVE });
    expect(save).toBeDisabled();
    await user.dblClick(save);
    fireEvent.keyDown(window, { key: 's', ctrlKey: true });
    fireEvent.keyDown(window, { key: 's', ctrlKey: true });
    // Ctrl+S desde un campo, tras seguir escribiendo.
    await user.type(screen.getByLabelText('Fecha de entrega'), '{Backspace}7');
    fireEvent.keyDown(screen.getByLabelText('Fecha de entrega'), { key: 's', ctrlKey: true });
    fireEvent.submit(defined(save.closest('form')));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(calls(view.requests, 'POST', SALE_EDIT)).toHaveLength(1);
    expect(screen.getByRole('button', { name: SAVE })).toBeDisabled();
    expect(within(notice).getByRole('button', { name: 'Recargar' })).toBeEnabled();
  });

  it('venta: tras «Recargar», «Guardar» y Ctrl+S vuelven a funcionar con la versión nueva', async () => {
    const { user, view, notice } = await saleConflict();
    await user.click(within(notice).getByRole('button', { name: 'Recargar' }));
    await waitFor(() => expect(screen.queryByText(CONFLICT)).toBeNull());
    expect(screen.getByRole('button', { name: SAVE })).toBeEnabled();
    await user.type(screen.getByLabelText('Fecha de entrega'), '15/12/2026');
    fireEvent.keyDown(window, { key: 's', ctrlKey: true });
    await waitFor(() => expect(calls(view.requests, 'POST', SALE_EDIT)).toHaveLength(2));
    expect(bodyOf(calls(view.requests, 'POST', SALE_EDIT)[1])['expected_version']).toBe(4);
  });

  it('compra: «Guardar» desactivado; doble clic y Ctrl+S no envían otra edición', async () => {
    const { user, view } = await purchaseConflict();
    const save = screen.getByRole('button', { name: SAVE });
    expect(save).toBeDisabled();
    await user.dblClick(save);
    fireEvent.keyDown(window, { key: 's', ctrlKey: true });
    fireEvent.keyDown(screen.getByLabelText('Fecha de registro'), { key: 's', ctrlKey: true });
    fireEvent.submit(defined(save.closest('form')));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(calls(view.requests, 'POST', PURCHASE_EDIT)).toHaveLength(1);
    expect(screen.getByRole('button', { name: SAVE })).toBeDisabled();
  });
});

describe('409 de versión frente a otros 409', () => {
  it('venta: un 409 sin código de versión no muestra el aviso ni bloquea «Guardar»', async () => {
    const user = userEvent.setup();
    const world = salesWorld();
    const view = renderSales(world, '/sales-invoices/501/edit', '1', {
      '/invoicing/invoices/501/edit/': () =>
        json({ detail: 'Hay otra petición con la misma clave en curso.', code: 'conflict' }, 409),
    });
    await screen.findByRole('heading', { level: 1, name: /Editar borrador/ });
    await user.type(screen.getByLabelText('Fecha de entrega'), '15/12/2026');
    await user.click(screen.getByRole('button', { name: SAVE }));
    expect(await screen.findByText(/No ha llegado una respuesta clara/)).toBeInTheDocument();
    expect(screen.queryByText(CONFLICT)).toBeNull();
    expect(screen.getByRole('button', { name: SAVE })).toBeEnabled();
    fireEvent.keyDown(window, { key: 's', ctrlKey: true });
    await waitFor(() => expect(calls(view.requests, 'POST', SALE_EDIT)).toHaveLength(2));
  });

  it('compra: un 409 con otro código no es el aviso de versión', async () => {
    const user = userEvent.setup();
    const world = purchasesWorld();
    renderPurchases(world, '/purchase-invoices/501/edit', '1', {
      '/invoicing/purchase-invoices/501/edit/': () =>
        json({ detail: 'Conflicto en la base de datos.', code: 'version_conflicts' }, 409),
    });
    await user.type(await screen.findByLabelText('Fecha de registro'), '09/12/2026');
    await user.click(screen.getByRole('button', { name: SAVE }));
    expect(await screen.findByText('No se ha podido guardar el borrador.')).toBeInTheDocument();
    expect(screen.queryByText(CONFLICT)).toBeNull();
    expect(screen.getByRole('button', { name: SAVE })).toBeEnabled();
  });

  it('un `version_conflict` con status 400 no es el aviso de versión', async () => {
    const user = userEvent.setup();
    const world = salesWorld();
    renderSales(world, '/sales-invoices/501/edit', '1', {
      '/invoicing/invoices/501/edit/': () =>
        json({ detail: 'Datos no válidos.', code: 'version_conflict', current_version: 9 }, 400),
    });
    await screen.findByRole('heading', { level: 1, name: /Editar borrador/ });
    await user.type(screen.getByLabelText('Fecha de entrega'), '15/12/2026');
    await user.click(screen.getByRole('button', { name: SAVE }));
    expect(await screen.findByText(/No se ha podido guardar/)).toBeInTheDocument();
    expect(screen.queryByText(CONFLICT)).toBeNull();
    expect(screen.getByRole('button', { name: SAVE })).toBeEnabled();
  });

  it.each([
    ['texto', '4'],
    ['ausente', undefined],
    ['cero', 0],
    ['enorme', 2 ** 53],
  ])('un 409 de versión con `current_version` %s sigue siendo de versión', async (_n, value) => {
    const body: Record<string, unknown> = {
      detail: 'Cambiada.',
      code: 'version_conflict',
      field: 'expected_version',
    };
    if (value !== undefined) body['current_version'] = value;
    const { view } = await saleConflict({
      '/invoicing/invoices/501/edit/': () => json(body, 409),
    });
    expect(screen.getByRole('button', { name: SAVE })).toBeDisabled();
    expect(screen.queryByText(/No ha llegado una respuesta clara/)).toBeNull();
    expect(calls(view.requests, 'POST', SALE_EDIT)).toHaveLength(1);
  });
});

describe('Respuesta con `version` inválida', () => {
  it('venta: un guardado con versión inválida no se da por bueno ni deja pisar después', async () => {
    const user = userEvent.setup();
    const world = salesWorld();
    const routes = world.sales.routes();
    const edit = defined(routes['/invoicing/invoices/*/edit/']);
    const view = renderSales(world, '/sales-invoices/501/edit', '1', {
      '/invoicing/invoices/501/edit/': patched(edit, (data) => {
        data['version'] = '4';
      }),
    });
    await screen.findByRole('heading', { level: 1, name: /Editar borrador/ });
    await user.type(screen.getByLabelText('Fecha de entrega'), '15/12/2026');
    await user.click(screen.getByRole('button', { name: SAVE }));
    expect(await screen.findByText(/No se ha podido guardar/)).toBeInTheDocument();
    // No se navega al panel como si todo hubiera ido bien.
    expect(screen.queryByRole('dialog', { name: 'Borrador de factura de venta' })).toBeNull();
    expect(screen.getByRole('heading', { level: 1, name: /Editar borrador/ })).toBeInTheDocument();
    // El servidor sí guardó (versión 4): volver a guardar con la versión abierta (3) da
    // el aviso de versión, nunca pisa.
    await user.click(screen.getByRole('button', { name: SAVE }));
    expect(await screen.findByText(CONFLICT)).toBeInTheDocument();
    const posts = calls(view.requests, 'POST', SALE_EDIT);
    expect(posts.map((p) => bodyOf(p)['expected_version'])).toEqual([3, 3]);
    expect(world.sales.invoices.get('1')?.find((i) => i.id === 501)?.version).toBe(4);
  });

  it.each([
    ['cero', 0],
    ['texto', '3'],
    ['decimal', 3.5],
    ['null', null],
  ])('venta: un detalle con versión %s no abre el formulario de edición', async (_n, value) => {
    const world = salesWorld();
    const routes = world.sales.routes();
    const detail = defined(routes['/invoicing/invoices/*/']);
    const view = renderSales(world, '/sales-invoices/501/edit', '1', {
      '/invoicing/invoices/501/': patched(detail, (data) => {
        data['version'] = value;
      }),
    });
    await waitFor(() =>
      expect(calls(view.requests, 'GET', `${SALES}501/`).length).toBeGreaterThan(0),
    );
    await screen.findByRole('alert');
    expect(screen.queryByRole('button', { name: SAVE })).toBeNull();
    expect(calls(view.requests, 'POST', SALE_EDIT)).toHaveLength(0);
  });

  it('venta: «Recargar» que trae una versión inválida no deja guardar con ella', async () => {
    const world = salesWorld();
    const routes = world.sales.routes();
    const detail = defined(routes['/invoicing/invoices/*/']);
    const state = { broken: false };
    const { user, view, notice } = await saleConflict(
      {
        '/invoicing/invoices/501/': patched(detail, (data) => {
          if (state.broken) data['version'] = -1;
        }),
      },
      world,
    );
    state.broken = true;
    await user.click(within(notice).getByRole('button', { name: 'Recargar' }));
    await waitFor(() => expect(screen.queryByText(CONFLICT)).toBeNull());
    // El formulario con la versión vieja desaparece: no queda nada que enviar.
    expect(screen.queryByRole('button', { name: SAVE })).toBeNull();
    expect(calls(view.requests, 'POST', SALE_EDIT)).toHaveLength(1);
  });
});

describe('«Recargar» que falla', () => {
  it('venta: lo dice, mantiene el aviso y «Guardar» bloqueado; al repetir, recarga', async () => {
    const world = salesWorld();
    const routes = world.sales.routes();
    const state = { fail: false };
    const { user, view, notice } = await saleConflict(
      {
        '/invoicing/invoices/501/': flakyDetail(defined(routes['/invoicing/invoices/*/']), state),
      },
      world,
    );
    state.fail = true;
    await user.click(within(notice).getByRole('button', { name: 'Recargar' }));
    expect(await screen.findByText(RELOAD_ERROR)).toBeInTheDocument();
    expect(screen.getByText(CONFLICT)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: SAVE })).toBeDisabled();
    expect(screen.getByLabelText('Fecha de entrega')).toHaveValue('15/12/2026');
    // Vuelve a fallar: sigue avisando, sin enviar nada.
    await user.click(screen.getByRole('button', { name: 'Recargar' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Recargar' })).toBeEnabled());
    expect(screen.getByText(RELOAD_ERROR)).toBeInTheDocument();
    state.fail = false;
    await user.click(screen.getByRole('button', { name: 'Recargar' }));
    await waitFor(() =>
      expect(screen.getByLabelText('Descripción de la línea 1')).toHaveValue('Cambiado por Luis'),
    );
    expect(screen.queryByText(CONFLICT)).toBeNull();
    expect(screen.queryByText(RELOAD_ERROR)).toBeNull();
    expect(screen.getByRole('button', { name: SAVE })).toBeEnabled();
    expect(calls(view.requests, 'POST', SALE_EDIT)).toHaveLength(1);
  });

  it('compra: lo dice y al repetir recarga la versión actual', async () => {
    const world = purchasesWorld();
    const routes = world.purchases.routes();
    const state = { fail: false };
    const { user, view, notice } = await purchaseConflict(
      {
        '/invoicing/purchase-invoices/501/': flakyDetail(
          defined(routes['/invoicing/purchase-invoices/*/']),
          state,
        ),
      },
      world,
    );
    state.fail = true;
    await user.click(within(notice).getByRole('button', { name: 'Recargar' }));
    expect(await screen.findByText(RELOAD_ERROR)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: SAVE })).toBeDisabled();
    state.fail = false;
    await user.click(screen.getByRole('button', { name: 'Recargar' }));
    await waitFor(() =>
      expect(screen.getByLabelText('Observaciones internas')).toHaveValue('Cambiado por Luis'),
    );
    expect(screen.queryByText(RELOAD_ERROR)).toBeNull();
    expect(screen.getByRole('button', { name: SAVE })).toBeEnabled();
    expect(calls(view.requests, 'POST', PURCHASE_EDIT)).toHaveLength(1);
  });

  it('venta: doble clic en «Recargar» pide una sola recarga', async () => {
    const { user, view, notice } = await saleConflict();
    const before = calls(view.requests, 'GET', `${SALES}501/`).length;
    await user.dblClick(within(notice).getByRole('button', { name: 'Recargar' }));
    await waitFor(() => expect(screen.queryByText(CONFLICT)).toBeNull());
    expect(calls(view.requests, 'GET', `${SALES}501/`).length - before).toBe(1);
  });
});
