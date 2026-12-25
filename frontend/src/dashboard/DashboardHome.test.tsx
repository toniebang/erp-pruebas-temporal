import { focusManager } from '@tanstack/react-query';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DASHBOARD_STALE_TIME_MS } from '../data/dashboardQueries';
import i18n from '../i18n';
import {
  activityItem,
  closeStatusBody,
  dashboardBody,
  dashboardWithoutYear,
} from '../test/dashboardFixtures';
import { json, meBody, type RecordedRequest, type TestCompanyId } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';
import { DASHBOARD_HIDDEN_STORAGE_KEY } from './usePrivacyMode';

type Handler = (request: RecordedRequest) => Response;

/** `/api/me/` con el acceso efectivo al dashboard (`can_view_dashboard`). */
function meWithDashboard(
  companyId: TestCompanyId,
  role: 'admin' | 'accountant' | 'viewer',
  canView: boolean,
) {
  return { ...meBody(companyId, role), can_view_dashboard: canView };
}

function routes(me: unknown, extra: Record<string, Handler> = {}) {
  return {
    '/auth/refresh/': () => json({ access: 'R1' }),
    '/me/': () => json(me),
    '/accounting/fiscal-years/': () => json({ count: 0, next: null, previous: null, results: [] }),
    '/accounting/fiscal-years/*/close-status/': () => json(closeStatusBody()),
    '/dashboard/': () => json(dashboardBody()),
    '/dashboard/activity/': (request: RecordedRequest) =>
      request.url.includes('before=')
        ? json({
            results: [
              activityItem(3, {
                user: { id: 9, full_name: '', email: 'marta@example.com' },
                action: 'reverse',
                object_type: 'journal_entry',
                reference: 'OD-2026-000045',
              }),
            ],
            next_before: null,
          })
        : json({
            results: [
              activityItem(5),
              activityItem(4, {
                action: 'update',
                object_type: 'period',
                object_id: 101,
                reference: '2026-08',
                status: 'locked',
              }),
            ],
            next_before: 4,
          }),
    ...extra,
  };
}

const dashboardCalls = (requests: RecordedRequest[]) =>
  requests.filter((r) => /\/api\/dashboard\/(\?|$)/.test(r.url));
const activityCalls = (requests: RecordedRequest[]) =>
  requests.filter((r) => r.url.includes('/api/dashboard/activity/'));

const kpis = () => screen.findByRole('list', { name: 'Cifras del ejercicio' });

afterEach(async () => {
  if (i18n.language !== 'es') {
    await act(async () => {
      await i18n.changeLanguage('es');
    });
  }
});

describe('Inicio con dashboard: quién lo ve', () => {
  it('actualiza las cifras y solo pide actividad cuando está visible', async () => {
    const view = renderApp(routes(meWithDashboard('1', 'admin', true)), '/inicio');
    const user = userEvent.setup();
    await kpis();
    const refresh = await screen.findByRole('button', { name: 'Actualizar datos' });
    expect(refresh).toHaveTextContent(/^$/);
    expect(refresh).toHaveAttribute('title', 'Actualizar datos');
    const privacy = screen.getByRole('button', { name: 'Ocultar cifras' });
    expect(privacy).toHaveTextContent(/^$/);
    expect(privacy.getAttribute('title')).toContain('Ocultar cifras');
    await user.click(refresh);
    await waitFor(() => expect(refresh).toBeEnabled());
    expect(dashboardCalls(view.requests)).toHaveLength(2);
    expect(activityCalls(view.requests)).toHaveLength(2);
    await user.click(screen.getByRole('button', { name: /Ocultar cifras/ }));
    await user.click(refresh);
    await waitFor(() => expect(refresh).toBeEnabled());
    expect(dashboardCalls(view.requests)).toHaveLength(3);
    expect(activityCalls(view.requests)).toHaveLength(2);
    expect(screen.queryByRole('list', { name: 'Cifras del ejercicio' })).toBeNull();
  });

  it('el administrador ve las cifras y la columna de actividad', async () => {
    const view = renderApp(routes(meWithDashboard('1', 'admin', true)), '/inicio');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Inicio · Ejercicio 2026–2027' }),
    ).toBeInTheDocument();
    const list = await kpis();
    const result = within(list).getByText('Resultado neto').closest('li');
    expect(result).toHaveTextContent('23.000.000');
    expect(result).toHaveTextContent('Neto de la clase 8 (HAO)');
    expect(result).toHaveTextContent('Provisional');
    expect(list.parentElement).not.toHaveTextContent('POR VERIFICAR');
    const treasury = within(list).getByText('Tesorería').closest('li');
    expect(treasury).toHaveTextContent('Créditos de tesorería (56)');
    expect(treasury).toHaveTextContent('Tesorería neta');
    expect(treasury).toHaveTextContent('5.000.000 XAF');
    expect(within(list).getByText('Por cobrar').closest('li')).toHaveTextContent(
      'Anticipos de clientes (419)',
    );

    const activity = await screen.findByRole('complementary', { name: 'Actividad del equipo' });
    expect(await within(activity).findByText('FV-2026-000005')).toBeInTheDocument();
    expect(within(activity).getByText('bloqueó el periodo')).toBeInTheDocument();
    expect(within(activity).getAllByText('Luis Ondo').length).toBeGreaterThan(0);
    expect(within(activity).getByRole('link', { name: 'FV-2026-000005' })).toHaveAttribute(
      'href',
      '/sales-invoices?invoice=505',
    );

    await userEvent.setup().click(within(activity).getByRole('button', { name: 'Cargar más' }));
    expect(await within(activity).findByText('revirtió el asiento')).toBeInTheDocument();
    expect(within(activity).getByText('marta@example.com')).toBeInTheDocument();
    expect(within(activity).queryByRole('button', { name: 'Cargar más' })).not.toBeInTheDocument();
    expect(activityCalls(view.requests).map((r) => r.url)).toEqual([
      '/api/dashboard/activity/',
      '/api/dashboard/activity/?before=4',
    ]);
  });

  it('un contador con acceso ve las cifras, sin la columna de actividad (P-C1)', async () => {
    const view = renderApp(routes(meWithDashboard('1', 'accountant', true)), '/inicio');
    await kpis();
    expect(screen.queryByRole('complementary', { name: 'Actividad del equipo' })).toBeNull();
    expect(activityCalls(view.requests)).toHaveLength(0);
  });

  it('sin acceso: la Inicio de siempre y ninguna petición de cifras (P-C2)', async () => {
    const view = renderApp(routes(meWithDashboard('1', 'viewer', false)), '/inicio');
    expect(await screen.findByRole('heading', { name: 'Accesos directos' })).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Cifras del ejercicio' })).toBeNull();
    expect(dashboardCalls(view.requests)).toHaveLength(0);
  });

  it('si /api/me/ no trae el acceso, se trata como sin acceso', async () => {
    const view = renderApp(routes(meBody('1', 'admin')), '/inicio');
    expect(await screen.findByRole('heading', { name: 'Accesos directos' })).toBeInTheDocument();
    expect(dashboardCalls(view.requests)).toHaveLength(0);
  });

  it('un 403 (acceso retirado) concilia /api/me/ y vuelve a la Inicio de siempre', async () => {
    let me: unknown = meWithDashboard('1', 'accountant', true);
    const view = renderApp(
      routes(null, {
        '/me/': () => json(me),
        '/dashboard/': () => {
          me = meWithDashboard('1', 'accountant', false);
          return json({ detail: 'No tienes acceso al dashboard de Inicio.' }, 403);
        },
      }),
      '/inicio',
    );
    expect(await screen.findByRole('heading', { name: 'Accesos directos' })).toBeInTheDocument();
    expect(screen.queryByText('23.000.000')).toBeNull();
    expect(dashboardCalls(view.requests)).toHaveLength(1);
  });
});

describe('Inicio con dashboard: coste (M1)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    focusManager.setFocused(undefined);
  });

  it('las cifras duran 1-2 minutos y no se piden otra vez al volver a la pestaña', async () => {
    expect(DASHBOARD_STALE_TIME_MS).toBeGreaterThanOrEqual(60_000);
    expect(DASHBOARD_STALE_TIME_MS).toBeLessThanOrEqual(120_000);
    const view = renderApp(routes(meWithDashboard('1', 'accountant', true)), '/inicio');
    await kpis();
    expect(dashboardCalls(view.requests)).toHaveLength(1);
    // Aunque ya estén caducadas (3 minutos después), recuperar el foco no las pide.
    const later = Date.now() + 3 * 60_000;
    vi.spyOn(Date, 'now').mockReturnValue(later);
    act(() => {
      focusManager.setFocused(false);
      focusManager.setFocused(true);
    });
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(dashboardCalls(view.requests)).toHaveLength(1);
  });
});

describe('Inicio con dashboard: contenido', () => {
  it('sin ejercicio en curso: aviso y ninguna cifra', async () => {
    renderApp(
      routes(meWithDashboard('1', 'admin', true), {
        '/dashboard/': () => json(dashboardWithoutYear()),
      }),
      '/inicio',
    );
    expect(await screen.findByText(/No hay un ejercicio en curso/)).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1, name: 'Inicio' })).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Cifras del ejercicio' })).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Últimos asientos' })).toBeNull();
  });

  it('gráficos con su tabla equivalente; meses futuros marcados', async () => {
    renderApp(routes(meWithDashboard('1', 'accountant', true)), '/inicio');
    const monthly = await screen.findByRole('table', {
      name: 'Ingresos y gastos por mes del ejercicio, en XAF',
    });
    const rows = within(monthly).getAllByRole('row');
    expect(rows).toHaveLength(13);
    expect(rows[1]).toHaveTextContent('5.000.000');
    expect(rows[12]).toHaveTextContent('aún no ha llegado');
    const nature = screen.getByRole('table', { name: 'Gastos del ejercicio por grupo, en XAF' });
    expect(nature).toHaveTextContent('60 · Compras y variaciones de existencias');
    expect(nature).toHaveTextContent('Resto (2 grupos)');
    expect(nature).toHaveTextContent('Total de gastos');
    expect(nature).toHaveTextContent('30.000.000');
  });

  it('periodos, últimos asientos y tareas', async () => {
    renderApp(routes(meWithDashboard('1', 'accountant', true)), '/inicio');
    const periods = await screen.findByRole('region', { name: 'Estado de los periodos' });
    const august = within(periods)
      .getAllByRole('link')
      .find((link) => link.textContent.includes('Vencido'));
    expect(august).toHaveTextContent('Límite: 15/12/2026');
    expect(august).toHaveAttribute('href', '/periods?year=42');
    expect(periods).toHaveTextContent(
      'final del trimestre siguiente al del periodo (AUDCIF, art. 22)',
    );
    expect(periods).toHaveTextContent('Fin del ejercicio: 30/06/2027');

    const entries = screen.getByRole('region', { name: 'Últimos asientos' });
    const storno = within(entries).getByRole('link', { name: /Registro 14 · ejercicio 2026–2027/ });
    expect(storno).toHaveAttribute('href', '/entries/31');
    expect(storno).toHaveTextContent('Storno de OD-2026-000030');
    expect(
      within(entries).getByRole('link', { name: 'Ver todos en el libro diario' }),
    ).toHaveAttribute('href', '/journal');

    const tasks = screen.getByRole('region', { name: 'Tareas del ejercicio' });
    expect(within(tasks).getAllByText('Revisión manual')).toHaveLength(4);
    expect(tasks).toHaveTextContent('2 pendientes');
    expect(tasks).toHaveTextContent('quedan 4 comprobaciones manuales');
    expect(tasks).not.toHaveTextContent(/se puede cerrar/i);
    // Sin importes en las tareas (el dashboard no recibe la diferencia, B1).
    expect(tasks).not.toHaveTextContent('2.500');
    const issued = within(tasks).getByRole('link', { name: 'Cuadrar el libro de emitidas' });
    expect(issued.closest('li')).toHaveTextContent(/Pendiente$/);
  });

  it('un antiguo miembro sale con su nombre o como «Antiguo usuario», sin email (B2)', async () => {
    renderApp(
      routes(meWithDashboard('1', 'admin', true), {
        '/dashboard/activity/': () =>
          json({
            results: [
              activityItem(5, { user: { id: 8, full_name: 'Luis Ondo', email: null } }),
              activityItem(4, { user: { id: 9, full_name: '', email: null } }),
            ],
            next_before: null,
          }),
      }),
      '/inicio',
    );
    const activity = await screen.findByRole('complementary', { name: 'Actividad del equipo' });
    expect(await within(activity).findByText('Antiguo usuario')).toBeInTheDocument();
    expect(within(activity).getByText('Luis Ondo')).toBeInTheDocument();
    expect(activity).not.toHaveTextContent('@');
  });
});

describe('Inicio con dashboard: ocultar cifras (D-188, P-C3)', () => {
  it('ocultas, los importes, los gráficos y la actividad salen del DOM; se recuerda', async () => {
    const view = renderApp(routes(meWithDashboard('1', 'admin', true)), '/inicio');
    await kpis();
    const activity = await screen.findByRole('complementary', { name: 'Actividad del equipo' });
    await within(activity).findByText('FV-2026-000005');
    const user = userEvent.setup();
    const button = screen.getByRole('button', { name: /Ocultar cifras/ });
    expect(button).toHaveAttribute('aria-pressed', 'false');
    await user.click(button);

    expect(screen.getByRole('button', { name: /Mostrar cifras/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByRole('status', { name: '' })).toHaveTextContent('Cifras ocultas.');
    expect(document.body).not.toHaveTextContent('23.000.000');
    expect(document.body).not.toHaveTextContent('FV-2026-000005');
    expect(screen.queryByRole('list', { name: 'Cifras del ejercicio' })).toBeNull();
    expect(screen.queryByRole('table', { name: /Ingresos y gastos/ })).toBeNull();
    expect(screen.getAllByText('Cifras ocultas').length).toBe(2);
    // La pantalla no se desmonta: periodos y asientos siguen.
    const entries = screen.getByRole('region', { name: 'Últimos asientos' });
    // B6: de los asientos, solo número y fecha; el concepto sale del DOM.
    expect(
      within(entries).getByRole('link', { name: /Registro 14 · ejercicio 2026–2027/ }),
    ).toHaveTextContent('18/12/2026');
    expect(document.body).not.toHaveTextContent('Alquiler de diciembre');
    expect(document.body).not.toHaveTextContent('Storno de la factura mal registrada');
    expect(entries).not.toHaveTextContent('Storno de OD-2026-000030');
    expect(localStorage.getItem(DASHBOARD_HIDDEN_STORAGE_KEY)).toBe('1');

    view.unmount();
    renderApp(routes(meWithDashboard('1', 'admin', true)), '/inicio');
    expect(await screen.findByRole('button', { name: /Mostrar cifras/ })).toBeInTheDocument();
    await screen.findByRole('region', { name: 'Últimos asientos' });
    expect(document.body).not.toHaveTextContent('23.000.000');
    expect(document.body).not.toHaveTextContent('Alquiler de diciembre');
    // Al volver a mostrar, el concepto vuelve.
    await userEvent.setup().click(screen.getByRole('button', { name: /Mostrar cifras/ }));
    expect(await screen.findByText('Alquiler de diciembre')).toBeInTheDocument();
  });

  it('Ctrl+Mayús+H oculta y vuelve a mostrar, sin la función del navegador', async () => {
    renderApp(routes(meWithDashboard('1', 'accountant', true)), '/inicio');
    await kpis();
    await waitFor(() => {
      const event = new KeyboardEvent('keydown', {
        key: 'H',
        ctrlKey: true,
        shiftKey: true,
        bubbles: true,
        cancelable: true,
      });
      fireEvent(window, event);
      expect(event.defaultPrevented).toBe(true);
    });
    expect(screen.queryByRole('list', { name: 'Cifras del ejercicio' })).toBeNull();
    // Ctrl+H sin Mayús no es el atajo.
    const plain = new KeyboardEvent('keydown', { key: 'h', ctrlKey: true, cancelable: true });
    fireEvent(window, plain);
    expect(plain.defaultPrevented).toBe(false);
    fireEvent.keyDown(window, { key: 'H', ctrlKey: true, shiftKey: true });
    expect(await kpis()).toBeInTheDocument();
    expect(localStorage.getItem(DASHBOARD_HIDDEN_STORAGE_KEY)).toBeNull();
  });

  it('en francés', async () => {
    await i18n.changeLanguage('fr');
    renderApp(routes(meWithDashboard('1', 'admin', true)), '/inicio');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Accueil · Exercice 2026–2027' }),
    ).toBeInTheDocument();
    expect(await screen.findByRole('list', { name: 'Chiffres de l’exercice' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Masquer les chiffres/ })).toBeInTheDocument();
  });
});

it('cambia el intervalo, compara importes y enlaza el balance con las mismas fechas', async () => {
  const user = userEvent.setup();
  const body = dashboardBody();
  renderApp(
    routes(meWithDashboard('1', 'admin', true), {
      '/dashboard/': ({ url }) =>
        url.includes('window=month')
          ? json({
              ...body,
              monthly: [
                { month: '2026-12', revenue: '50000000', expenses: '30000000', future: false },
              ],
              analysis: {
                window: 'month',
                start_date: '2026-12-01',
                previous: {
                  start_date: '2026-11-01',
                  end_date: '2026-11-19',
                  result: '22000000',
                  revenue: '49000000',
                  expenses: '30000000',
                  receivables: '0',
                  payables: '0',
                  treasury: '0',
                },
              },
            })
          : json(body),
    }),
    '/inicio',
  );
  await kpis();
  await user.click(screen.getByRole('button', { name: 'Mes' }));
  const link = await screen.findByRole('link', { name: 'Resultado del periodo' });
  expect(link).toHaveAttribute(
    'href',
    '/trial-balance?date_from=2026-12-01&date_to=2026-12-19&kpi=result',
  );
  expect(link.closest('li')).toHaveTextContent('+1.000.000');
  expect(screen.getByText(/01\/11\/2026 – 19\/11\/2026/)).toBeInTheDocument();
});

it('la actividad muestra los cambios de nómina con el código o el mes (D-248)', async () => {
  const payroll = [
    activityItem(30, {
      object_type: 'employee',
      action: 'create',
      status: 'terminate',
      object_id: 3,
      reference: 'EMP-7',
    }),
    activityItem(29, {
      object_type: 'incident',
      action: 'update',
      status: 'approved',
      object_id: 4,
      reference: 'EMP-7',
    }),
    activityItem(28, {
      object_type: 'payroll_approval',
      action: 'create',
      object_id: 2,
      reference: '2026-03',
    }),
    activityItem(27, {
      object_type: 'employee',
      action: 'delete',
      object_id: 5,
      reference: 'EMP-9',
    }),
  ];
  renderApp(
    routes(meWithDashboard('1', 'admin', true), {
      '/dashboard/activity/': () => json({ results: payroll, next_before: null }),
    }),
    '/inicio',
  );
  const activity = await screen.findByRole('complementary', { name: 'Actividad del equipo' });
  expect(await within(activity).findByText('dio de baja al empleado')).toBeInTheDocument();
  expect(within(activity).getAllByRole('link', { name: 'EMP-7' })[0]).toHaveAttribute(
    'href',
    '/payroll/employees',
  );
  expect(within(activity).getByText('aprobó una incidencia del empleado')).toBeInTheDocument();
  expect(within(activity).getAllByRole('link', { name: 'EMP-7' })[1]).toHaveAttribute(
    'href',
    '/payroll/incidents',
  );
  expect(within(activity).getByText('aprobó la nómina de')).toBeInTheDocument();
  expect(within(activity).getByRole('link', { name: /marzo/i })).toHaveAttribute(
    'href',
    '/payroll/monthly',
  );
  expect(within(activity).getByText('anuló al empleado')).toBeInTheDocument();
  expect(within(activity).queryByRole('link', { name: 'EMP-9' })).toBeNull();
});
