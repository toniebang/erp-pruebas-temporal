/**
 * Ajustes de nómina (D-232): el administrador guarda versiones con vigencia mensual; RR. HH.
 * solo las consulta. Los valores propuestos se muestran marcados y no se usan sin guardar.
 */
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { json, meFor, type RecordedRequest } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';
import { display, parseSetting, shiftMonth } from './payrollSettingsForm';

const SUGGESTED = {
  day_overtime_rate: null,
  night_overtime_rate: null,
  social_rate: '4.5',
  fund_rate: '0.5',
  employer_rate: null,
};
const saved = (id: number, from: string, extra = {}) => ({
  id,
  effective_from: from,
  day_overtime_rate: '2500',
  night_overtime_rate: '3000',
  social_rate: '4.500',
  fund_rate: '0.500',
  employer_rate: null,
  author: 'admin@example.com',
  created_at: '2026-12-17T10:00:00Z',
  ...extra,
});
const state = (overrides = {}) => ({
  month: '2026-12-01',
  version: 0,
  current: null,
  suggested: SUGGESTED,
  history: [],
  last_approved_month: null,
  ...overrides,
});

const emptyMonth = {
  count: 0,
  results: [],
  next: null,
  previous: null,
  approved: false,
  reviewed: 0,
  own_reviews: 0,
  version: 0,
  paid: '0',
  totals: { gross: '0', deductions: '0', net: '0' },
};

/** Los ajustes se abren desde Nómina mensual, en un panel lateral (sin entrada en el menú). */
async function setup(role: 'admin' | 'hr', handler: (req: RecordedRequest) => Response) {
  const requests: RecordedRequest[] = [];
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json({ ...meFor('1'), role }),
      '/payroll/monthly/': () => json(emptyMonth),
      '/payroll/settings/': (req) => {
        requests.push(req);
        return handler(req);
      },
    },
    '/payroll/monthly',
    { company: '1' },
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Ajustes de nómina' }));
  return requests;
}

const posts = (requests: RecordedRequest[]) => requests.filter((r) => r.method === 'POST');

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-17T10:00:00Z'));
});
afterEach(() => vi.useRealTimers());

describe('Ajustes de nómina', () => {
  it('se abre en un panel de Nómina mensual y no tiene entrada en el menú lateral', async () => {
    await setup('admin', () => json(state()));
    expect(screen.queryByRole('link', { name: 'Ajustes de nómina' })).toBeNull();
    const panel = await screen.findByRole('dialog', { name: 'Ajustes de nómina' });
    expect(within(panel).getByText('Sin ajustes guardados')).toBeInTheDocument();
  });

  it('el administrador guarda la primera versión desde los valores propuestos', async () => {
    const user = userEvent.setup();
    let current: ReturnType<typeof saved> | null = null;
    const requests = await setup('admin', (req) => {
      if (req.method === 'POST') {
        current = saved(7, '2026-12-01', { employer_rate: '16.000' });
        return json(current, 201);
      }
      return json(state(current ? { version: 7, current, history: [current] } : {}));
    });
    expect(await screen.findByText('Sin ajustes guardados')).toBeInTheDocument();
    expect(screen.getByText(/Valores propuestos a partir de un recibo/)).toBeInTheDocument();
    expect(screen.getByLabelText('Seguridad social del trabajador')).toHaveValue('4,5');
    expect(screen.getByLabelText('Fondo de protección')).toHaveValue('0,5');
    await user.type(screen.getByLabelText('Hora extra diurna'), '2500');
    await user.type(screen.getByLabelText('Hora extra nocturna'), '3000');
    await user.type(screen.getByLabelText('Aporte patronal'), '16');
    await user.click(screen.getByRole('button', { name: 'Guardar versión' }));
    await waitFor(() => expect(posts(requests)).toHaveLength(1));
    expect(JSON.parse(posts(requests)[0]?.body ?? 'null')).toEqual({
      day_overtime_rate: '2500',
      night_overtime_rate: '3000',
      social_rate: '4.5',
      fund_rate: '0.5',
      employer_rate: '16',
      effective_from: '2026-12-01',
      expected_version: 0,
    });
    expect(await screen.findByText(/Vigentes desde diciembre/i)).toBeInTheDocument();
    const history = screen.getByRole('table');
    expect(within(history).getByText('16 %')).toBeInTheDocument();
  });

  it('un valor no válido no se envía', async () => {
    const user = userEvent.setup();
    const requests = await setup('admin', () => json(state()));
    const field = await screen.findByLabelText('Seguridad social del trabajador');
    await user.clear(field);
    await user.type(field, '120');
    await user.type(screen.getByLabelText('Hora extra diurna'), '25,5');
    await user.click(screen.getByRole('button', { name: 'Guardar versión' }));
    expect(screen.getByText(/porcentaje entre 0 y 100/)).toBeInTheDocument();
    expect(screen.getByText(/importe entero en XAF/)).toBeInTheDocument();
    expect(posts(requests)).toHaveLength(0);
  });

  it('avisa sin bloquear si seguridad social y fondo superan el 5 %', async () => {
    const user = userEvent.setup();
    const requests = await setup('admin', (req) =>
      req.method === 'POST' ? json(saved(9, '2026-12-01'), 201) : json(state()),
    );
    const social = await screen.findByLabelText('Seguridad social del trabajador');
    expect(screen.queryByText(/suman más del 5 %/)).toBeNull();
    await user.clear(social);
    await user.type(social, '4,6');
    expect(screen.getByText(/suman más del 5 %/)).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Guardar versión' }));
    await waitFor(() => expect(posts(requests)).toHaveLength(1));
    expect(JSON.parse(posts(requests)[0]?.body ?? 'null')).toMatchObject({
      social_rate: '4.6',
      fund_rate: '0.5',
    });
  });

  it('tras un mes aprobado, la versión empieza en el mes siguiente', async () => {
    const user = userEvent.setup();
    const requests = await setup('admin', (req) =>
      req.method === 'POST'
        ? json({ detail: 'x' }, 400)
        : json(state({ last_approved_month: '2026-12-01' })),
    );
    expect(await screen.findByText(/Nómina aprobada hasta diciembre/i)).toBeInTheDocument();
    expect(
      within(screen.getByRole('dialog')).getByRole('button', { name: 'Mes anterior' }),
    ).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Guardar versión' }));
    await waitFor(() => expect(posts(requests)).toHaveLength(1));
    expect(JSON.parse(posts(requests)[0]?.body ?? 'null')).toMatchObject({
      effective_from: '2027-01-01',
    });
  });

  it('un 409 avisa y ofrece recargar', async () => {
    const user = userEvent.setup();
    await setup('admin', (req) =>
      req.method === 'POST'
        ? json({ detail: 'Los ajustes han cambiado.', code: 'version_conflict' }, 409)
        : json(state()),
    );
    await user.click(await screen.findByRole('button', { name: 'Guardar versión' }));
    expect(await screen.findByText(/Otra persona ha cambiado los ajustes/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Recargar' })).toBeInTheDocument();
  });

  it('RR. HH. consulta los ajustes sin poder cambiarlos', async () => {
    const current = saved(3, '2026-06-01');
    await setup('hr', () => json(state({ version: 3, current, history: [current] })));
    expect(await screen.findByText(/Vigentes desde junio/i)).toBeInTheDocument();
    expect(screen.getAllByText('2.500 XAF').length).toBeGreaterThan(0);
    expect(screen.queryByRole('button', { name: 'Guardar versión' })).toBeNull();
    expect(screen.queryByLabelText('Hora extra diurna')).toBeNull();
  });
});

describe('payrollSettingsForm', () => {
  it('interpreta importes y porcentajes', () => {
    expect(parseSetting('day_overtime_rate', ' 2 500 ')).toEqual({ ok: true, value: '2500' });
    expect(parseSetting('day_overtime_rate', '')).toEqual({ ok: true, value: null });
    expect(parseSetting('day_overtime_rate', '2500.5')).toEqual({ ok: false });
    expect(parseSetting('social_rate', '4,5')).toEqual({ ok: true, value: '4.5' });
    expect(parseSetting('social_rate', '100')).toEqual({ ok: true, value: '100' });
    expect(parseSetting('social_rate', '100,5')).toEqual({ ok: false });
    expect(parseSetting('social_rate', '4,5555')).toEqual({ ok: false });
    expect(parseSetting('social_rate', '-1')).toEqual({ ok: false });
  });

  it('muestra los porcentajes sin ceros finales', () => {
    expect(display('social_rate', '4.500', 'es')).toBe('4,5');
    expect(display('social_rate', '100.000', 'es')).toBe('100');
    expect(display('social_rate', '100', 'en')).toBe('100');
    expect(display('fund_rate', '0.050', 'en')).toBe('0.05');
    expect(display('day_overtime_rate', '2500', 'es')).toBe('2500');
  });

  it('avanza y retrocede meses', () => {
    expect(shiftMonth('2026-12-01', 1)).toBe('2027-01-01');
    expect(shiftMonth('2026-01-01', -1)).toBe('2025-12-01');
  });
});
