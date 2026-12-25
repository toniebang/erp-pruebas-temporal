import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { assertFrench } from '../test/assertFrench';
import { entriesWorld } from '../test/entryFixtures';
import { type RecordedRequest } from '../test/fakeApi';
import { callsTo, renderEntries } from '../test/renderEntries';

const paramsOf = (requests: RecordedRequest[], report: string) =>
  callsTo(requests, `/accounting/reports/${report}/`).map((r) => r.url.split('?')[1] ?? '');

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

async function applyPeriod(from: string, to: string) {
  fireEvent.change(screen.getByLabelText('Desde'), { target: { value: from } });
  fireEvent.change(screen.getByLabelText('Hasta'), { target: { value: to } });
  await userEvent.setup().click(screen.getByRole('button', { name: 'Ver periodo' }));
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-09T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Libro diario', () => {
  it('periodo por defecto del servidor (1 de enero a hoy), foto fija y totales del periodo', async () => {
    const { requests } = renderEntries(entriesWorld(), '/journal');
    const table = await screen.findByRole('table', {
      name: 'Libro diario del 01/01/2026 al 09/12/2026',
    });
    expect(paramsOf(requests, 'general-journal')).toEqual(['order=date&page=1']);
    expect(
      screen.getByText('Periodo: del 01/01/2026 al 09/12/2026, ambos incluidos.'),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        /^Incluye los asientos contabilizados hasta el nº 5 de la numeración general de la empresa; generado el 09\/12\/2026/,
      ),
    ).toBeVisible();
    expect(screen.getByLabelText('Desde')).toHaveValue('01/01/2026');
    expect(screen.getByLabelText('Hasta')).toHaveValue('09/12/2026');
    const rows = cells(table);
    // Cabecera del primer asiento (por fecha) y sus dos líneas.
    expect(rows[0]?.join('|')).toContain('VE-2026-000001');
    // Número de registro con su ejercicio (vuelve a 1 en cada uno).
    await waitFor(() =>
      expect(cells(table)[0]?.join('|')).toContain('Registro 1 · ejercicio 2026'),
    );
    expect(rows[1]?.join('|')).toContain('1.837.500');
    // El asiento 3 es un storno: se dice y sus importes van en negativo en su columna.
    expect(within(table).getByText('Storno de OD-2026-000001')).toBeInTheDocument();
    const storno = rows.findIndex((row) => row.join('|').includes('OD-2026-000002'));
    expect(rows[storno + 1]?.filter(Boolean).at(-1)).toBe('-500.000');
    expect(rows[storno + 2]?.filter(Boolean).at(-1)).toBe('-500.000');
    // Los totales del servidor restan el storno en su columna.
    expect(rows.at(-1)?.filter(Boolean)).toEqual(['2.593.457', '2.593.457']);
    expect(
      screen.getByText(/Los importes en negativo son stornos: restan en su columna\./),
    ).toBeVisible();
    expect(screen.getByText(/Importes en XAF\. Los totales son de todo el periodo/)).toBeVisible();
    expect(screen.getByRole('link', { name: 'Libro diario' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });

  it('orden por número de registro, periodo elegido y periodo vacío', async () => {
    const { requests } = renderEntries(entriesWorld(), '/journal');
    await screen.findByRole('table', { name: /^Libro diario del/ });
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText('Orden'), 'Por ejercicio y número de registro');
    await waitFor(() =>
      expect(paramsOf(requests, 'general-journal').at(-1)).toBe('order=registration&page=1'),
    );
    await applyPeriod('2026-06-01', '2026-06-30');
    expect(
      await screen.findByText('No hay asientos entre el 01/06/2026 y el 30/06/2026.'),
    ).toBeVisible();
    // El orden elegido se conserva al cambiar de periodo (y se exporta con él).
    expect(paramsOf(requests, 'general-journal').at(-1)).toBe(
      'date_from=2026-06-01&date_to=2026-06-30&order=registration&page=1',
    );
    expect(screen.getByLabelText('Orden')).toHaveValue('registration');
  });

  it('periodos rápidos: «Mes pasado» aplica el mes completo y queda marcado', async () => {
    const { requests } = renderEntries(entriesWorld(), '/journal');
    await screen.findByRole('table', { name: /^Libro diario del/ });
    const user = userEvent.setup();
    const presets = () => screen.getByRole('combobox', { name: 'Periodos rápidos' });
    await user.selectOptions(presets(), 'Mes pasado');
    await waitFor(() =>
      expect(paramsOf(requests, 'general-journal').at(-1)).toBe(
        'date_from=2026-11-01&date_to=2026-11-30&order=date&page=1',
      ),
    );
    expect(presets()).toHaveDisplayValue('Mes pasado');
    expect(screen.getByLabelText('Desde')).toHaveValue('01/11/2026');
    expect(screen.getByLabelText('Hasta')).toHaveValue('30/11/2026');
  });

  it('pagina por asientos en el servidor', async () => {
    const world = entriesWorld();
    world.entries.reportPageSize = 2;
    const { requests } = renderEntries(world, '/journal');
    await screen.findByRole('table', { name: /^Libro diario del/ });
    expect(screen.getByText('Página 1 de 3')).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Página siguiente' }));
    await waitFor(() =>
      expect(paramsOf(requests, 'general-journal').at(-1)).toBe('order=date&page=2'),
    );
    expect(await screen.findByText('Página 2 de 3')).toBeInTheDocument();
    // Los totales siguen siendo los de todo el periodo.
    expect(cells(screen.getByRole('table')).at(-1)?.filter(Boolean)).toEqual([
      '2.593.457',
      '2.593.457',
    ]);
  });
});

describe('Centralización mensual', () => {
  it('pestaña en la URL; meses con sus diarios, mes incompleto y diario desactivado', async () => {
    const { requests } = renderEntries(entriesWorld(), '/journal');
    await screen.findByRole('table', { name: /^Libro diario del/ });
    const user = userEvent.setup();
    await user.click(screen.getByRole('tab', { name: 'Centralización mensual' }));
    const byJournal = await screen.findByRole('table', {
      name: 'Total por diario del 01/01/2026 al 09/12/2026',
    });
    expect(paramsOf(requests, 'centralization')).toEqual(['']);
    expect(within(byJournal).getByText('desactivado')).toBeInTheDocument();
    expect(cells(byJournal).at(-1)?.filter(Boolean)).toEqual(['2.593.457', '2.593.457']);

    await applyPeriod('2026-03-12', '2026-04-30');
    const months = await screen.findByRole('table', {
      name: 'Centralización mensual del 12/03/2026 al 30/04/2026',
    });
    expect(paramsOf(requests, 'centralization').at(-1)).toBe(
      'date_from=2026-03-12&date_to=2026-04-30',
    );
    expect(within(months).getAllByText('mes incompleto')).toHaveLength(1);
    // Abril: storno de −500.000 y cobro de 655.957.
    expect(months.textContent).toContain('155.957');
    expect(
      screen.getByText(/«Mes incompleto»: el periodo elegido no cubre el mes entero/),
    ).toBeVisible();
  });

  it('abre directamente con ?tab=centralization', async () => {
    renderEntries(entriesWorld(), '/journal?tab=centralization');
    expect(
      await screen.findByRole('table', { name: /^Centralización mensual del/ }),
    ).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Centralización mensual' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });
});

describe('Libro diario en francés', () => {
  it('ninguna clave sin traducir ni texto en español en las dos pestañas', async () => {
    await i18n.changeLanguage('fr');
    // Sin la reversión 3: su concepto es un dato escrito en español.
    const world = entriesWorld();
    world.entries.entries.set(
      '1',
      world.entries.entriesOf('1').filter((entry) => entry.id !== 3),
    );
    renderEntries(world, '/journal');
    await screen.findByRole('table', { name: /^Journal général du/ });
    assertFrench('libro diario');
    const user = userEvent.setup();
    await user.click(screen.getByRole('tab', { name: 'Centralisation mensuelle' }));
    await screen.findByRole('table', { name: /^Centralisation mensuelle du/ });
    assertFrench('centralización');
  });
});
