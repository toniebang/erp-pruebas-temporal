import { describe, expect, it } from 'vitest';
import { ContractError } from '../api/contract';
import { parseStatus } from './closeStatus';

function status() {
  return {
    fiscal_year: 42,
    tasks: [
      ...['sales', 'purchases', 'parties', 'chronology'].map((key) => ({
        key,
        status: 'done',
        count: 0,
        items: [],
        page: 1,
        pages: 1,
      })),
      ...['issued', 'received'].map((key) => ({
        key,
        status: 'done',
        count: 0,
        difference: '0.00',
      })),
      ...['depreciation', 'accruals', 'closingEntries', 'statements'].map((key) => ({
        key,
        status: 'manual',
      })),
      { key: 'periods', status: 'done', count: 0, available: 0 },
    ],
  };
}

describe('estado del cierre', () => {
  it('excluye las revisiones manuales y cuenta cada comprobación una sola vez', () => {
    const raw = status();
    expect(parseStatus(raw, '42')).toMatchObject({ done: 7, pending: 0, total: 7, percent: 100 });
    raw.tasks.pop();
    raw.tasks.push({ key: 'periods', status: 'pending', count: 12, available: 6 });
    expect(parseStatus(raw, '42')).toMatchObject({ done: 6, pending: 1, percent: 86 });
  });

  it('rechaza otro ejercicio, una lista incompleta y recuentos incompatibles', () => {
    const raw = status();
    expect(() => parseStatus(raw, '43')).toThrow(ContractError);
    raw.tasks.pop();
    expect(() => parseStatus(raw, '42')).toThrow(ContractError);
    raw.tasks.push({ key: 'periods', status: 'done', count: 1, available: 0 });
    expect(() => parseStatus(raw, '42')).toThrow(ContractError);
  });
});
