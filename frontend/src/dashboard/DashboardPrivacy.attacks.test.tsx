/**
 * Pruebas de ataque de la interfaz del dashboard (función C): con las cifras ocultas no
 * queda ningún importe en el DOM (ni en atributos), el atajo solo responde a
 * Ctrl/Cmd+Mayús+H, la preferencia recordada resiste valores extraños y un
 * almacenamiento que falla, y una respuesta incoherente no pinta cifras.
 */
import { fireEvent, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { activityItem, closeStatusBody, dashboardBody } from '../test/dashboardFixtures';
import { json, meBody, type RecordedRequest } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';
import { DASHBOARD_HIDDEN_STORAGE_KEY } from './usePrivacyMode';

type Handler = (request: RecordedRequest) => Response;

function routes(role: 'admin' | 'accountant', extra: Record<string, Handler> = {}) {
  return {
    '/auth/refresh/': () => json({ access: 'R1' }),
    '/me/': () => json({ ...meBody('1', role), can_view_dashboard: true }),
    '/accounting/fiscal-years/': () => json({ count: 0, next: null, previous: null, results: [] }),
    '/accounting/fiscal-years/*/close-status/': () => json(closeStatusBody()),
    '/dashboard/': () => json(dashboardBody()),
    '/dashboard/activity/': () => json({ results: [activityItem(5)], next_before: null }),
    ...extra,
  };
}

/** Importes de la respuesta de prueba, con y sin formato. */
const AMOUNTS = ['23000000', '23.000.000', '50.000.000', '30.000.000', '5.000.000', '1.500.000'];

function expectNoAmountsInDom() {
  const html = document.body.innerHTML;
  for (const amount of AMOUNTS) expect(html).not.toContain(amount);
  expect(html).not.toContain('FV-2026-000005');
}

const kpiList = () => screen.queryByRole('list', { name: 'Cifras del ejercicio' });

afterEach(() => {
  vi.restoreAllMocks();
});

describe('ocultar cifras: nada en el DOM', () => {
  it('si se dejó oculto, arranca oculto y ningún importe llega al DOM, ni en atributos', async () => {
    localStorage.setItem(DASHBOARD_HIDDEN_STORAGE_KEY, '1');
    renderApp(routes('admin'), '/inicio');
    expect(await screen.findByRole('button', { name: /Mostrar cifras/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await screen.findByRole('region', { name: 'Últimos asientos' });
    expectNoAmountsInDom();
    expect(kpiList()).toBeNull();
    const activity = screen.getByRole('complementary', { name: 'Actividad del equipo' });
    expect(within(activity).getByText('Cifras ocultas')).toBeInTheDocument();
  });

  it('mostrar y volver a ocultar elimina otra vez los importes', async () => {
    localStorage.setItem(DASHBOARD_HIDDEN_STORAGE_KEY, '1');
    renderApp(routes('admin'), '/inicio');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /Mostrar cifras/ }));
    expect(await screen.findByRole('list', { name: 'Cifras del ejercicio' })).toBeInTheDocument();
    expect(document.body.innerHTML).toContain('23.000.000');
    await user.click(screen.getByRole('button', { name: /Ocultar cifras/ }));
    expectNoAmountsInDom();
  });
});

describe('preferencia recordada', () => {
  it.each(['true', '0', 'hidden', ' 1', ''])(
    'un valor extraño (%j) no oculta: solo "1" oculta',
    async (value) => {
      localStorage.setItem(DASHBOARD_HIDDEN_STORAGE_KEY, value);
      renderApp(routes('accountant'), '/inicio');
      expect(await screen.findByRole('list', { name: 'Cifras del ejercicio' })).toBeInTheDocument();
    },
  );

  it('si el almacenamiento falla, arranca visible y el botón sigue funcionando', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('bloqueado', 'SecurityError');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('lleno', 'QuotaExceededError');
    });
    renderApp(routes('accountant'), '/inicio');
    expect(await screen.findByRole('list', { name: 'Cifras del ejercicio' })).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole('button', { name: /Ocultar cifras/ }));
    expect(kpiList()).toBeNull();
    expectNoAmountsInDom();
  });
});

describe('atajo Ctrl+Mayús+H', () => {
  it('con Alt o sin Ctrl no es el atajo; con Cmd (macOS) sí', async () => {
    renderApp(routes('accountant'), '/inicio');
    await screen.findByRole('list', { name: 'Cifras del ejercicio' });
    for (const init of [
      { key: 'H', ctrlKey: true, shiftKey: true, altKey: true },
      { key: 'H', shiftKey: true },
      { key: 'J', ctrlKey: true, shiftKey: true },
    ]) {
      const event = new KeyboardEvent('keydown', { ...init, bubbles: true, cancelable: true });
      fireEvent(window, event);
      expect(event.defaultPrevented).toBe(false);
      expect(kpiList()).not.toBeNull();
    }
    fireEvent.keyDown(window, { key: 'H', metaKey: true, shiftKey: true });
    expect(kpiList()).toBeNull();
    expect(localStorage.getItem(DASHBOARD_HIDDEN_STORAGE_KEY)).toBe('1');
  });
});

describe('respuestas incoherentes', () => {
  it('un dashboard que no cuadra muestra el error y ninguna cifra', async () => {
    const body = dashboardBody();
    body.kpis.result.amount = '20000000'; // no es productos − cargas + clase 8
    renderApp(routes('accountant', { '/dashboard/': () => json(body) }), '/inicio');
    expect(
      await screen.findByText('No se han podido cargar las cifras del dashboard.'),
    ).toBeInTheDocument();
    expect(kpiList()).toBeNull();
    expect(document.body.innerHTML).not.toContain('20.000.000');
  });

  it('un grupo de un dígito («6») rompe el contrato y no se pinta', async () => {
    const body = dashboardBody();
    body.expenses_by_nature.groups[5] = { code: '6', name: 'Cargas', amount: '1500000' };
    renderApp(routes('accountant', { '/dashboard/': () => json(body) }), '/inicio');
    expect(
      await screen.findByText('No se han podido cargar las cifras del dashboard.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: /Gastos del ejercicio/ })).toBeNull();
  });

  it('«Resto» de la cuenta «6» sin grupos se pinta con su total', async () => {
    const body = dashboardBody();
    body.expenses_by_nature.groups = [];
    body.expenses_by_nature.others = '30000000';
    body.expenses_by_nature.others_count = 1;
    renderApp(routes('accountant', { '/dashboard/': () => json(body) }), '/inicio');
    const nature = await screen.findByRole('table', {
      name: 'Gastos del ejercicio por grupo, en XAF',
    });
    expect(nature).toHaveTextContent('Resto (1 grupo)');
    expect(nature).toHaveTextContent('30.000.000');
  });

  it('un grupo sin nombre en el plan se rotula sin romper', async () => {
    const body = dashboardBody();
    body.expenses_by_nature.groups[1] = { code: '66', name: '', amount: '7000000' };
    renderApp(routes('accountant', { '/dashboard/': () => json(body) }), '/inicio');
    const nature = await screen.findByRole('table', {
      name: 'Gastos del ejercicio por grupo, en XAF',
    });
    expect(nature).toHaveTextContent('66 · sin nombre en el plan');
  });
});
