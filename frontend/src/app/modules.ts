import { DASHBOARD_ACCESS_PATH } from '../dashboard/links';

/** Módulos del menú lateral, en orden. Los que no tienen pantalla llevan a «Próximamente». */
export const ACCOUNTING_MODULES = [
  { path: '/chart-of-accounts', labelKey: 'nav.chartOfAccounts', icon: 'accounts' },
  { path: '/entries', labelKey: 'nav.entries', icon: 'entries' },
  { path: '/journal', labelKey: 'nav.journal', icon: 'journal' },
  { path: '/ledger', labelKey: 'nav.ledger', icon: 'ledger' },
  { path: '/trial-balance', labelKey: 'nav.trialBalance', icon: 'balance' },
  { path: '/financial-statements', labelKey: 'nav.financialStatements', icon: 'statements' },
  { path: '/parties', labelKey: 'nav.parties', icon: 'parties' },
] as const;

export const INVOICE_MODULES = [
  { path: '/sales-invoices', labelKey: 'nav.salesInvoices', icon: 'sales' },
  { path: '/purchase-invoices', labelKey: 'nav.purchaseInvoices', icon: 'purchases' },
] as const;

export const CLOSING_MODULES = [
  { path: '/periods', labelKey: 'nav.periods', icon: 'periods' },
  { path: '/closing', labelKey: 'nav.closing', icon: 'closing' },
] as const;

export const MODULES = [...ACCOUNTING_MODULES, ...INVOICE_MODULES, ...CLOSING_MODULES] as const;

export type ModuleDefinition = (typeof MODULES)[number];
export type ModulePath = ModuleDefinition['path'];

/**
 * Pantallas de administración: solo para quien tiene el permiso (en el menú lateral, en
 * el buscador y en las rutas). Van al final del menú.
 */
export const ADMIN_MODULES = [
  {
    path: '/payroll/employees',
    labelKey: 'nav.employees',
    icon: 'employees',
    permission: 'managePayroll',
  },
  {
    path: '/payroll/incidents',
    labelKey: 'nav.incidents',
    icon: 'calendar',
    permission: 'managePayroll',
  },
  {
    path: '/payroll/advances',
    labelKey: 'nav.advances',
    icon: 'advances',
    permission: 'managePayroll',
  },
  {
    path: '/payroll/monthly',
    labelKey: 'nav.monthlyPayroll',
    icon: 'invoice',
    permission: 'managePayroll',
  },
  { path: '/users', labelKey: 'nav.users', icon: 'users', permission: 'manageUsers' },
  { path: '/audit', labelKey: 'nav.audit', icon: 'audit', permission: 'viewAuditLog' },
  {
    path: DASHBOARD_ACCESS_PATH,
    labelKey: 'nav.dashboardAccess',
    icon: 'dashboard',
    permission: 'manageDashboard',
  },
] as const;

export type AdminModuleDefinition = (typeof ADMIN_MODULES)[number];
