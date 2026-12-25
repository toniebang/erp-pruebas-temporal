/**
 * Correcciones de las revisiones de la F4 que no cubrían las pruebas existentes: errores
 * de línea fuera de rango, email de quien contabilizó, borrador tras contabilizar con la
 * pantalla cerrada, envío sin respuesta, error de búsqueda de terceros, asiento
 * descuadrado en el detalle, tercero solo si la cuenta lo exige, cuenta no encontrada o
 * sin movimientos y diario desactivado.
 */
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { queryKeys } from '../data/queryKeys';
import i18n from '../i18n';
import { entriesWorld } from '../test/entryFixtures';
import { defined, json, type RecordedRequest } from '../test/fakeApi';
import { callsTo, type ExtraRoutes, renderEntries } from '../test/renderEntries';
import { emptyEntryForm, emptyLine, type EntryFormValues } from './entryForm';

type User = ReturnType<typeof userEvent.setup>;
type World = ReturnType<typeof entriesWorld>;

const POSTS = (requests: RecordedRequest[]) => callsTo(requests, '/accounting/entries/', 'POST');

function deferred() {
  let release: () => void = () => undefined;
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { promise, release };
}

async function open(world: World = entriesWorld(), extra: ExtraRoutes = {}) {
  const view = renderEntries(world, '/entries/new', '1', extra);
  await screen.findByRole('heading', { level: 1, name: 'Nuevo asiento' });
  await screen.findByRole('option', { name: 'OD — Operaciones diversas' });
  return { ...view, user: userEvent.setup(), world };
}

/** Abre el alta con un borrador ya guardado (como si se hubiera escrito antes). */
async function openWithDraft(values: EntryFormValues) {
  const view = renderEntries(entriesWorld(), '/entries');
  await screen.findByRole('table', { name: 'Asientos de la empresa' });
  view.services.queryClient.setQueryData(queryKeys.entryDraft('1'), {
    values,
    idempotencyKeys: new Map(),
  });
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Nuevo asiento' }));
  await screen.findByRole('heading', { level: 1, name: 'Nuevo asiento' });
  return { ...view, user };
}

const accountInput = (line: number) =>
  screen.getByRole('combobox', { name: `Cuenta de la línea ${String(line)}` });
const partyInput = (line: number) =>
  screen.queryByRole('combobox', { name: `Tercero de la línea ${String(line)}` });
const debit = (line: number) => screen.getByLabelText(`Debe de la línea ${String(line)}`);
const credit = (line: number) => screen.getByLabelText(`Haber de la línea ${String(line)}`);
const listOf = (input: HTMLElement) =>
  defined(document.getElementById(defined(input.getAttribute('aria-controls'))));

async function pickAccount(user: User, line: number, text: string, option: RegExp) {
  const input = accountInput(line);
  await user.click(input);
  await user.clear(input);
  await user.type(input, text);
  await user.click(within(listOf(input)).getByRole('option', { name: option }));
}

async function fillCash(user: User, amount = '1000') {
  await user.selectOptions(screen.getByLabelText('Diario'), 'OD — Operaciones diversas');
  await user.type(screen.getByLabelText('Justificante'), 'TK-99');
  await user.type(screen.getByLabelText('Concepto'), 'Venta al contado');
  await pickAccount(user, 1, '57', /^57 Caja/);
  await user.type(debit(1), amount);
  await pickAccount(user, 2, '701', /^701/);
  await user.type(credit(2), amount);
}

async function post(user: User) {
  await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
  const dialog = within(await screen.findByRole('dialog', { name: 'Contabilizar el asiento' }));
  await user.click(dialog.getByRole('button', { name: 'Contabilizar asiento' }));
}

/** Borrador válido (57 al Debe, 701 al Haber) con los cambios de `lines`. */
function draft(lines: Partial<EntryFormValues['lines'][number]>[] = [{}, {}]): EntryFormValues {
  const base = [
    { accountId: '6', accountText: '57 Caja', debit: '1000' },
    { accountId: '8', accountText: '701 Ventas de mercaderías', credit: '1000' },
  ];
  return {
    ...emptyEntryForm('2026-12-09'),
    journalId: '2',
    documentReference: 'TK-99',
    description: 'Venta al contado',
    lines: base.map((line, index) => ({ ...emptyLine(), ...line, ...lines[index] })),
  };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-09T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Alta: errores del servidor y envíos', () => {
  it('un error de una línea que no existe en el formulario va al aviso general', async () => {
    const world = entriesWorld();
    const routes = world.entries.routes();
    const { user } = await open(world, {
      '/accounting/entries/': (request) =>
        request.method === 'POST'
          ? json({ lines: { '5': { debit: ['Importe no válido.'] } } }, 400)
          : defined(routes['/accounting/entries/'])(request),
    });
    await fillCash(user);
    await post(user);
    expect(
      await screen.findByText('Motivo indicado por el servidor: Línea 6: Importe no válido.'),
    ).toBeInTheDocument();
  });

  it('contabilizado con la pantalla ya cerrada: el borrador se vacía y su clave se olvida', async () => {
    const world = entriesWorld();
    const routes = world.entries.routes();
    const gate = deferred();
    const { user, requests } = await open(world, {
      '/accounting/entries/': async (request) => {
        if (request.method === 'POST') await gate.promise;
        return defined(routes['/accounting/entries/'])(request);
      },
    });
    await fillCash(user);
    await post(user);
    await waitFor(() => expect(POSTS(requests)).toHaveLength(1));
    await user.click(screen.getByRole('link', { name: 'Volver a la lista de asientos' }));
    await screen.findByRole('table', { name: 'Asientos de la empresa' });
    gate.release();
    await waitFor(() =>
      expect(
        world.entries.entriesOf('1').filter((e) => e.document_reference === 'TK-99'),
      ).toHaveLength(1),
    );
    await user.click(screen.getByRole('button', { name: 'Nuevo asiento' }));
    await screen.findByRole('heading', { level: 1, name: 'Nuevo asiento' });
    await waitFor(() => expect(screen.getByLabelText('Justificante')).toHaveValue(''));
    // Otro asiento con el mismo contenido es otro asiento: lleva otra clave.
    await fillCash(user);
    expect(screen.queryByText(/se quedó sin respuesta/)).not.toBeInTheDocument();
    await post(user);
    await screen.findByRole('heading', { level: 1, name: /^Asiento OD-2026-/ });
    const keys = POSTS(requests).map((r) => r.headers['idempotency-key']);
    expect(keys).toHaveLength(2);
    expect(new Set(keys).size).toBe(2);
  });

  it('envío sin respuesta: al volver al borrador se avisa de que quizá ya está contabilizado', async () => {
    const world = entriesWorld();
    const routes = world.entries.routes();
    const { user } = await open(world, {
      '/accounting/entries/': (request) => {
        if (request.method === 'POST') throw new TypeError('Failed to fetch');
        return defined(routes['/accounting/entries/'])(request);
      },
    });
    await fillCash(user);
    await post(user);
    expect(await screen.findByText(/No hay conexión con el servidor/)).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: 'Volver a la lista de asientos' }));
    await screen.findByRole('table', { name: 'Asientos de la empresa' });
    await user.click(screen.getByRole('button', { name: 'Nuevo asiento' }));
    expect(await screen.findByText(/se quedó sin respuesta del servidor/)).toBeInTheDocument();
    // Si se cambia el contenido, ya es otro envío: el aviso desaparece.
    await user.type(screen.getByLabelText('Concepto'), ' bis');
    expect(screen.queryByText(/se quedó sin respuesta del servidor/)).not.toBeInTheDocument();
  });
});

describe('Alta: idempotencia (409 y 422)', () => {
  it('409: mensaje propio, sin pedir recargar, y el reintento lleva la misma clave', async () => {
    const world = entriesWorld();
    const routes = world.entries.routes();
    let n = 0;
    const { user, requests } = await open(world, {
      '/accounting/entries/': (request) => {
        if (request.method !== 'POST') return defined(routes['/accounting/entries/'])(request);
        n += 1;
        return n === 1
          ? json({ detail: 'Hay otra petición con la misma clave en curso.' }, 409)
          : defined(routes['/accounting/entries/'])(request);
      },
    });
    await fillCash(user);
    await post(user);
    expect(
      await screen.findByText(/El servidor todavía está procesando un envío anterior/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Vuelve a cargar la pantalla/)).not.toBeInTheDocument();
    await post(user);
    await screen.findByRole('heading', { level: 1, name: /^Asiento OD-2026-/ });
    const keys = POSTS(requests).map((r) => r.headers['idempotency-key']);
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBe(keys[1]);
  });

  it('422: se explica que se ha preparado una clave nueva', async () => {
    const world = entriesWorld();
    const routes = world.entries.routes();
    const { user } = await open(world, {
      '/accounting/entries/': (request) =>
        request.method === 'POST'
          ? json({ detail: 'La clave ya se usó con una petición distinta.' }, 422)
          : defined(routes['/accounting/entries/'])(request),
    });
    await fillCash(user);
    await post(user);
    expect(await screen.findByText(/Se ha preparado una clave nueva/)).toBeInTheDocument();
  });
});

describe('Alta: cuentas, terceros y diario', () => {
  it('el tercero solo se envía si la cuenta lo exige (cambiar 411 por 57 lo descarta)', async () => {
    const { user, requests } = await open();
    await user.selectOptions(screen.getByLabelText('Diario'), 'OD — Operaciones diversas');
    await user.type(screen.getByLabelText('Justificante'), 'TK-99');
    await user.type(screen.getByLabelText('Concepto'), 'Cobro');
    await pickAccount(user, 1, '411', /^411/);
    const party = defined(partyInput(1));
    await user.click(party);
    await user.type(party, 'CLI');
    await user.click(await within(listOf(party)).findByRole('option', { name: /CLI001/ }));
    await pickAccount(user, 1, '57', /^57 Caja/);
    expect(partyInput(1)).toBeNull();
    await user.type(debit(1), '1000');
    await pickAccount(user, 2, '701', /^701/);
    await user.type(credit(2), '1000');
    await post(user);
    await screen.findByRole('heading', { level: 1, name: /^Asiento OD-2026-/ });
    const body = JSON.parse(defined(defined(POSTS(requests)[0]).body)) as {
      lines: Record<string, unknown>[];
    };
    expect(body.lines.map((line) => 'party' in line)).toEqual([false, false]);
  });

  it('si la búsqueda de terceros falla, se dice como error y no como «ningún tercero»', async () => {
    const { user } = await open(entriesWorld(), {
      '/parties/': () => json({ detail: 'Error interno.' }, 500),
    });
    await pickAccount(user, 1, '411', /^411/);
    const party = defined(partyInput(1));
    await user.click(party);
    await user.type(party, 'CLI');
    expect(await within(listOf(party)).findByText(/No se ha podido buscar terceros/)).toBeVisible();
    expect(within(listOf(party)).queryByText(/Ningún tercero/)).not.toBeInTheDocument();
  });

  it('cuenta que no está en la lista y cuenta de agrupación: mensajes distintos', async () => {
    const { user, requests } = await openWithDraft(
      draft([
        { accountId: '999', accountText: '999 Borrada' },
        { accountId: '7', accountText: '7' },
      ]),
    );
    await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
    expect(await screen.findByText(/No se encuentra la cuenta elegida/)).toBeInTheDocument();
    expect(screen.getByText(/La cuenta 7 no admite movimientos/)).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(POSTS(requests)).toHaveLength(0);
  });

  it('borrador con un diario desactivado después: se pide otro diario', async () => {
    const { user, requests } = await openWithDraft({ ...draft(), journalId: '1' });
    await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
    expect(
      await screen.findByText('El diario elegido ya no está activo. Elige otro diario.'),
    ).toBeInTheDocument();
    expect(POSTS(requests)).toHaveLength(0);
  });
});

describe('Alta: diarios sin cargar', () => {
  it('si la lista de diarios no se ha cargado, no se contabiliza y se dice por qué', async () => {
    const view = renderEntries(entriesWorld(), '/entries', '1', {
      '/accounting/journals/': () => json({ detail: 'Error interno.' }, 500),
    });
    await screen.findByRole('table', { name: 'Asientos de la empresa' });
    view.services.queryClient.setQueryData(queryKeys.entryDraft('1'), {
      values: draft(),
      idempotencyKeys: new Map(),
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Nuevo asiento' }));
    await screen.findByRole('heading', { level: 1, name: 'Nuevo asiento' });
    await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
    expect(await screen.findByText(/La lista de diarios aún no se ha cargado/)).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(POSTS(view.requests)).toHaveLength(0);
  });
});

describe('Detalle: descuadre y email de quien contabilizó', () => {
  function value(label: string): string | null | undefined {
    const data = screen.getByRole('region', { name: 'Datos del asiento' });
    return within(data).queryByText(label, { selector: 'dt' })?.nextElementSibling?.textContent;
  }

  it('un asiento que no cuadra muestra el aviso con la diferencia', async () => {
    const world = entriesWorld();
    const entry = defined(world.entries.entriesOf('1').find((e) => e.id === 4));
    defined(entry.lines[0]).debit = '655958.00';
    renderEntries(world, '/entries/4');
    await screen.findByRole('heading', { level: 1, name: 'Asiento OD-2026-000003' });
    expect(
      screen.getByText(/Este asiento no cuadra: el Debe y el Haber difieren en 1 XAF\./),
    ).toBeInTheDocument();
    expect(screen.queryByText('Debe y Haber cuadran.')).not.toBeInTheDocument();
  });

  it('un email que no lo parece (sin dominio o con caracteres de control) no se muestra', async () => {
    for (const email of ['ana@ejemplo', 'ana‮@example.com', 'ana @example.com']) {
      const world = entriesWorld();
      defined(world.entries.entriesOf('1').find((e) => e.id === 4)).created_by_email = email;
      const view = renderEntries(world, '/entries/4');
      await screen.findByRole('heading', { level: 1, name: 'Asiento OD-2026-000003' });
      expect(value('Contabilizado por')).toBeUndefined();
      view.unmount();
    }
  });

  it('textos del usuario: sin caracteres de control y aislados con <bdi>', async () => {
    const world = entriesWorld();
    const entry = defined(world.entries.entriesOf('1').find((e) => e.id === 4));
    entry.description = 'Venta‮ en euros';
    defined(entry.lines[0]).account_name = 'Caja';
    renderEntries(world, '/entries/4');
    await screen.findByRole('heading', { level: 1, name: 'Asiento OD-2026-000003' });
    expect(value('Concepto')).toBe('Venta en euros');
    const concept = screen.getByText('Venta en euros', { selector: 'bdi' });
    expect(concept.tagName).toBe('BDI');
    expect(screen.getByText('Caja', { selector: 'bdi' })).toBeInTheDocument();
  });

  it('el lector no ve el email aunque el servidor lo enviara', async () => {
    const world = entriesWorld();
    const routes = world.entries.routes();
    renderEntries(world, '/entries/20', '2', {
      '/accounting/entries/*/': async (request) => {
        const response = defined(routes['/accounting/entries/*/'])(request);
        const body = (await response.json()) as Record<string, unknown>;
        return json({ ...body, created_by_email: 'ana@example.com' });
      },
    });
    await screen.findByRole('heading', { level: 1, name: 'Asiento OD-2026-000001' });
    expect(value('Contabilizado por')).toBeUndefined();
  });
});
