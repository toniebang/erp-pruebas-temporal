import type { Role } from '../api/contract';
import { can, type Permission } from '../company/permissions';

/**
 * Lo que explica la ayuda de roles de Usuarios (D-194), sacado de la tabla de permisos
 * (`company/permissions.ts`), que copia la del backend. Cada capacidad agrupa permisos que
 * tienen exactamente los mismos roles; las pruebas comprueban que entre todas cubren la
 * tabla entera, así que un permiso nuevo obliga a explicarlo aquí.
 */
export const ROLE_CAPABILITIES = [
  { key: 'read', permissions: ['readCompanyData'] },
  { key: 'entries', permissions: ['postEntry', 'reverseEntry'] },
  { key: 'notes', permissions: ['writeNotes'] },
  { key: 'accounts', permissions: ['createAccount', 'renameAccount'] },
  { key: 'parties', permissions: ['manageParty', 'viewPartyContact'] },
  { key: 'sales', permissions: ['manageSalesInvoice', 'issueSalesInvoice'] },
  { key: 'purchases', permissions: ['managePurchaseInvoice', 'registerPurchaseInvoice'] },
  { key: 'invoiceSettings', permissions: ['manageInvoicingSettings', 'managePurchasingSettings'] },
  {
    key: 'internalData',
    permissions: ['viewSalesInternalData', 'viewPurchaseInternalData', 'viewInternalUserEmail'],
  },
  {
    key: 'chartSetup',
    permissions: [
      'loadChartTemplate',
      'setAccountActive',
      'setAccountPosting',
      'setAccountParty',
      'renameAccountWithEntries',
    ],
  },
  { key: 'journals', permissions: ['manageJournals'] },
  { key: 'fiscalYears', permissions: ['createFiscalYear', 'changePeriodStatus'] },
  { key: 'declaration', permissions: ['declareNotes'] },
  { key: 'company', permissions: ['manageFiscalProfile', 'changeBaseCurrency'] },
  { key: 'audit', permissions: ['viewAuditLog'] },
  { key: 'notices', permissions: ['viewNotices'] },
  { key: 'users', permissions: ['manageUsers'] },
  { key: 'dashboard', permissions: ['manageDashboard'] },
  { key: 'payroll', permissions: ['managePayroll'] },
] as const satisfies readonly { key: string; permissions: readonly Permission[] }[];

export type RoleCapability = (typeof ROLE_CAPABILITIES)[number];
export type CapabilityKey = RoleCapability['key'];

/** Orden de la ayuda: RR. HH. es independiente de la jerarquía contable. */
export const ROLE_HELP_ORDER = [
  'viewer',
  'accountant',
  'admin',
  'hr',
] as const satisfies readonly Role[];

export function hasCapability(role: Role, capability: RoleCapability): boolean {
  return capability.permissions.every((permission) => can(role, permission));
}

/** Lo que un rol añade al anterior de `ROLE_HELP_ORDER` (todo, para el primero). */
export function addedCapabilities(role: Role): CapabilityKey[] {
  const index = ROLE_HELP_ORDER.indexOf(role);
  const previous = index > 0 && role !== 'hr' ? ROLE_HELP_ORDER[index - 1] : undefined;
  return ROLE_CAPABILITIES.filter(
    (capability) =>
      hasCapability(role, capability) &&
      (previous === undefined || !hasCapability(previous, capability)),
  ).map((capability) => capability.key);
}
