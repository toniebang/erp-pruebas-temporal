/**
 * La tabla de permisos de la interfaz (permissions.ts) es una copia de
 * backend/apps/accounting/permissions.py. Esta prueba lee el archivo Python del
 * repositorio y comprueba que ambas coinciden rol a rol: si el backend cambia la tabla,
 * falla aquí en lugar de ofrecer (o esconder) botones equivocados.
 */
import { describe, expect, it } from 'vitest';
// El archivo Python tal cual (importación ?raw de Vite, solo en pruebas).
import permissionsPy from '../../../backend/apps/accounting/permissions.py?raw';
import type { Role } from '../api/contract';
import { ALL_ROLES, pythonRoleTable } from '../test/pythonRoleTable';
import { type AccountingPermission, can } from './permissions';

function backendTable(): Map<string, Role[]> {
  return pythonRoleTable(permissionsPy);
}

const MAPPING: Record<AccountingPermission, string> = {
  createAccount: 'CREATE_ACCOUNT_ROLES',
  renameAccount: 'RENAME_ACCOUNT_ROLES',
  setAccountActive: 'SET_ACCOUNT_ACTIVE_ROLES',
  setAccountPosting: 'SET_ACCOUNT_POSTING_ROLES',
  setAccountParty: 'SET_ACCOUNT_PARTY_ROLES',
  loadChartTemplate: 'LOAD_CHART_TEMPLATE_ROLES',
  createFiscalYear: 'MANAGE_FISCAL_YEAR_ROLES',
  postEntry: 'POST_ENTRY_ROLES',
  reverseEntry: 'REVERSE_ENTRY_ROLES',
  writeNotes: 'WRITE_NOTES_ROLES',
  declareNotes: 'DECLARE_NOTES_ROLES',
  renameAccountWithEntries: 'RENAME_ACCOUNT_WITH_ENTRIES_ROLES',
  changePeriodStatus: 'CHANGE_PERIOD_STATUS_ROLES',
  manageJournals: 'MANAGE_JOURNAL_ROLES',
  changeBaseCurrency: 'CHANGE_BASE_CURRENCY_ROLES',
};

describe('permisos de la interfaz = permisos del backend', () => {
  const table = backendTable();

  it('el archivo del backend se lee y tiene las tablas esperadas', () => {
    for (const name of Object.values(MAPPING)) expect(table.has(name), name).toBe(true);
    expect(table.get('READ_ROLES')).toEqual(['admin', 'accountant', 'viewer']);
  });

  it.each(Object.entries(MAPPING))(
    'el permiso %s da exactamente los roles de %s',
    (permission, constant) => {
      const expected = table.get(constant) ?? [];
      for (const role of ALL_ROLES) {
        expect(can(role, permission as AccountingPermission), `${permission} para ${role}`).toBe(
          expected.includes(role),
        );
      }
    },
  );
});
