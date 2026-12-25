import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { assertFrench } from '../test/assertFrench';
import { fiscalYear } from '../test/fakeAccounting';
import { entriesWorld } from '../test/entryFixtures';
import { defined } from '../test/fakeApi';
import { callsTo, renderEntries } from '../test/renderEntries';

const heading = (name: string) => screen.findByRole('heading', { level: 1, name });

it('recuerda el asiento consultado al volver a la lista y permite reabrirlo', async () => {
  const user = userEvent.setup();
  renderEntries(entriesWorld(), '/entries/4');
  await heading('Asiento OD-2026-000003');
  await user.click(screen.getByRole('link', { name: 'Asientos' }));
  await heading('Asientos');
  await user.click(screen.getByRole('button', { name: 'Actividad reciente' }));
  const recent = screen.getByRole('region', { name: 'Actividad reciente' });
  await user.click(within(recent).getByRole('link', { name: /OD-2026-000003/ }));
  await heading('Asiento OD-2026-000003');
  expect(recent).not.toBeInTheDocument();
});

function value(label: string): string | null | undefined {
  const data = screen.getByRole('region', { name: 'Datos del asiento' });
  return within(data).queryByText(label, { selector: 'dt' })?.nextElementSibling?.textContent;
}

function cells(table: HTMLElement): string[][] {
  return within(table)
    .getAllByRole('row')
    .slice(1)
    .map((row) =>
      within(row)
        .queryAllByRole('cell')
        .map((cell) => cell.textContent),
    );
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-09T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Detalle del asiento', () => {
  it('cabecera completa y líneas en moneda extranjera: moneda, importe y tipo tal como llegan', async () => {
    renderEntries(entriesWorld(), '/entries/4');
    await heading('Asiento OD-2026-000003');
    expect(value('Número')).toBe('OD-2026-000003');
    expect(value('Número de registro en el ejercicio')).toBe('4');
    await waitFor(() => expect(value('Ejercicio')).toBe('2026'));
    expect(value('Fecha')).toBe('20/04/2026');
    await waitFor(() => expect(value('Diario')).toBe('OD — Operaciones diversas'));
    expect(value('Justificante')).toBe('TK-EUR-1');
    expect(value('Fecha del justificante')).toBe('Sin indicar');
    expect(value('Concepto')).toBe('Venta en euros');
    expect(value('Contabilizado por')).toBe('ana@example.com');
    expect(value('Contabilizado el')).toMatch(/20\/04\/2026/);

    const table = screen.getByRole('table', { name: 'Líneas del asiento OD-2026-000003' });
    expect(within(table).getByRole('columnheader', { name: 'Moneda extranjera' })).toBeVisible();
    expect(cells(table)).toEqual([
      ['1', '57Caja', '', 'Cobro en euros', '655.957', '', '1.000,00 EUR a 655,957'],
      ['2', '701Ventas de mercaderías', '', '', '', '655.957', ''],
      ['', '', '', '655.957', '655.957', ''],
    ]);
    expect(screen.getByText('Debe y Haber cuadran.')).toBeInTheDocument();
    expect(
      screen.getByText(/Moneda extranjera: importe en esa moneda y tipo de cambio/),
    ).toBeVisible();
    expect(screen.getByRole('button', { name: 'Revertir asiento' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Asientos' })).toHaveAttribute('aria-current', 'page');
  });

  it('sin moneda extranjera: sin esa columna ni la nota; el tercero con su código', async () => {
    renderEntries(entriesWorld(), '/entries/1');
    await heading('Asiento VE-2026-000001');
    const table = screen.getByRole('table', { name: 'Líneas del asiento VE-2026-000001' });
    expect(within(table).queryByRole('columnheader', { name: 'Moneda extranjera' })).toBeNull();
    expect(cells(table)[0]).toEqual([
      '1',
      '411Clientes',
      'CLI001Construcciones Malabo SA',
      'Factura de obra',
      '1.837.500',
      '',
    ]);
    expect(value('Fecha del justificante')).toBe('10/03/2026');
    expect(screen.queryByText(/Moneda extranjera:/)).not.toBeInTheDocument();
  });

  it('lector: sin quién lo contabilizó (no se recibe) y sin «Revertir asiento»; importes en EUR', async () => {
    renderEntries(entriesWorld(), '/entries/20', '2');
    await heading('Asiento OD-2026-000001');
    expect(value('Contabilizado por')).toBeUndefined();
    expect(value('Contabilizado el')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Revertir asiento' })).not.toBeInTheDocument();
    const table = screen.getByRole('table', { name: 'Líneas del asiento OD-2026-000001' });
    expect(cells(table).at(-1)).toEqual(['', '', '', '10,50', '10,50']);
    expect(screen.getByText(/Importes en EUR\./)).toBeInTheDocument();
  });

  it('un storno no se puede revertir: aviso claro con enlace al original, sin botón', async () => {
    renderEntries(entriesWorld(), '/entries/3');
    await heading('Asiento OD-2026-000002');
    expect(
      screen.getByText(
        /Este asiento es el storno del asiento OD-2026-000001: repite sus líneas, con las mismas cuentas y columnas, y los importes en negativo para anularlo\. No se puede revertir\./,
      ),
    ).toBeInTheDocument();
    // Importes en negativo, en la misma columna que en el original y con signo menos.
    const table = screen.getByRole('table', { name: 'Líneas del asiento OD-2026-000002' });
    expect(cells(table)).toEqual([
      ['1', '57Caja', '', '', '-500.000', ''],
      ['2', '701Ventas de mercaderías', '', '', '', '-500.000'],
      ['', '', '', '-500.000', '-500.000'],
    ]);
    expect(screen.getByText('Debe y Haber cuadran.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Ver el asiento OD-2026-000001' })).toHaveAttribute(
      'href',
      '/entries/2',
    );
    expect(screen.queryByRole('button', { name: 'Revertir asiento' })).not.toBeInTheDocument();
  });

  it('reversión anterior a la 0021 (Debe y Haber intercambiados): se sigue llamando reversión', async () => {
    const world = entriesWorld();
    const legacy = defined(world.entries.entriesOf('1').find((entry) => entry.id === 3));
    const [cash, sales] = legacy.lines as [
      (typeof legacy.lines)[number],
      (typeof legacy.lines)[number],
    ];
    legacy.lines = [
      { ...cash, debit: '0.00', credit: '500000.00' },
      { ...sales, debit: '500000.00', credit: '0.00' },
    ];
    renderEntries(world, '/entries/3');
    await heading('Asiento OD-2026-000002');
    expect(
      screen.getByText(/Este asiento es la reversión del asiento OD-2026-000001/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/storno/)).not.toBeInTheDocument();
  });

  it('número de registro de otro ejercicio: se muestra con el suyo', async () => {
    const world = entriesWorld();
    world.accounting.fiscalYears.get('1')?.push(fiscalYear(2, '2025-07-01', '2025-12-31'));
    const entry = defined(world.entries.entriesOf('1').find((item) => item.id === 4));
    entry.fiscal_year = 2;
    entry.registration_number = 1;
    renderEntries(world, '/entries/4');
    await heading('Asiento OD-2026-000003');
    expect(value('Número de registro en el ejercicio')).toBe('1');
    await waitFor(() => expect(value('Ejercicio')).toBe('2025'));
  });

  it('un asiento revertido: aviso con enlace a su reversión, sin botón', async () => {
    renderEntries(entriesWorld(), '/entries/2');
    await heading('Asiento OD-2026-000001');
    expect(screen.getByText(/ya está revertido por el asiento OD-2026-000002/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Ver el asiento OD-2026-000002' })).toHaveAttribute(
      'href',
      '/entries/3',
    );
    expect(screen.queryByRole('button', { name: 'Revertir asiento' })).not.toBeInTheDocument();
  });

  it('asiento inexistente o de otra empresa: error; un id imposible no se pide', async () => {
    const { requests } = renderEntries(entriesWorld(), '/entries/20');
    expect(await screen.findByText('No se ha podido cargar el asiento.')).toBeInTheDocument();
    renderEntries(entriesWorld(), '/entries/abc');
    await waitFor(() =>
      expect(screen.getAllByText('No se ha podido cargar el asiento.')).toHaveLength(2),
    );
    expect(requests.some((r) => r.url.includes('/entries/abc'))).toBe(false);
  });
});

describe('Revertir un asiento', () => {
  async function openDialog(path = '/entries/4', number = 'OD-2026-000003') {
    const view = renderEntries(entriesWorld(), path);
    await heading(`Asiento ${number}`);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Revertir asiento' }));
    const dialog = await screen.findByRole('dialog', { name: `Revertir el asiento ${number}` });
    return { ...view, user, dialog: within(dialog) };
  }

  it('omite la corrección parcial con divisas', async () => {
    const { dialog } = await openDialog();
    expect(dialog.queryByRole('button', { name: 'Corrección parcial' })).toBeNull();
  });

  it('limita cada línea, exige equilibrio y envía las asignaciones', async () => {
    const { user, dialog, requests } = await openDialog('/entries/5', 'BQ-2026-000001');
    await user.click(dialog.getByRole('button', { name: 'Corrección parcial' }));
    const submit = dialog.getByRole('button', { name: 'Registrar corrección' });
    const change = (n: string, value: string) =>
      fireEvent.change(dialog.getByLabelText('Importe a corregir de la línea ' + n), {
        target: { value },
      });
    change('1', '100001');
    change('2', '100001');
    expect(submit).toBeDisabled();
    expect(dialog.getByRole('alert')).toHaveTextContent(/saldo de la línea/);
    change('1', '200');
    change('2', '100');
    expect(submit).toBeDisabled();
    expect(dialog.getByRole('alert')).toHaveTextContent(/deben coincidir/);
    change('2', '200');
    fireEvent.change(dialog.getByLabelText('Fecha de la reversión'), {
      target: { value: '2026-12-01' },
    });
    await user.click(submit);
    await waitFor(() =>
      expect(callsTo(requests, '/accounting/entries/5/reverse/', 'POST')).toHaveLength(1),
    );
    const [post] = callsTo(requests, '/accounting/entries/5/reverse/', 'POST');
    expect(JSON.parse(defined(post).body ?? '')).toMatchObject({
      allocations: [
        { line_no: 1, amount: '200' },
        { line_no: 2, amount: '200' },
      ],
    });
  });

  it('valida la fecha en el navegador y propone justificante y concepto', async () => {
    const { user, dialog, requests } = await openDialog();
    expect(dialog.getByLabelText('Justificante de la reversión')).toHaveValue(
      'Corrección de OD-2026-000003',
    );
    expect(dialog.getByLabelText('Concepto')).toHaveValue('Reversión del asiento OD-2026-000003');
    await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
    expect(dialog.getByText('Indica la fecha del asiento.')).toBeInTheDocument();
    expect(dialog.getByLabelText('Fecha de la reversión')).toHaveFocus();
    fireEvent.change(dialog.getByLabelText('Fecha de la reversión'), {
      target: { value: '2026-04-19' },
    });
    await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
    expect(
      dialog.getByText('La reversión no puede tener fecha anterior al asiento (20/04/2026).'),
    ).toBeInTheDocument();
    fireEvent.change(dialog.getByLabelText('Fecha de la reversión'), {
      target: { value: '2026-12-10' },
    });
    await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
    expect(
      dialog.getByText('La fecha no puede ser posterior a hoy (09/12/2026).'),
    ).toBeInTheDocument();
    expect(callsTo(requests, '/accounting/entries/4/reverse/', 'POST')).toHaveLength(0);
  });

  it('explica el storno: mismas cuentas y columnas, importes en negativo (sin «intercambiados»)', async () => {
    const { dialog } = await openDialog();
    expect(
      dialog.getByText(
        'Se contabilizará en el diario OD un storno del asiento OD-2026-000003: un asiento nuevo con las mismas cuentas, en las mismas columnas del Debe y del Haber, y todos los importes en negativo, que lo anula. La reversión no se puede deshacer.',
      ),
    ).toBeInTheDocument();
    expect(dialog.queryByText(/intercambiad/)).not.toBeInTheDocument();
  });

  it('sin storno en otro ejercicio: la fecha no pasa del fin del ejercicio del asiento', async () => {
    vi.setSystemTime(new Date('2027-01-10T10:00:00Z'));
    const world = entriesWorld();
    world.accounting.fiscalYears.get('1')?.push(fiscalYear(2, '2027-01-01', '2027-12-31'));
    const { requests } = renderEntries(world, '/entries/4');
    await heading('Asiento OD-2026-000003');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Revertir asiento' }));
    const dialog = within(await screen.findByRole('dialog'));
    const field = dialog.getByLabelText('Fecha de la reversión');
    await waitFor(() =>
      expect(field).toHaveAccessibleDescription(/y el 31\/12\/2026, fin de su ejercicio/),
    );
    // El calendario no deja pasar del fin del ejercicio (antes, `max` del campo nativo).
    await user.click(
      within(field.parentElement as HTMLElement).getByRole('button', {
        name: 'Abrir el calendario',
      }),
    );
    const calendar = within(screen.getByRole('dialog', { name: 'Calendario' }));
    expect(calendar.getByRole('grid')).toHaveAccessibleName(/diciembre 2026/);
    expect(calendar.getByRole('button', { name: /, 31 de diciembre de 2026/ })).toBeEnabled();
    expect(calendar.getByRole('button', { name: 'Ir al mes siguiente' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    expect(calendar.getByRole('button', { name: 'Hoy' })).toBeDisabled();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog', { name: 'Calendario' })).not.toBeInTheDocument();
    expect(field).toHaveFocus();
    // Escrita a mano, también se rechaza.
    fireEvent.change(field, { target: { value: '05/01/2027' } });
    fireEvent.blur(field);
    expect(field).toHaveAccessibleDescription(/La fecha no puede ser posterior al 31\/12\/2026\./);
    await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
    expect(
      dialog.getByText(
        /El asiento es del ejercicio que terminó el 31\/12\/2026: no se puede corregir con un storno en otro ejercicio/,
      ),
    ).toBeInTheDocument();
    expect(callsTo(requests, '/accounting/entries/4/reverse/', 'POST')).toHaveLength(0);
  });

  it('revierte con Idempotency-Key y enlaza la reversión; el asiento pasa a «revertido»', async () => {
    const { user, dialog, requests } = await openDialog();
    fireEvent.change(dialog.getByLabelText('Fecha de la reversión'), {
      target: { value: '2026-12-01' },
    });
    await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
    expect(
      await screen.findByText(/Asiento OD-2026-000003 revertido con el asiento OD-2026-000004\./),
    ).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    const [post] = callsTo(requests, '/accounting/entries/4/reverse/', 'POST');
    expect(JSON.parse(defined(post).body ?? '')).toEqual({
      date: '2026-12-01',
      document_reference: 'Corrección de OD-2026-000003',
      description: 'Reversión del asiento OD-2026-000003',
    });
    expect(defined(post).headers['idempotency-key']).toMatch(/.+/);
    const [link] = screen.getAllByRole('link', { name: 'Ver el asiento OD-2026-000004' });
    expect(defined(link).getAttribute('href')).toMatch(/^\/entries\/\d+$/);
    expect(
      await screen.findByText(/ya está revertido por el asiento OD-2026-000004/),
    ).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Revertir asiento' })).not.toBeInTheDocument();
  });

  it('asiento de factura: el servidor lo rechaza y se muestra su motivo', async () => {
    const { user, dialog } = await openDialog('/entries/1', 'VE-2026-000001');
    expect(dialog.getByText(/una factura se corrige con un abono/)).toBeInTheDocument();
    fireEvent.change(dialog.getByLabelText('Fecha de la reversión'), {
      target: { value: '2026-12-01' },
    });
    await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
    expect(
      await dialog.findByText(/es el de la factura FV-2026-000001: no se revierte/),
    ).toBeInTheDocument();
    expect(dialog.getByText('No se ha podido contabilizar el asiento.')).toBeInTheDocument();
  });

  it('periodo bloqueado: el error del servidor va bajo la fecha', async () => {
    const world = entriesWorld();
    const april = defined(world.accounting.fiscalYears.get('1')?.[0]?.periods[3]);
    april.status = 'locked';
    renderEntries(world, '/entries/4');
    await heading('Asiento OD-2026-000003');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Revertir asiento' }));
    const dialog = within(await screen.findByRole('dialog'));
    fireEvent.change(dialog.getByLabelText('Fecha de la reversión'), {
      target: { value: '2026-04-25' },
    });
    await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
    const field = dialog.getByLabelText('Fecha de la reversión');
    await waitFor(() =>
      expect(field).toHaveAccessibleDescription(
        /el periodo del 2026-04-01 al 2026-04-30 está bloqueado/,
      ),
    );
  });

  it('corte de red: el reintento lleva la misma clave y no crea dos reversiones', async () => {
    const world = entriesWorld();
    const routes = world.entries.routes();
    let posts = 0;
    const { requests } = renderEntries(world, '/entries/4', '1', {
      '/accounting/entries/*/*/': (request) => {
        const response = defined(routes['/accounting/entries/*/*/'])(request);
        posts += 1;
        if (posts === 1) throw new TypeError('Failed to fetch');
        return response;
      },
    });
    await heading('Asiento OD-2026-000003');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Revertir asiento' }));
    const dialog = within(await screen.findByRole('dialog'));
    fireEvent.change(dialog.getByLabelText('Fecha de la reversión'), {
      target: { value: '2026-12-01' },
    });
    await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
    expect(await dialog.findByText(/No hay conexión con el servidor/)).toBeInTheDocument();
    await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
    expect(await screen.findByText(/revertido con el asiento OD-2026-000004/)).toBeInTheDocument();
    const keys = callsTo(requests, '/accounting/entries/4/reverse/', 'POST').map(
      (r) => r.headers['idempotency-key'],
    );
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBe(keys[1]);
    expect(world.entries.entriesOf('1').filter((e) => e.reversal_of === 4)).toHaveLength(1);
  });
});

describe('Detalle en francés', () => {
  it('ninguna clave sin traducir ni texto en español, también en el diálogo', async () => {
    await i18n.changeLanguage('fr');
    renderEntries(entriesWorld(), '/entries/4');
    await heading('Écriture OD-2026-000003');
    assertFrench('detalle del asiento');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Contrepasser l’écriture' }));
    await screen.findByRole('dialog');
    assertFrench('diálogo de reversión');
  });
});
