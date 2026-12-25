import { describe, expect, it } from 'vitest';
import {
  activityItem,
  closeStatusBody,
  dashboardTasksBody,
  dashboardBody,
  dashboardWithoutYear,
} from '../test/dashboardFixtures';
import { defined } from '../test/fakeApi';
import { ContractError } from './contract';
import { activityParams, parseActivityPage, parseDashboard } from './dashboardContract';

type Body = ReturnType<typeof dashboardBody>;

function mutate(change: (body: Body) => void): Body {
  const body = dashboardBody();
  change(body);
  return body;
}

describe('contrato del dashboard', () => {
  it('mapea la respuesta completa con las cifras como texto', () => {
    const data = parseDashboard(dashboardBody(), 'XAF');
    expect(data.today).toBe('2026-12-19');
    expect(data.snapshot.lastPostingNumber).toBe(31);
    const year = data.year;
    expect(year).not.toBeNull();
    expect(year?.kpis.result).toEqual({
      amount: '23000000',
      class8Net: '3000000',
      provisional: true,
    });
    expect(year?.kpis.treasury.netTreasury).toBe('5000000');
    expect(year?.monthly).toHaveLength(12);
    expect(year?.monthly[0]).toEqual({
      month: '2026-07-01',
      revenue: '5000000',
      expenses: '4000000',
      future: false,
    });
    expect(year?.monthly[6]?.future).toBe(true);
    expect(year?.expensesByNature.others).toBe('1500000');
    expect(year?.periods.items[1]?.closeOverdue).toBe(true);
    expect(year?.latestEntries[0]?.reversalOfNumber).toBe('OD-2026-000030');
    expect(year?.tasks.pending).toBe(3);
  });

  it('sin ejercicio en curso: ninguna cifra', () => {
    expect(parseDashboard(dashboardWithoutYear(), 'XAF').year).toBeNull();
  });

  it('sin ejercicio pero con algún bloque: contrato roto', () => {
    const body = { ...dashboardWithoutYear(), kpis: dashboardBody().kpis };
    expect(() => parseDashboard(body, 'XAF')).toThrow(ContractError);
  });

  it('otra moneda que la de la empresa: contrato roto', () => {
    expect(() => parseDashboard(dashboardBody(), 'EUR')).toThrow(ContractError);
  });

  it.each<[string, (body: Body) => void]>([
    [
      'resultado que no es productos − cargas + clase 8',
      (b) => {
        b.kpis.result.amount = '20000000';
      },
    ],
    [
      'tesorería neta que no descuenta los créditos',
      (b) => {
        b.kpis.treasury.net_treasury = '7000000';
      },
    ],
    [
      'serie mensual que no suma los productos',
      (b) => {
        b.monthly[0] = { ...defined(b.monthly[0]), revenue: '1' };
      },
    ],
    [
      'mes futuro con importe',
      (b) => {
        b.monthly[11] = { ...defined(b.monthly[11]), revenue: '1' };
        b.monthly[0] = { ...defined(b.monthly[0]), revenue: '4999999' };
      },
    ],
    [
      'grupos y «Resto» que no suman las cargas',
      (b) => {
        b.expenses_by_nature.others = '1';
      },
    ],
    [
      'importe con formato de float',
      (b) => {
        b.kpis.revenue.amount = '5e7';
      },
    ],
    [
      'un mes que falta',
      (b) => {
        b.monthly.pop();
      },
    ],
    [
      'periodo cerrado y vencido',
      (b) => {
        b.periods.items[0] = { ...defined(b.periods.items[0]), close_overdue: true };
      },
    ],
    [
      'más de 5 asientos',
      (b) => {
        b.latest_entries = Array.from({ length: 6 }, (_, i) => ({
          ...defined(b.latest_entries[1]),
          id: i + 1,
        }));
      },
    ],
    [
      'tareas de otro ejercicio',
      (b) => {
        b.tasks = dashboardTasksBody(7);
      },
    ],
    [
      'tareas con la lista de close-status (B1)',
      (b) => {
        b.tasks = closeStatusBody();
      },
    ],
    [
      'tarea de cuadre con diferencia (B1)',
      (b) => {
        const issued = defined(b.tasks.tasks.find((t) => t['key'] === 'issued'));
        issued['difference'] = '2500';
      },
    ],
    [
      'tarea con items aunque estén vacíos (B1)',
      (b) => {
        const sales = defined(b.tasks.tasks.find((t) => t['key'] === 'sales'));
        sales['items'] = [];
      },
    ],
    [
      'cuadre de libros con recuento mayor que 1',
      (b) => {
        const issued = defined(b.tasks.tasks.find((t) => t['key'] === 'issued'));
        issued['count'] = 2;
      },
    ],
  ])('%s: contrato roto', (_, change) => {
    expect(() => parseDashboard(mutate(change), 'XAF')).toThrow(ContractError);
  });

  it('las tareas del resumen: recuentos sin listas ni diferencias (B1)', () => {
    const tasks = defined(parseDashboard(dashboardBody(), 'XAF').year).tasks;
    const sales = defined(tasks.tasks.find((t) => t.key === 'sales'));
    expect(sales).toMatchObject({ status: 'pending', count: 2, items: [] });
    const issued = defined(tasks.tasks.find((t) => t.key === 'issued'));
    expect(issued.difference).toBeUndefined();
    expect(issued.count).toBe(1);
    expect(defined(tasks.tasks.find((t) => t.key === 'periods')).available).toBe(5);
  });

  it('admite cargas negativas (devoluciones, stornos)', () => {
    const body = mutate((b) => {
      b.expenses_by_nature.groups[5] = {
        code: '65',
        name: 'Otras cargas',
        amount: '-500000',
      };
      b.expenses_by_nature.others = '3500000';
    });
    expect(parseDashboard(body, 'XAF').year?.expensesByNature.groups[5]?.amount).toBe('-500000');
  });
});

describe('contrato de la actividad', () => {
  it('mapea una página con su cursor', () => {
    const page = parseActivityPage({
      results: [activityItem(9), activityItem(8)],
      next_before: 8,
    });
    expect(page.nextBefore).toBe('8');
    expect(page.results[0]).toMatchObject({
      id: '9',
      action: 'issue',
      objectType: 'sales_invoice',
      objectId: '509',
      reference: 'FV-2026-000009',
      user: { fullName: 'Luis Ondo' },
    });
  });

  it.each<[string, Record<string, unknown>]>([
    ['acción que el tipo no admite', { action: 'reverse' }],
    ['tipo desconocido', { object_type: 'membership' }],
    ['estado en algo que no es un periodo', { status: 'closed' }],
    ['instante no ISO', { created_at: 'ayer' }],
    [
      'incidencia sin matiz (D-248)',
      { object_type: 'incident', action: 'update', status: null, reference: 'EMP-1' },
    ],
    [
      'matiz que la nómina no admite',
      { object_type: 'advance', action: 'create', status: 'closed', reference: 'EMP-1' },
    ],
    [
      'matiz en un tipo de nómina sin matices',
      { object_type: 'payroll_month', action: 'create', status: 'approved', reference: '2026-03' },
    ],
    [
      'revisión de un recibo (no se muestra)',
      { object_type: 'payslip', action: 'create', status: null, reference: 'EMP-1' },
    ],
    ['email vacío (B2: o un email o null)', { user: { id: 8, full_name: 'Luis', email: '' } }],
    ['sin la clave email', { user: { id: 8, full_name: 'Luis' } }],
  ])('%s: contrato roto', (_, change) => {
    expect(() =>
      parseActivityPage({ results: [activityItem(9, change)], next_before: null }),
    ).toThrow(ContractError);
  });

  it('un antiguo miembro llega sin email (B2)', () => {
    const page = parseActivityPage({
      results: [activityItem(9, { user: { id: 8, full_name: 'Luis Ondo', email: null } })],
      next_before: null,
    });
    expect(page.results[0]?.user).toEqual({ id: '8', fullName: 'Luis Ondo', email: null });
  });

  it('el cursor es el id del último registro', () => {
    expect(() =>
      parseActivityPage({ results: [activityItem(9), activityItem(8)], next_before: 9 }),
    ).toThrow(ContractError);
  });

  it('el cursor solo admite ids positivos', () => {
    expect(activityParams(null)).toBe('');
    expect(activityParams('8')).toBe('?before=8');
    expect(() => activityParams('0')).toThrow(ContractError);
    expect(() => activityParams('8&x=1')).toThrow(ContractError);
  });
});

it('admite los cambios de nómina de la lista blanca (D-248)', () => {
  const page = parseActivityPage({
    results: [
      activityItem(9, {
        object_type: 'employee',
        action: 'create',
        status: 'created',
        reference: 'EMP-1',
      }),
      activityItem(8, {
        object_type: 'employee',
        action: 'delete',
        status: null,
        reference: 'EMP-2',
      }),
      activityItem(7, {
        object_type: 'incident',
        action: 'update',
        status: 'approved',
        reference: 'EMP-1',
      }),
      activityItem(6, {
        object_type: 'payroll_approval',
        action: 'update',
        status: null,
        reference: '2026-03',
      }),
    ],
    next_before: null,
  });
  expect(page.results.map((r) => [r.objectType, r.status])).toEqual([
    ['employee', 'created'],
    ['employee', null],
    ['incident', 'approved'],
    ['payroll_approval', null],
  ]);
});
