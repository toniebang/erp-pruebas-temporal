import { describe, expect, it } from 'vitest';
import type { FiscalYear, Period } from '../api/contract';
import { parseFiscalYear } from '../api/contract';
import { fiscalYear } from '../test/fakeAccounting';
import { closedIssueProposal } from './closedIssueDate';

type Status = Period['status'];
const year = (id: number, start: string, end: string, statuses: Status[]): FiscalYear =>
  parseFiscalYear(fiscalYear(id, start, end, statuses));

const TODAY = '2026-03-20';
const y2026 = (statuses: Status[]) => [year(1, '2026-01-01', '2026-12-31', statuses)];

describe('closedIssueProposal', () => {
  it('sin fecha, con fecha futura o en periodo abierto: emisión ordinaria', () => {
    const years = y2026(['closed']);
    expect(closedIssueProposal(null, years, TODAY)).toBeUndefined();
    expect(closedIssueProposal('2026-04-01', years, TODAY)).toBeUndefined();
    expect(closedIssueProposal('2026-02-10', years, TODAY)).toBeUndefined();
  });

  it('periodo cerrado y hoy abierto en el mismo ejercicio: propone hoy', () => {
    expect(closedIssueProposal('2026-01-15', y2026(['closed']), TODAY)).toBe(TODAY);
  });

  it('un periodo bloqueado no es un cierre', () => {
    expect(closedIssueProposal('2026-01-15', y2026(['locked']), TODAY)).toBeUndefined();
  });

  it('hoy bloqueado: no hay traslado automático', () => {
    expect(closedIssueProposal('2026-01-15', y2026(['closed', 'open', 'locked']), TODAY)).toBe(
      null,
    );
  });

  it('cierre de otro ejercicio: no hay traslado automático', () => {
    const years = [
      year(
        1,
        '2025-01-01',
        '2025-12-31',
        Array.from({ length: 12 }, () => 'closed' as const),
      ),
      ...y2026([]),
    ];
    expect(closedIssueProposal('2025-12-15', years, TODAY)).toBe(null);
  });
});
