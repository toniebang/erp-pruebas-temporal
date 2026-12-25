import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { queryKeys } from '../data/queryKeys';
import { assertFrench } from '../test/assertFrench';
import { entriesWorld } from '../test/entryFixtures';
import { defined, json } from '../test/fakeApi';
import { callsTo, type ExtraRoutes, renderEntries } from '../test/renderEntries';

type User = ReturnType<typeof userEvent.setup>;

const POSTS = (requests: Parameters<typeof callsTo>[0]) =>
  callsTo(requests, '/accounting/entries/', 'POST');

async function open(
  world = entriesWorld(),
  company: '1' | '2' | '3' = '1',
  extra: ExtraRoutes = {},
) {
  const view = renderEntries(world, '/entries/new', company, extra);
  await screen.findByRole('heading', { level: 1, name: 'Nuevo asiento' });
  // Los diarios y las cuentas ya cargados.
  await screen.findByRole('option', { name: 'OD — Operaciones diversas' });
  const user = userEvent.setup();
  return { ...view, user, world };
}

const accountInput = (line: number) =>
  screen.getByRole('combobox', { name: `Cuenta de la línea ${String(line)}` });
const partyInput = (line: number) =>
  screen.getByRole('combobox', { name: `Tercero de la línea ${String(line)}` });
const debit = (line: number) => screen.getByLabelText(`Debe de la línea ${String(line)}`);
const credit = (line: number) => screen.getByLabelText(`Haber de la línea ${String(line)}`);

/** Lista de sugerencias abierta de un campo. */
const listOf = (input: HTMLElement) =>
  defined(document.getElementById(defined(input.getAttribute('aria-controls'))));

async function pickAccount(user: User, line: number, text: string, option: RegExp) {
  const input = accountInput(line);
  await user.click(input);
  await user.type(input, text);
  await user.click(within(listOf(input)).getByRole('option', { name: option }));
}

async function pickParty(user: User, line: number, text: string, option: RegExp) {
  const input = partyInput(line);
  await user.click(input);
  await user.type(input, text);
  await user.click(await within(listOf(input)).findByRole('option', { name: option }));
}

async function fillHeader(user: User, journal = 'VE — Ventas') {
  await user.selectOptions(screen.getByLabelText('Diario'), journal);
  fireEvent.change(screen.getByLabelText('Justificante'), { target: { value: 'FP-2026-0042' } });
  fireEvent.change(screen.getByLabelText('Concepto'), {
    target: { value: 'Factura de obra de diciembre' },
  });
}

/** Asiento de venta a crédito: 411 Construcciones al Debe y 701 al Haber. */
async function fillSale(user: User, amount = '1837500') {
  await fillHeader(user);
  await pickAccount(user, 1, '411', /^411 Clientes/);
  await pickParty(user, 1, 'Constru', /^CLI001 Construcciones Malabo SA/);
  await user.type(debit(1), amount);
  await pickAccount(user, 2, 'ventas', /^701 Ventas de mercaderías/);
  await user.type(credit(2), amount);
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-09T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') {
    await act(async () => {
      await i18n.changeLanguage('es');
    });
  }
});

describe('Nuevo asiento: formulario', () => {
  it('solo diarios activos; fecha de hoy (Malabo) propuesta; dos líneas vacías', async () => {
    await open();
    const journal = screen.getByLabelText('Diario');
    expect(
      within(journal)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Elige el diario…', 'OD — Operaciones diversas', 'VE — Ventas']);
    expect(screen.getByLabelText('Fecha del asiento')).toHaveValue('09/12/2026');
    // No se elige una fecha futura (antes, `max` del campo nativo).
    const dateField = screen.getByLabelText('Fecha del asiento');
    fireEvent.click(
      within(dateField.parentElement as HTMLElement).getByRole('button', {
        name: 'Abrir el calendario',
      }),
    );
    const calendar = within(screen.getByRole('dialog', { name: 'Calendario' }));
    expect(calendar.getByRole('button', { name: /, 9 de diciembre de 2026/ })).toBeEnabled();
    expect(calendar.getByRole('button', { name: /, 10 de diciembre de 2026/ })).toBeDisabled();
    fireEvent.keyDown(calendar.getByRole('grid'), { key: 'Escape' });
    expect(accountInput(1)).toHaveValue('');
    expect(accountInput(2)).toHaveValue('');
    expect(screen.getByText('Escribe los importes de las líneas.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Quitar la línea 1' })).toBeDisabled();
  });

  it('el buscador de cuentas busca por código o nombre y solo ofrece cuentas que admiten asientos', async () => {
    const { user } = await open();
    const input = accountInput(1);
    await user.click(input);
    await user.type(input, '4');
    // 4 y 41 son de agrupación: solo la 411.
    expect(
      within(listOf(input))
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['411 Clientesexige tercero']);
    await user.clear(input);
    await user.type(input, 'bancos');
    // 52 Bancos está desactivada.
    expect(
      within(listOf(input)).getByText('Ninguna cuenta que admita asientos coincide.'),
    ).toBeVisible();
    await user.clear(input);
    await user.type(input, 'CAJA');
    await user.keyboard('{Enter}');
    expect(input).toHaveValue('57 Caja');
    // La 57 no lleva tercero.
    expect(screen.getAllByText('No lleva').length).toBe(2);
  });

  it('totales en vivo y descuadre exacto; no se envía si no cuadra', async () => {
    const { user, requests } = await open();
    await fillHeader(user);
    await pickAccount(user, 1, '57', /^57 Caja/);
    await pickAccount(user, 2, '701', /^701/);
    await user.type(debit(1), '1.000');
    await user.type(credit(2), '900');
    expect(
      screen.getByText('Descuadre de 100 XAF: el Debe suma 1.000 y el Haber 900.'),
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
    expect(screen.getByText('Hay 1 error. Corrígelo antes de contabilizar.')).toBeInTheDocument();
    expect(
      screen.getByText('El asiento no cuadra: el Debe y el Haber deben sumar lo mismo.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await user.clear(credit(2));
    await user.type(credit(2), '1000');
    expect(screen.getByText('Debe y Haber cuadran.')).toBeInTheDocument();
    expect(screen.queryByText(/Hay 1 error/)).not.toBeInTheDocument();
    expect(POSTS(requests)).toHaveLength(0);
  });

  it('valida en el navegador: cabecera, cuenta, tercero obligatorio, decimales de XAF y un solo lado', async () => {
    const { user, requests } = await open();
    await pickAccount(user, 1, '411', /^411/);
    await user.type(debit(1), '999,5');
    await user.type(accountInput(2), 'no existe');
    await user.type(debit(2), '10');
    await user.type(credit(2), '10');
    await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
    expect(screen.getByLabelText('Diario')).toHaveAccessibleDescription(
      /Elige el diario del asiento./,
    );
    expect(screen.getByLabelText('Diario')).toHaveFocus();
    expect(screen.getByLabelText('Justificante')).toHaveAccessibleDescription(
      /Escribe la referencia del justificante./,
    );
    expect(screen.getByLabelText('Concepto')).toHaveAccessibleDescription(
      /Escribe el concepto del asiento./,
    );
    expect(partyInput(1)).toHaveAccessibleDescription(
      'La cuenta 411 exige un tercero: elige el cliente, proveedor u otro tercero.',
    );
    expect(debit(1)).toHaveAccessibleDescription('En XAF los importes no llevan decimales.');
    expect(accountInput(2)).toHaveAccessibleDescription(
      'Elige una cuenta de la lista (escribe el código o el nombre y selecciónala).',
    );
    expect(debit(2)).toHaveAccessibleDescription(
      'Una línea lleva importe en el Debe o en el Haber, no en los dos.',
    );
    expect(POSTS(requests)).toHaveLength(0);
  });

  it('no admite importes negativos: explica que solo los genera el storno y no envía nada', async () => {
    const { user, requests } = await open();
    await fillHeader(user);
    await pickAccount(user, 1, '57', /^57 Caja/);
    await pickAccount(user, 2, '701', /^701/);
    await user.type(debit(1), '-1.000');
    await user.type(credit(2), '−1000');
    await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
    const message =
      'No se admiten importes negativos al registrar un asiento: solo los genera el storno de un asiento. Para anular un asiento, ábrelo y usa «Revertir asiento».';
    // El error del importe de la línea va bajo su campo del Debe.
    expect(debit(1)).toHaveAccessibleDescription(message);
    expect(debit(2)).toHaveAccessibleDescription(message);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(POSTS(requests)).toHaveLength(0);
  });

  it('el tercero solo se busca entre los activos', async () => {
    const { user } = await open();
    await pickAccount(user, 1, '411', /^411/);
    const input = partyInput(1);
    await user.click(input);
    await user.type(input, 'Eyang');
    expect(await within(listOf(input)).findByText('Ningún tercero activo coincide.')).toBeVisible();
  });

  it('propone marzo tras dos cierres y conserva enero como fecha real al confirmar', async () => {
    const world = entriesWorld();
    const year = defined(defined(world.accounting.fiscalYears.get('1'))[0]);
    defined(year.periods[1]).status = 'closed';
    const { user, requests } = await open(world);
    await fillSale(user);
    fireEvent.change(screen.getByLabelText('Fecha del asiento'), {
      target: { value: '2026-01-17' },
    });
    await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
    const dialog = within(await screen.findByRole('dialog'));
    expect(dialog.getByText(/Fecha de operación.*17\/01\/2026/)).toBeInTheDocument();
    expect(dialog.getByText('01/03/2026')).toBeInTheDocument();
    expect(POSTS(requests)).toHaveLength(0);
    await user.click(dialog.getByRole('button', { name: 'Contabilizar asiento' }));
    await waitFor(() => expect(POSTS(requests)).toHaveLength(1));
    expect(JSON.parse(defined(POSTS(requests)[0]).body ?? '')).toMatchObject({
      date: '2026-03-01',
      operation_date: '2026-01-17',
    });
  });

  it('contabiliza tras confirmar y abre el asiento nuevo; Idempotency-Key y cuerpo en moneda base', async () => {
    const { user, requests, services } = await open();
    const dashboard = queryKeys.dashboard('1');
    services.queryClient.setQueryData(dashboard, 'cifras anteriores');
    await fillSale(user, '1.837.500');
    expect(debit(1)).toHaveValue('1.837.500');
    expect(screen.getByText('Debe y Haber cuadran.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
    const dialog = within(await screen.findByRole('dialog', { name: 'Contabilizar el asiento' }));
    expect(
      dialog.getByText(
        'Se contabilizará en el diario VE con fecha 09/12/2026, 2 líneas y un total de 1.837.500 XAF en el Debe y en el Haber.',
      ),
    ).toBeInTheDocument();
    expect(POSTS(requests)).toHaveLength(0);
    await user.click(dialog.getByRole('button', { name: 'Contabilizar asiento' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Asiento VE-2026-000002' }),
    ).toBeInTheDocument();
    expect(screen.getByText('Asiento VE-2026-000002 contabilizado.')).toBeInTheDocument();
    expect(services.queryClient.getQueryState(dashboard)?.isInvalidated).toBe(true);
    const [post] = POSTS(requests);
    expect(JSON.parse(defined(post).body ?? '')).toEqual({
      journal: 3,
      date: '2026-12-09',
      description: 'Factura de obra de diciembre',
      document_reference: 'FP-2026-0042',
      lines: [
        { account: 3, debit: '1837500', party: 1 },
        { account: 8, credit: '1837500' },
      ],
    });
    expect(defined(post).headers['idempotency-key']).toMatch(/.+/);
    const table = screen.getByRole('table', { name: 'Líneas del asiento VE-2026-000002' });
    expect(within(table).getByText('Construcciones Malabo SA')).toBeInTheDocument();
  });

  it('Ctrl S abre la confirmación (nunca contabiliza directamente); con errores, va al primero', async () => {
    const { user, requests } = await open();
    await user.click(screen.getByLabelText('Justificante'));
    await user.keyboard('{Control>}s{/Control}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Diario')).toHaveFocus();
    await fillSale(user);
    await user.keyboard('{Control>}s{/Control}');
    const dialog = within(await screen.findByRole('dialog', { name: 'Contabilizar el asiento' }));
    await user.click(dialog.getByRole('button', { name: 'Seguir editando' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(POSTS(requests)).toHaveLength(0);
  });

  it('Intro pasa al siguiente campo y Ctrl Intro añade una línea con el foco en su cuenta', async () => {
    const { user } = await open();
    await user.click(screen.getByLabelText('Justificante'));
    await user.keyboard('{Enter}');
    expect(screen.getByLabelText('Fecha del justificante')).toHaveFocus();
    await user.keyboard('{Control>}{Enter}{/Control}');
    await waitFor(() => expect(accountInput(3)).toHaveFocus());
    expect(screen.getByRole('button', { name: 'Quitar la línea 1' })).toBeEnabled();
    await user.click(screen.getByRole('button', { name: 'Quitar la línea 3' }));
    expect(
      screen.queryByRole('combobox', { name: 'Cuenta de la línea 3' }),
    ).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Añadir línea' }));
    await waitFor(() => expect(accountInput(3)).toHaveFocus());
  });

  it('errores del servidor junto al campo y a la línea (periodo bloqueado, tercero desactivado)', async () => {
    const { user, world, requests } = await open();
    await fillSale(user);
    fireEvent.change(screen.getByLabelText('Fecha del asiento'), {
      target: { value: '2026-02-15' },
    });
    await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', {
        name: 'Contabilizar asiento',
      }),
    );
    const date = screen.getByLabelText('Fecha del asiento');
    await waitFor(() =>
      expect(date).toHaveAccessibleDescription(
        /No se puede contabilizar con fecha 2026-02-15: el periodo del 2026-02-01 al 2026-02-28 está bloqueado./,
      ),
    );
    expect(date).toHaveFocus();
    expect(screen.getByText('No se ha podido contabilizar el asiento.')).toBeInTheDocument();

    // Otro usuario desactiva el tercero entretanto: el error va al tercero de la línea 1.
    defined(world.parties.parties.get('1')?.[0]).is_active = false;
    fireEvent.change(date, { target: { value: '09/12/2026' } });
    await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', {
        name: 'Contabilizar asiento',
      }),
    );
    await waitFor(() =>
      expect(partyInput(1)).toHaveAccessibleDescription(
        'el tercero CLI001 Construcciones Malabo SA está desactivado.',
      ),
    );
    expect(POSTS(requests)).toHaveLength(2);
    // Lo escrito se conserva.
    expect(debit(1)).toHaveValue('1.837.500');
  });

  it('429 y corte de red: aviso transitorio, se conserva todo y el reintento lleva la misma clave', async () => {
    const world = entriesWorld();
    const routes = world.entries.routes();
    let posts = 0;
    const { user, requests } = await open(world, '1', {
      '/accounting/entries/': (request) => {
        if (request.method === 'POST') {
          posts += 1;
          if (posts === 1)
            return json({ detail: 'Demasiadas peticiones.' }, 429, { 'Retry-After': '5' });
          if (posts === 2) {
            defined(routes['/accounting/entries/'])(request);
            throw new TypeError('Failed to fetch');
          }
        }
        return defined(routes['/accounting/entries/'])(request);
      },
    });
    await fillSale(user);
    const post = async () => {
      await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
      await user.click(
        within(await screen.findByRole('dialog')).getByRole('button', {
          name: 'Contabilizar asiento',
        }),
      );
    };
    await post();
    expect(await screen.findByText(/Demasiadas operaciones seguidas/)).toBeInTheDocument();
    await post();
    expect(await screen.findByText(/No hay conexión con el servidor/)).toBeInTheDocument();
    expect(debit(1)).toHaveValue('1.837.500');
    await post();
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Asiento VE-2026-000002' }),
    ).toBeInTheDocument();
    const keys = POSTS(requests).map((r) => r.headers['idempotency-key']);
    expect(keys).toHaveLength(3);
    expect(new Set(keys).size).toBe(1);
    // El servidor lo guardó en el segundo intento y el tercero solo lo repite.
    expect(world.entries.entriesOf('1').filter((e) => e.journal_code === 'VE')).toHaveLength(2);
  });

  it('el borrador se conserva al salir y volver; «Vaciar el formulario» lo borra', async () => {
    const { user } = await open();
    await fillHeader(user);
    await user.type(debit(1), '500');
    await user.click(screen.getByRole('link', { name: 'Volver a la lista de asientos' }));
    await screen.findByRole('table', { name: 'Asientos de la empresa' });
    await user.click(screen.getByRole('button', { name: 'Nuevo asiento' }));
    await screen.findByRole('heading', { level: 1, name: 'Nuevo asiento' });
    expect(screen.getByLabelText('Justificante')).toHaveValue('FP-2026-0042');
    expect(debit(1)).toHaveValue('500');
    expect(screen.getByText(/Borrador sin contabilizar/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Vaciar el formulario' }));
    expect(screen.getByLabelText('Justificante')).toHaveValue('');
    expect(debit(1)).toHaveValue('');
  });

  it('contador: también contabiliza', async () => {
    const { user } = await open(entriesWorld(), '3');
    await fillSale(user);
    await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', {
        name: 'Contabilizar asiento',
      }),
    );
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Asiento VE-2026-000002' }),
    ).toBeInTheDocument();
  });

  it('lector: aviso sin formulario y sin pedir cuentas ni diarios', async () => {
    const { requests } = renderEntries(entriesWorld(), '/entries/new', '2');
    expect(
      await screen.findByText('Tu rol no permite registrar asientos en esta empresa.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('form')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Contabilizar asiento' })).not.toBeInTheDocument();
    expect(callsTo(requests, '/accounting/accounts/')).toHaveLength(0);
  });
});

describe('Nuevo asiento en francés', () => {
  it('ninguna clave sin traducir ni texto en español, también con errores y la confirmación', async () => {
    await i18n.changeLanguage('fr');
    renderEntries(entriesWorld(), '/entries/new');
    await screen.findByRole('heading', { level: 1, name: 'Nouvelle écriture' });
    await screen.findByRole('option', { name: 'OD — Operaciones diversas' });
    const user = userEvent.setup();
    const submit = screen.getByRole('button', { name: 'Comptabiliser l’écriture' });
    await user.click(submit);
    assertFrench('formulario con errores');
  });
});
