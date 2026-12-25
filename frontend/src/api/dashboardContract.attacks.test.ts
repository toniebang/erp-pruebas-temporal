/**
 * Pruebas de ataque del contrato del dashboard (función C): respuestas incoherentes o
 * con formas hostiles se rechazan con ContractError; los casos límite válidos (importes
 * enormes, «Resto» de la cuenta «6» sin grupo) se aceptan sin perder exactitud.
 */
import { describe, expect, it } from 'vitest';
import { activityItem, dashboardBody } from '../test/dashboardFixtures';
import { defined } from '../test/fakeApi';
import { ContractError } from './contract';
import { ACTIVITY_PAGE_SIZE, parseActivityPage, parseDashboard } from './dashboardContract';

type Body = ReturnType<typeof dashboardBody>;

function mutate(change: (body: Body) => void): Body {
  const body = dashboardBody();
  change(body);
  return body;
}

const broken = (change: (body: Body) => void) =>
  expect(() => parseDashboard(mutate(change), 'XAF')).toThrow(ContractError);

describe('contrato del dashboard: respuestas incoherentes', () => {
  it.each<[string, (body: Body) => void]>([
    // Gastos por naturaleza (revisión de contador-revisor): nunca un grupo de un dígito.
    [
      'grupo de un solo dígito («6»)',
      (b) => {
        b.expenses_by_nature.groups[5] = { code: '6', name: 'Cargas', amount: '1500000' };
      },
    ],
    [
      'grupo de 3 dígitos',
      (b) => {
        b.expenses_by_nature.groups[5] = { code: '651', name: 'x', amount: '1500000' };
      },
    ],
    [
      'grupo de otra clase',
      (b) => {
        b.expenses_by_nature.groups[5] = { code: '70', name: 'Ventas', amount: '1500000' };
      },
    ],
    [
      'grupo repetido',
      (b) => {
        b.expenses_by_nature.groups[5] = {
          ...defined(b.expenses_by_nature.groups[0]),
          amount: '1500000',
        };
      },
    ],
    [
      'más de 6 grupos',
      (b) => {
        b.expenses_by_nature.groups.push({ code: '67', name: 'x', amount: '0' });
      },
    ],
    [
      '«Resto» sin elementos',
      (b) => {
        b.expenses_by_nature.others_count = 0;
      },
    ],
    [
      'elementos sin «Resto»',
      (b) => {
        b.expenses_by_nature.others = null as unknown as string;
        b.expenses_by_nature.groups[5] = { code: '65', name: 'x', amount: '3000000' };
      },
    ],
    [
      'total distinto de las cargas',
      (b) => {
        b.expenses_by_nature.total = '30000001';
      },
    ],
    // Importes que no son texto decimal exacto.
    [
      'importe como número JSON',
      (b) => {
        (b.kpis.revenue as Record<string, unknown>)['amount'] = 50000000;
      },
    ],
    [
      'importe con coma decimal',
      (b) => {
        b.kpis.receivables.amount = '1,5';
      },
    ],
    [
      'importe con espacios',
      (b) => {
        b.kpis.receivables.amount = ' 12 ';
      },
    ],
    [
      'importe NaN',
      (b) => {
        b.kpis.payables.amount = 'NaN';
      },
    ],
    [
      'importe Infinity',
      (b) => {
        b.kpis.payables.amount = 'Infinity';
      },
    ],
    [
      'importe hexadecimal',
      (b) => {
        b.kpis.payables.amount = '0x10';
      },
    ],
    // Fechas y meses.
    [
      'meses desordenados',
      (b) => {
        const [first, second] = [defined(b.monthly[0]), defined(b.monthly[1])];
        b.monthly[0] = second;
        b.monthly[1] = first;
      },
    ],
    [
      'mes pasado marcado como futuro',
      (b) => {
        b.monthly[0] = { ...defined(b.monthly[0]), future: true };
      },
    ],
    [
      'mes futuro marcado como pasado',
      (b) => {
        b.monthly[11] = { ...defined(b.monthly[11]), future: false };
      },
    ],
    [
      'ejercicio que no contiene hoy',
      (b) => {
        b.today = '2027-07-01';
      },
    ],
    [
      'asiento fuera de su ejercicio',
      (b) => {
        b.latest_entries[0] = { ...defined(b.latest_entries[0]), date: '2025-01-01' };
      },
    ],
    [
      'storno sin número del original',
      (b) => {
        (defined(b.latest_entries[0]) as Record<string, unknown>)['reversal_of_number'] = null;
      },
    ],
    [
      'asientos repetidos',
      (b) => {
        b.latest_entries[1] = { ...defined(b.latest_entries[1]), id: b.latest_entries[0]?.id ?? 0 };
      },
    ],
    [
      'periodos solapados',
      (b) => {
        b.periods.items[1] = { ...defined(b.periods.items[1]), start_date: '2026-07-15' };
      },
    ],
    [
      'periodo fuera del ejercicio',
      (b) => {
        b.periods.items[0] = { ...defined(b.periods.items[0]), start_date: '2026-06-01' };
      },
    ],
    [
      'estado de periodo desconocido',
      (b) => {
        b.periods.items[1] = { ...defined(b.periods.items[1]), status: 'deleted' };
      },
    ],
    [
      'clase 8 que no cuadra',
      (b) => {
        b.kpis.result.class_8_net = '0';
      },
    ],
  ])('%s: contrato roto', (_, change) => {
    broken(change);
  });

  it('un cuerpo que no es un objeto: contrato roto', () => {
    for (const body of [null, [], 'texto', 42]) {
      expect(() => parseDashboard(body, 'XAF')).toThrow(ContractError);
    }
  });
});

describe('contrato del dashboard: casos límite válidos', () => {
  it('«Resto» de una cuenta «6» sin grupo, con menos de 6 grupos (y sin ninguno)', () => {
    const body = mutate((b) => {
      b.expenses_by_nature.groups = [];
      b.expenses_by_nature.others = '30000000';
      b.expenses_by_nature.others_count = 1;
    });
    const nature = parseDashboard(body, 'XAF').year?.expensesByNature;
    expect(nature?.groups).toEqual([]);
    expect(nature?.others).toBe('30000000');
  });

  it('importes mayores que el rango exacto de float cuadran sin redondeo', () => {
    // 9007199254740993 = 2^53 + 1: como number sería 9007199254740992.
    const big = '9007199254740993';
    const body = mutate((b) => {
      b.kpis.receivables.amount = big;
      b.kpis.treasury.amount = '9007199254740995';
      b.kpis.treasury.treasury_credits = '2';
      b.kpis.treasury.net_treasury = big;
    });
    const kpis = parseDashboard(body, 'XAF').year?.kpis;
    expect(kpis?.receivables.amount).toBe(big);
    expect(kpis?.treasury.netTreasury).toBe(big);
  });

  it('una tesorería neta que solo cuadraría con float se rechaza', () => {
    broken((b) => {
      b.kpis.treasury.amount = '9007199254740993';
      b.kpis.treasury.treasury_credits = '0';
      b.kpis.treasury.net_treasury = '9007199254740992';
    });
  });

  it('cifras a cero y negativas', () => {
    const body = mutate((b) => {
      b.kpis.receivables.amount = '-3000000';
      b.kpis.payables.amount = '0';
    });
    const kpis = parseDashboard(body, 'XAF').year?.kpis;
    expect(kpis?.receivables.amount).toBe('-3000000');
    expect(kpis?.payables.amount).toBe('0');
  });
});

describe('contrato de la actividad: respuestas hostiles', () => {
  it.each<[string, unknown]>([
    ['ids repetidos', { results: [activityItem(9), activityItem(9)], next_before: null }],
    [
      'más registros que la página',
      {
        results: Array.from({ length: ACTIVITY_PAGE_SIZE + 1 }, (_, i) => activityItem(100 - i)),
        next_before: null,
      },
    ],
    ['cursor sin registros', { results: [], next_before: 5 }],
    ['referencia vacía', { results: [activityItem(9, { reference: '  ' })], next_before: null }],
    ['id de documento cero', { results: [activityItem(9, { object_id: 0 })], next_before: null }],
    ['usuario sin id', { results: [activityItem(9, { user: {} })], next_before: null }],
    ['sin resultados', { next_before: null }],
  ])('%s: contrato roto', (_, body) => {
    expect(() => parseActivityPage(body)).toThrow(ContractError);
  });
});
