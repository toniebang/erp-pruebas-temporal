/**
 * Pruebas adversariales de «Libro diario» y «Centralización mensual»: parámetros de la
 * URL raros, periodos no válidos o vacíos, paginación en los bordes, meses parciales y
 * diarios desactivados, y errores del servidor sin bucles.
 */
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { entriesWorld } from '../test/entryFixtures';
import { json, type RecordedRequest } from '../test/fakeApi';
import { callsTo, renderEntries } from '../test/renderEntries';

const reportCalls = (requests: RecordedRequest[], report: string) =>
  callsTo(requests, `/accounting/reports/${report}/`);
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

async function setPeriod(from: string, to: string) {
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

describe('Libro diario: parámetros de la URL', () => {
  it('?tab desconocido, vacío o con mayúsculas: se abre el libro diario', async () => {
    for (const query of ['?tab=desconocido', '?tab=', '?tab=CENTRALIZATION', '?tab=%00']) {
      const view = renderEntries(entriesWorld(), `/journal${query}`);
      expect(
        await screen.findByRole('table', { name: /^Libro diario del/ }),
        query,
      ).toBeInTheDocument();
      expect(screen.getByRole('tab', { name: 'Libro diario' })).toHaveAttribute(
        'aria-selected',
        'true',
      );
      expect(reportCalls(view.requests, 'centralization')).toHaveLength(0);
      view.unmount();
    }
  });

  it('?tab repetido: manda el primero y no se rompe', async () => {
    const { requests } = renderEntries(entriesWorld(), '/journal?tab=centralization&tab=general');
    expect(
      await screen.findByRole('table', { name: /^Centralización mensual del/ }),
    ).toBeInTheDocument();
    expect(reportCalls(requests, 'general-journal')).toHaveLength(0);
  });

  it('parámetros de fecha en la URL se ignoran: el periodo es el del servidor', async () => {
    const { requests } = renderEntries(
      entriesWorld(),
      '/journal?date_from=2026-99-99&date_to=nada&page=-3',
    );
    await screen.findByRole('table', { name: /^Libro diario del 01\/01\/2026 al 09\/12\/2026/ });
    expect(reportCalls(requests, 'general-journal').map((r) => r.url.split('?')[1])).toEqual([
      'order=date&page=1',
    ]);
  });
});

describe('Libro diario: periodo', () => {
  it('fechas imposibles o al revés: error junto al campo y ninguna petición nueva', async () => {
    const { requests } = renderEntries(entriesWorld(), '/journal');
    await screen.findByRole('table', { name: /^Libro diario del/ });
    const before = reportCalls(requests, 'general-journal').length;
    await setPeriod('30/02/2026', '01/03/2026');
    expect(screen.getByLabelText('Desde')).toHaveAccessibleDescription(
      /Elige una fecha válida del calendario\.$/,
    );
    await setPeriod('01/12/2026', '30/11/2026');
    expect(screen.getByLabelText('Hasta')).toHaveAccessibleDescription(
      /La fecha final no puede ser anterior a la inicial\.$/,
    );
    await setPeriod('', '2026-11-30');
    expect(screen.getByLabelText('Desde')).toHaveAttribute('aria-invalid', 'true');
    expect(reportCalls(requests, 'general-journal')).toHaveLength(before);
  });

  it('periodo de un solo día sin asientos y periodo de otro año: mensaje claro, sin tabla vacía', async () => {
    renderEntries(entriesWorld(), '/journal');
    await screen.findByRole('table', { name: /^Libro diario del/ });
    await setPeriod('2026-03-11', '2026-03-11');
    expect(
      await screen.findByText('No hay asientos entre el 11/03/2026 y el 11/03/2026.'),
    ).toBeVisible();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    await setPeriod('2025-01-01', '2025-12-31');
    expect(
      await screen.findByText('No hay asientos entre el 01/01/2025 y el 31/12/2025.'),
    ).toBeVisible();
  });

  it('última página: «Página siguiente» desactivado; al cambiar el orden vuelve a la 1', async () => {
    const world = entriesWorld();
    world.entries.reportPageSize = 2;
    const { requests } = renderEntries(world, '/journal');
    await screen.findByRole('table', { name: /^Libro diario del/ });
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Página siguiente' }));
    await screen.findByText('Página 2 de 3');
    await user.click(screen.getByRole('button', { name: 'Página siguiente' }));
    await screen.findByText('Página 3 de 3');
    expect(screen.getByRole('button', { name: 'Página siguiente' })).toBeDisabled();
    await user.selectOptions(screen.getByLabelText('Orden'), 'Por ejercicio y número de registro');
    await waitFor(() =>
      expect(reportCalls(requests, 'general-journal').at(-1)?.url).toContain(
        'order=registration&page=1',
      ),
    );
  });

  it('página que ya no existe (404) o 503: aviso, sin bucle de peticiones', async () => {
    for (const status of [404, 503]) {
      const view = renderEntries(entriesWorld(), '/journal', '1', {
        '/accounting/reports/general-journal/': () =>
          json({ detail: status === 404 ? 'Página inválida.' : 'Ocupado.' }, status),
      });
      expect(
        await screen.findByText('No se ha podido cargar el libro diario.', { exact: false }),
      ).toBeInTheDocument();
      await wait(300);
      expect(reportCalls(view.requests, 'general-journal')).toHaveLength(1);
      view.unmount();
    }
  });
});

describe('Centralización: meses parciales, diarios desactivados y periodo vacío', () => {
  it('un mes completo no se marca como incompleto', async () => {
    renderEntries(entriesWorld(), '/journal?tab=centralization');
    await screen.findByRole('table', { name: /^Centralización mensual del/ });
    await setPeriod('2026-03-01', '2026-03-31');
    const months = await screen.findByRole('table', {
      name: 'Centralización mensual del 01/03/2026 al 31/03/2026',
    });
    expect(within(months).queryByText('mes incompleto')).not.toBeInTheDocument();
  });

  it('un solo día: mes incompleto; el diario desactivado (BQ) se muestra marcado', async () => {
    renderEntries(entriesWorld(), '/journal?tab=centralization');
    await screen.findByRole('table', { name: /^Centralización mensual del/ });
    await setPeriod('2026-05-05', '2026-05-05');
    const months = await screen.findByRole('table', {
      name: 'Centralización mensual del 05/05/2026 al 05/05/2026',
    });
    expect(within(months).getAllByText('mes incompleto')).toHaveLength(1);
    expect(within(months).getByText('desactivado')).toBeInTheDocument();
    expect(months.textContent).toContain('100.000');
  });

  it('periodo sin movimientos: mensaje claro y ninguna tabla', async () => {
    renderEntries(entriesWorld(), '/journal?tab=centralization');
    await screen.findByRole('table', { name: /^Centralización mensual del/ });
    await setPeriod('2026-06-01', '2026-06-30');
    expect(
      await screen.findByText('No hay movimientos entre el 01/06/2026 y el 30/06/2026.'),
    ).toBeVisible();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('el periodo elegido se conserva al cambiar de pestaña', async () => {
    const { requests } = renderEntries(entriesWorld(), '/journal');
    await screen.findByRole('table', { name: /^Libro diario del/ });
    await setPeriod('2026-03-01', '2026-04-30');
    await screen.findByRole('table', { name: 'Libro diario del 01/03/2026 al 30/04/2026' });
    await userEvent.setup().click(screen.getByRole('tab', { name: 'Centralización mensual' }));
    await screen.findByRole('table', {
      name: 'Centralización mensual del 01/03/2026 al 30/04/2026',
    });
    expect(reportCalls(requests, 'centralization').at(-1)?.url).toContain(
      'date_from=2026-03-01&date_to=2026-04-30',
    );
  });
});
