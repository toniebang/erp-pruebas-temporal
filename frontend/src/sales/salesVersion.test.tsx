/**
 * Concurrencia optimista del borrador de venta: editar, emitir y borrar envían la versión
 * que el usuario tiene a la vista (`expected_version`); si otra persona cambió el borrador
 * entretanto, el 409 `version_conflict` se avisa sin tecnicismos, dice que no se ha hecho
 * nada, no se reintenta solo y «Recargar» trae la versión actual. La `Idempotency-Key` de
 * la emisión va ligada a la versión: un reintento tras un fallo de red repite clave y
 * cuerpo; otra versión, otra clave. Tras guardar, la caché lleva la versión nueva.
 */
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { defined, json, type RecordedRequest } from '../test/fakeApi';
import { renderSales, type SalesWorld, salesWorld } from '../test/salesFixtures';

const BASE = '/api/invoicing/invoices/';
const EDIT = `${BASE}501/edit/`;
const ISSUE = `${BASE}501/issue/`;
const DRAFT = 'Borrador de factura de venta';
const DIALOG = 'Emitir la factura de venta';
const CONFLICT = 'Otra persona ha modificado este borrador mientras lo tenías abierto.';

const calls = (requests: RecordedRequest[], method: string, path: string) =>
  requests.filter((r) => r.method === method && r.url.split('?')[0] === path);
const bodyOf = (request: RecordedRequest | undefined) =>
  JSON.parse(defined(defined(request).body)) as Record<string, unknown>;

/** Otra persona cambia el borrador 501 de Alfa: nueva descripción y versión 4. */
function otherPersonEdits(world: SalesWorld) {
  const draft = defined(world.sales.invoices.get('1')?.find((i) => i.id === 501));
  draft.version += 1;
  defined(draft.lines[0]).description = 'Cambiado por Luis';
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-17T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Borrador de venta: edición con otra persona a la vez', () => {
  it('identifica a quien edita, bloquea el formulario y permite reintentar al salir', async () => {
    const user = userEvent.setup();
    let busy = true;
    const view = renderSales(salesWorld(), '/sales-invoices/501/edit', '1', {
      '/invoicing/invoices/501/edit-lock/': () =>
        busy
          ? json({ code: 'invoice_locked', editor: 'Ana Test', own: false }, 409)
          : json({ ttl: 120 }),
    });
    expect(await screen.findByText(/Ana Test tiene abierto/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Guardar borrador' })).toBeNull();
    await user.keyboard('{Control>}s{/Control}');
    expect(calls(view.requests, 'POST', EDIT)).toHaveLength(0);
    busy = false;
    await user.click(screen.getByRole('button', { name: 'Volver a intentar' }));
    expect(await screen.findByLabelText('Fecha de entrega')).toBeVisible();
    view.unmount();
    await waitFor(() =>
      expect(
        bodyOf(calls(view.requests, 'POST', BASE + '501/edit-lock/').at(-1))['operation'],
      ).toBe('release'),
    );
  });

  it('409: avisa de que no se guardó, conserva lo escrito y no reintenta', async () => {
    const user = userEvent.setup();
    const world = salesWorld();
    const view = renderSales(world, '/sales-invoices/501/edit');
    await screen.findByRole('heading', { level: 1, name: /Editar borrador/ });
    otherPersonEdits(world);
    await user.type(screen.getByLabelText('Fecha de entrega'), '15/12/2026');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    const alert = await screen.findByText(CONFLICT);
    const notice = defined(alert.closest<HTMLElement>('[role="alert"]'));
    expect(within(notice).getByText(/Tus cambios no se han guardado/)).toBeInTheDocument();
    expect(within(notice).getByRole('button', { name: 'Recargar' })).toBeEnabled();
    // Ni el aviso genérico de error ni el de «sin respuesta clara».
    expect(screen.queryByText(/No se ha podido guardar/)).toBeNull();
    expect(screen.queryByText(/No ha llegado una respuesta clara/)).toBeNull();
    // Lo escrito sigue ahí y nada se ha pisado en el servidor.
    expect(screen.getByLabelText('Fecha de entrega')).toHaveValue('15/12/2026');
    const posts = calls(view.requests, 'POST', EDIT);
    expect(posts).toHaveLength(1);
    expect(bodyOf(posts[0])).toEqual({ expected_version: 3, delivery_date: '2026-12-15' });
    const stored = world.sales.invoices.get('1')?.find((i) => i.id === 501);
    expect(stored?.delivery_date).toBeNull();
    expect(stored?.version).toBe(4);
  });

  it('«Recargar» trae la versión actual y el siguiente guardado la envía', async () => {
    const user = userEvent.setup();
    const world = salesWorld();
    const view = renderSales(world, '/sales-invoices/501/edit');
    await screen.findByRole('heading', { level: 1, name: /Editar borrador/ });
    otherPersonEdits(world);
    await user.type(screen.getByLabelText('Fecha de entrega'), '15/12/2026');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await screen.findByText(CONFLICT);
    await user.click(screen.getByRole('button', { name: 'Recargar' }));
    await waitFor(() =>
      expect(screen.getByLabelText('Descripción de la línea 1')).toHaveValue('Cambiado por Luis'),
    );
    expect(screen.queryByText(CONFLICT)).toBeNull();
    expect(screen.getByLabelText('Fecha de entrega')).toHaveValue('');
    await user.type(screen.getByLabelText('Fecha de entrega'), '15/12/2026');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await screen.findByRole('dialog', { name: DRAFT });
    const posts = calls(view.requests, 'POST', EDIT);
    expect(posts).toHaveLength(2);
    expect(bodyOf(posts[1])).toEqual({ expected_version: 4, delivery_date: '2026-12-15' });
    expect(world.sales.invoices.get('1')?.find((i) => i.id === 501)?.version).toBe(5);
  });

  it('la versión abierta no cambia aunque la consulta se refresque sola', async () => {
    const user = userEvent.setup();
    const world = salesWorld();
    const view = renderSales(world, '/sales-invoices/501/edit');
    await screen.findByRole('heading', { level: 1, name: /Editar borrador/ });
    otherPersonEdits(world);
    // Un refresco en segundo plano (p. ej. al volver a la pestaña) trae la versión 4.
    const before = calls(view.requests, 'GET', `${BASE}501/`).length;
    await view.services.queryClient.invalidateQueries();
    await waitFor(() =>
      expect(calls(view.requests, 'GET', `${BASE}501/`).length).toBeGreaterThan(before),
    );
    await user.type(screen.getByLabelText('Fecha de entrega'), '15/12/2026');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    await screen.findByText(CONFLICT);
    expect(bodyOf(calls(view.requests, 'POST', EDIT)[0])['expected_version']).toBe(3);
  });

  it('tras guardar, la emisión usa la versión nueva (la caché se actualiza)', async () => {
    const user = userEvent.setup();
    const world = salesWorld();
    const view = renderSales(world, '/sales-invoices/501/edit');
    await screen.findByRole('heading', { level: 1, name: /Editar borrador/ });
    await user.type(screen.getByLabelText('Fecha de entrega'), '15/12/2026');
    await user.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    await user.click(await within(panel).findByRole('button', { name: 'Emitir factura' }));
    const dialog = await screen.findByRole('dialog', { name: DIALOG });
    await within(dialog).findByRole('table');
    await user.click(within(dialog).getByRole('button', { name: 'Emitir factura' }));
    await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
    expect(bodyOf(calls(view.requests, 'POST', ISSUE)[0])).toEqual({ expected_version: 4 });
  });
});

async function openIssueDialog(world: SalesWorld, extra = {}) {
  const user = userEvent.setup();
  const view = renderSales(world, '/sales-invoices?invoice=501', '1', extra);
  const panel = await screen.findByRole('dialog', { name: DRAFT });
  await user.click(await within(panel).findByRole('button', { name: 'Emitir factura' }));
  const dialog = await screen.findByRole('dialog', { name: DIALOG });
  await within(dialog).findByRole('table');
  return { user, view, panel, dialog };
}

describe('Borrador de venta: emitir con otra persona a la vez', () => {
  it('409: avisa de que no se emitió, bloquea el botón y no reintenta', async () => {
    const world = salesWorld();
    const { user, view, dialog } = await openIssueDialog(world);
    otherPersonEdits(world);
    await user.click(within(dialog).getByRole('button', { name: 'Emitir factura' }));
    expect(await within(dialog).findByText(CONFLICT)).toBeInTheDocument();
    expect(within(dialog).getByText(/La factura no se ha emitido/)).toBeInTheDocument();
    expect(within(dialog).queryByText(/No ha llegado una respuesta clara/)).toBeNull();
    expect(within(dialog).getByRole('button', { name: 'Emitir factura' })).toBeDisabled();
    expect(calls(view.requests, 'POST', ISSUE)).toHaveLength(1);
    expect(world.sales.invoices.get('1')?.find((i) => i.id === 501)?.status).toBe('draft');
  });

  it('«Recargar» muestra la versión actual; emitir la envía con otra clave', async () => {
    const world = salesWorld();
    const { user, view, dialog } = await openIssueDialog(world);
    otherPersonEdits(world);
    await user.click(within(dialog).getByRole('button', { name: 'Emitir factura' }));
    await within(dialog).findByText(CONFLICT);
    await user.click(within(dialog).getByRole('button', { name: 'Recargar' }));
    await waitFor(() => expect(within(dialog).queryByText(CONFLICT)).toBeNull());
    await waitFor(() =>
      expect(within(dialog).getByRole('button', { name: 'Emitir factura' })).toBeEnabled(),
    );
    await user.click(within(dialog).getByRole('button', { name: 'Emitir factura' }));
    await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
    const posts = calls(view.requests, 'POST', ISSUE);
    expect(posts).toHaveLength(2);
    expect(bodyOf(posts[0])).toEqual({ expected_version: 3 });
    expect(bodyOf(posts[1])).toEqual({ expected_version: 4 });
    expect(defined(posts[1]).headers['idempotency-key']).not.toBe(
      defined(posts[0]).headers['idempotency-key'],
    );
  });

  it('un fallo de red: el reintento repite clave y cuerpo y emite una sola vez', async () => {
    const world = salesWorld();
    const routes = world.sales.routes();
    let fail = true;
    const { user, view, dialog } = await openIssueDialog(world, {
      '/invoicing/invoices/501/issue/': (r: RecordedRequest) => {
        if (fail) {
          fail = false;
          throw new TypeError('Failed to fetch');
        }
        return defined(routes['/invoicing/invoices/*/issue/'])(r);
      },
    });
    await user.click(within(dialog).getByRole('button', { name: 'Emitir factura' }));
    expect(
      await within(dialog).findByText(/No ha llegado una respuesta clara del servidor/),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(CONFLICT)).toBeNull();
    await user.click(within(dialog).getByRole('button', { name: 'Emitir factura' }));
    await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000003' });
    const posts = calls(view.requests, 'POST', ISSUE);
    expect(posts).toHaveLength(2);
    expect(defined(posts[1]).body).toBe(defined(posts[0]).body);
    expect(defined(posts[1]).headers['idempotency-key']).toBe(
      defined(posts[0]).headers['idempotency-key'],
    );
  });

  it('otro 409 (petición con la misma clave en curso) no es el aviso de versión', async () => {
    const world = salesWorld();
    const { user, dialog } = await openIssueDialog(world, {
      '/invoicing/invoices/501/issue/': () =>
        json({ detail: 'Hay otra petición con la misma clave en curso.' }, 409),
    });
    await user.click(within(dialog).getByRole('button', { name: 'Emitir factura' }));
    expect(
      await within(dialog).findByText(/No ha llegado una respuesta clara del servidor/),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(CONFLICT)).toBeNull();
    expect(within(dialog).getByRole('button', { name: 'Emitir factura' })).toBeEnabled();
  });
});

describe('Borrador de venta: borrar con otra persona a la vez', () => {
  it('envía la versión; con 409 no borra, avisa y «Recargar» deja borrar la actual', async () => {
    const user = userEvent.setup();
    const world = salesWorld();
    const view = renderSales(world, '/sales-invoices?invoice=501');
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    await user.click(await within(panel).findByRole('button', { name: 'Borrar borrador' }));
    const dialog = await screen.findByRole('dialog', { name: 'Borrar el borrador' });
    otherPersonEdits(world);
    await user.click(within(dialog).getByRole('button', { name: 'Borrar borrador' }));
    expect(await within(dialog).findByText(CONFLICT)).toBeInTheDocument();
    expect(within(dialog).getByText(/El borrador no se ha borrado/)).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Borrar borrador' })).toBeDisabled();
    expect(world.sales.invoices.get('1')?.some((i) => i.id === 501)).toBe(true);
    await user.click(within(dialog).getByRole('button', { name: 'Recargar' }));
    await waitFor(() =>
      expect(within(dialog).getByRole('button', { name: 'Borrar borrador' })).toBeEnabled(),
    );
    await user.click(within(dialog).getByRole('button', { name: 'Borrar borrador' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    const deletes = calls(view.requests, 'DELETE', `${BASE}501/`);
    expect(deletes.map(bodyOf)).toEqual([{ expected_version: 3 }, { expected_version: 4 }]);
    expect(world.sales.invoices.get('1')?.some((i) => i.id === 501)).toBe(false);
  });
});
