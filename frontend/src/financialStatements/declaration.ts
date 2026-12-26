import {
  type FinancialStatements,
  METHODS,
  type NoteDeclaration,
  type StatementNote,
} from '../api/financialStatements';
import { isZeroAmount } from '../format/decimalText';

export interface PendingItem {
  key: 'provisional' | 'difference' | 'unassigned' | 'cash' | 'methods' | 'separate' | 'silent';
  /** Notas a las que se refiere. */
  codes?: string;
}

/** Lo que conviene resolver antes de declarar. No lo impide: decide quien declara. */
export function pendingItems(report: FinancialStatements): PendingItem[] {
  const { checks, notes, mandatory } = report;
  const codes = (list: readonly StatementNote[]) => list.map((note) => note.code).join(', ');
  const separate = notes.filter((note) => note.status === 'separate');
  const silent = notes.filter(
    (note) =>
      !note.text.text &&
      note.tables.some((table) => table.rows.some((row) => row.notable && row.kind === 'line')),
  );
  return [
    ...(report.provisional ? [{ key: 'provisional' as const }] : []),
    ...(isZeroAmount(checks.difference) ? [] : [{ key: 'difference' as const }]),
    ...(report.unassigned.length > 0 ? [{ key: 'unassigned' as const }] : []),
    ...(isZeroAmount(checks.cashDifference) ? [] : [{ key: 'cash' as const }]),
    ...(mandatory.find((part) => part.section === METHODS)?.text
      ? []
      : [{ key: 'methods' as const }]),
    ...(separate.length > 0 ? [{ key: 'separate' as const, codes: codes(separate) }] : []),
    ...(silent.length > 0 ? [{ key: 'silent' as const, codes: codes(silent) }] : []),
  ];
}

/** Lo que hace el botón: declarar, volver a declarar o retirar la que vale. */
export function declarationAction(state: NoteDeclaration) {
  return state.valid
    ? 'statements.notes.withdraw'
    : state.expired
      ? 'statements.notes.redeclare'
      : 'statements.notes.declare';
}
