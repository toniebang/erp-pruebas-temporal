import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { assertFrench } from '../test/assertFrench';
import { alfaEntries, entriesWorld } from '../test/entryFixtures';
import { json } from '../test/fakeApi';
import { callsTo, renderEntries } from '../test/renderEntries';

const table = () => screen.findByRole('table', { name: 'Asientos de la empresa' });

function rows(tableElement: HTMLElement): string[][] {
  return within(tableElement)
    .getAllByRole('row')
    .slice(1)
    .map((row) =>
      within(row)
        .getAllByRole('cell')
        .flatMap((cell, index) =>
          index === 0
            ? [
                cell.querySelector('a')?.textContent ?? '',
                cell.querySelector('small')?.textContent ?? '',
              ]
            : [cell.textContent],
        ),
    );
}

const listParams = (requests: Parameters<typeof callsTo>[0]) =>
  callsTo(requests, '/accounting/entries/').map((r) => r.url.split('?')[1] ?? '');

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-09T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Asientos: lista', () => {
  it('número, registro, fecha, diario, concepto, justificante, líneas y reversiones con enlace', async () => {
    renderEntries(entriesWorld(), '/entries');
    const list = await table();
    // El número de registro va con su ejercicio (vuelve a 1 en cada uno, migración 0021).
    await waitFor(() => expect(rows(list)[0]?.[1]).toBe('BQ · Registro 5 · ejercicio 2026'));
    expect(rows(list)).toEqual([
      [
        'BQ-2026-000001',
        'BQ · Registro 5 · ejercicio 2026',
        '05/05/2026',
        'Traspaso del banco',
        'BQ-55',
        '2',
        '—',
        'Confirmado',
      ],
      [
        'OD-2026-000001',
        'OD · Registro 2 · ejercicio 2026',
        '15/03/2026',
        'Venta al contado',
        'TK-15',
        '2',
        '—',
        'Revertido por OD-2026-000002',
      ],
      [
        'OD-2026-000002',
        'OD · Registro 3 · ejercicio 2026',
        '02/04/2026',
        'Reversión del asiento OD-2026-000001',
        'Corrección de OD-2026-000001',
        '2',
        '—',
        'Reversión de OD-2026-000001',
      ],
      [
        'OD-2026-000003',
        'OD · Registro 4 · ejercicio 2026',
        '20/04/2026',
        'Venta en euros',
        'TK-EUR-1',
        '2',
        '—',
        'Confirmado',
      ],
      [
        'VE-2026-000001',
        'VE · Registro 1 · ejercicio 2026',
        '10/03/2026',
        'Factura FV-2026-000001',
        'FV-2026-000001',
        '2',
        '—',
        'Confirmado',
      ],
    ]);
    expect(screen.getByText('5 asientos.')).toBeInTheDocument();
    expect(within(list).getByRole('link', { name: 'OD-2026-000003' })).toHaveAttribute(
      'href',
      '/entries/4',
    );
    expect(
      within(list).getByRole('link', { name: 'Revertido por OD-2026-000002' }),
    ).toHaveAttribute('href', '/entries/3');
    expect(within(list).getByRole('link', { name: 'Reversión de OD-2026-000001' })).toHaveAttribute(
      'href',
      '/entries/2',
    );
    expect(screen.getByRole('link', { name: 'Asientos' })).toHaveAttribute('aria-current', 'page');
  });

  it('filtra por fechas (opcionales) y cambia el orden en el servidor', async () => {
    const { requests } = renderEntries(entriesWorld(), '/entries');
    await table();
    expect(listParams(requests)).toEqual(['page=1']);
    fireEvent.change(screen.getByLabelText('Desde'), { target: { value: '15/03/2026' } });
    fireEvent.change(screen.getByLabelText('Hasta'), { target: { value: '20/04/2026' } });
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Ver periodo' }));
    await screen.findByText('3 asientos.');
    expect(listParams(requests).at(-1)).toBe('date_from=2026-03-15&date_to=2026-04-20&page=1');
    await user.selectOptions(screen.getByLabelText('Orden'), 'Por fecha');
    await waitFor(() =>
      expect(listParams(requests).at(-1)).toBe(
        'date_from=2026-03-15&date_to=2026-04-20&order=date&page=1',
      ),
    );
    // Solo «Hasta»: sin límite inicial.
    fireEvent.change(screen.getByLabelText('Desde'), { target: { value: '' } });
    await user.click(screen.getByRole('button', { name: 'Ver periodo' }));
    await waitFor(() =>
      expect(listParams(requests).at(-1)).toBe('date_to=2026-04-20&order=date&page=1'),
    );
  });

  it('periodo sin asientos: mensaje claro, sin tabla; fecha final anterior: error sin petición', async () => {
    const { requests } = renderEntries(entriesWorld(), '/entries');
    await table();
    fireEvent.change(screen.getByLabelText('Desde'), { target: { value: '01/06/2026' } });
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Ver periodo' }));
    expect(await screen.findByText(/Ningún asiento coincide/)).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    const before = requests.length;
    fireEvent.change(screen.getByLabelText('Hasta'), { target: { value: '01/05/2026' } });
    await user.click(screen.getByRole('button', { name: 'Ver periodo' }));
    expect(
      await screen.findByText('La fecha final no puede ser anterior a la inicial.'),
    ).toBeInTheDocument();
    expect(requests.length).toBe(before);
  });

  it('pagina en el servidor: «Página siguiente» pide la 2', async () => {
    const world = entriesWorld();
    world.entries.pageSize = 2;
    const { requests } = renderEntries(world, '/entries');
    const list = await table();
    expect(rows(list)).toHaveLength(2);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Página siguiente' }));
    await waitFor(() => expect(listParams(requests).at(-1)).toBe('page=2'));
    await waitFor(() => expect(rows(screen.getByRole('table'))[0]?.[0]).toBe('OD-2026-000002'));
  });

  it('administrador: «Nuevo asiento» abre el formulario', async () => {
    renderEntries(entriesWorld(), '/entries');
    await table();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Nuevo asiento' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Nuevo asiento' }),
    ).toBeInTheDocument();
  });

  it('lector: ve los asientos de su empresa, sin «Nuevo asiento»', async () => {
    renderEntries(entriesWorld(), '/entries', '2');
    const list = await table();
    expect(rows(list).map((row) => row[0])).toEqual(['OD-2026-000001']);
    expect(within(list).getByText('Petite vente')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Nuevo asiento' })).not.toBeInTheDocument();
  });

  it('empresa sin asientos: explicación y botón solo para quien puede contabilizar', async () => {
    renderEntries(entriesWorld(undefined, { alfa: [] }), '/entries');
    expect(
      await screen.findByRole('heading', { name: 'Todavía no hay asientos' }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Nuevo asiento' })).toHaveLength(2);
  });

  it('error al cargar (429): aviso con «Reintentar», sin tabla', async () => {
    renderEntries(entriesWorld(), '/entries', '1', {
      '/accounting/entries/': () => json({ detail: 'Demasiadas peticiones.' }, 429),
    });
    expect(await screen.findByText('No se han podido cargar los asientos.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reintentar' })).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });
});

describe('Asientos en francés', () => {
  it('ninguna clave sin traducir ni texto en español', async () => {
    await i18n.changeLanguage('fr');
    // Sin la reversión 3: su concepto y su justificante son datos escritos en español.
    const alfa = alfaEntries().filter((entry) => entry.id !== 3);
    renderEntries(entriesWorld(undefined, { alfa }), '/entries');
    await screen.findByRole('table', { name: 'Écritures de l’entreprise' });
    expect(
      screen.getByRole('link', { name: 'Contrepassée par OD-2026-000002' }),
    ).toBeInTheDocument();
    assertFrench('lista de asientos');
  });
});

it('combina el mes contable y la búsqueda por justificante en el servidor', async () => {
  const { requests } = renderEntries(entriesWorld(), '/entries');
  await table();
  const user = userEvent.setup();
  const march = await screen.findByRole('option', { name: /marzo.*2026/i });
  await user.selectOptions(screen.getByLabelText('Todos los meses'), march);
  await screen.findByText('2 asientos.');
  await user.type(screen.getByRole('searchbox'), 'tk-15');
  await waitFor(() => expect(rows(screen.getByRole('table'))).toHaveLength(1));
  expect(listParams(requests).at(-1)).toBe(
    'date_from=2026-03-01&date_to=2026-03-31&search=tk-15&page=1',
  );
  expect(screen.getByRole('link', { name: 'OD-2026-000001' })).toBeVisible();
});

it('permite filtrar y retomar un borrador sin contabilizarlo', async () => {
  renderEntries(entriesWorld(), '/entries/new');
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText('Justificante', { exact: true }), 'LOCAL-03');
  await user.click(screen.getByRole('link', { name: 'Volver a la lista de asientos' }));
  await table();
  await user.click(screen.getByRole('button', { name: /Confirmado 5/ }));
  expect(screen.queryByText('LOCAL-03')).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: /Borrador 1/ }));
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  await user.click(screen.getByRole('link', { name: /Retomar borrador/ }));
  expect(await screen.findByLabelText('Justificante', { exact: true })).toHaveValue('LOCAL-03');
});
