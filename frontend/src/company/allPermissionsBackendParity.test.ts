/**
 * Paridad completa de `permissions.ts` con el backend: cada tabla `*_ROLES` de cada
 * backend/apps/<app>/permissions.py y cada `action_roles` de las vistas de core
 * (membresías, invitaciones y auditoría) tiene su permiso en la interfaz, con los mismos
 * roles. Si el backend añade una tabla que la interfaz no conoce, o cambia los roles de
 * una, falla aquí (y con ella la ayuda de roles de Usuarios, que se genera de
 * permissions.ts). Reutiliza el lector de `salesPermissionsBackendParity.test.ts`.
 */
import { describe, expect, it } from 'vitest';
import accountingPy from '../../../backend/apps/accounting/permissions.py?raw';
import corePy from '../../../backend/apps/core/permissions.py?raw';
import dashboardAccessPy from '../../../backend/apps/core/dashboard_access.py?raw';
import dashboardActivityPy from '../../../backend/apps/core/dashboard_activity.py?raw';
import invitationsPy from '../../../backend/apps/core/invitations.py?raw';
import membershipsPy from '../../../backend/apps/core/memberships.py?raw';
import coreViewsPy from '../../../backend/apps/core/views.py?raw';
import noticesPy from '../../../backend/apps/core/notices.py?raw';
import invoicingPy from '../../../backend/apps/invoicing/permissions.py?raw';
import partiesPy from '../../../backend/apps/parties/permissions.py?raw';
import payrollPy from '../../../backend/apps/payroll/permissions.py?raw';
import type { Role } from '../api/contract';
import { ALL_ROLES, pythonRoleTable } from '../test/pythonRoleTable';
import { can, type Permission, PERMISSION_NAMES } from './permissions';

/** Todos los archivos de permisos del backend: uno nuevo hay que añadirlo aquí. */
const PERMISSION_FILES = import.meta.glob<string>('../../../backend/apps/*/permissions.py', {
  query: '?raw',
  import: 'default',
  eager: true,
});

const FILES: Record<string, string> = {
  accounting: accountingPy,
  core: corePy,
  invoicing: invoicingPy,
  parties: partiesPy,
  payroll: payrollPy,
};

/** Tabla del backend (`app.NOMBRE`) → permisos de la interfaz con exactamente sus roles. */
const TABLES: Record<string, readonly Permission[]> = {
  'payroll.PAYROLL_ROLES': ['managePayroll'],
  'accounting.READ_ROLES': ['readCompanyData'],
  'accounting.REPORT_ROLES': ['readCompanyData'],
  'accounting.CREATE_ACCOUNT_ROLES': ['createAccount'],
  'accounting.RENAME_ACCOUNT_ROLES': ['renameAccount'],
  'accounting.RENAME_ACCOUNT_WITH_ENTRIES_ROLES': ['renameAccountWithEntries'],
  'accounting.SET_ACCOUNT_ACTIVE_ROLES': ['setAccountActive'],
  'accounting.SET_ACCOUNT_POSTING_ROLES': ['setAccountPosting'],
  'accounting.SET_ACCOUNT_PARTY_ROLES': ['setAccountParty'],
  'accounting.POST_ENTRY_ROLES': ['postEntry'],
  'accounting.REVERSE_ENTRY_ROLES': ['reverseEntry'],
  'accounting.CHANGE_BASE_CURRENCY_ROLES': ['changeBaseCurrency'],
  'accounting.MANAGE_JOURNAL_ROLES': ['manageJournals'],
  'accounting.LOAD_CHART_TEMPLATE_ROLES': ['loadChartTemplate'],
  'accounting.MANAGE_FISCAL_YEAR_ROLES': ['createFiscalYear'],
  'accounting.CHANGE_PERIOD_STATUS_ROLES': ['changePeriodStatus'],
  'accounting.WRITE_NOTES_ROLES': ['writeNotes'],
  'accounting.DECLARE_NOTES_ROLES': ['declareNotes'],
  'core.VIEW_INTERNAL_USER_EMAIL_ROLES': ['viewInternalUserEmail'],
  'invoicing.READ_ROLES': ['readCompanyData'],
  'invoicing.REPORT_ROLES': ['readCompanyData'],
  'invoicing.PURCHASE_REPORT_ROLES': ['readCompanyData'],
  'invoicing.MANAGE_INVOICE_ROLES': ['manageSalesInvoice'],
  'invoicing.ISSUE_INVOICE_ROLES': ['issueSalesInvoice'],
  'invoicing.MANAGE_FISCAL_PROFILE_ROLES': ['manageFiscalProfile'],
  'invoicing.MANAGE_INVOICING_SETTINGS_ROLES': ['manageInvoicingSettings'],
  'invoicing.VIEW_CUSTOMER_ADDRESS_ROLES': ['viewSalesInternalData'],
  'invoicing.VIEW_INTERNAL_DATA_ROLES': ['viewSalesInternalData', 'viewPurchaseInternalData'],
  'invoicing.MANAGE_PURCHASE_INVOICE_ROLES': ['managePurchaseInvoice'],
  'invoicing.REGISTER_PURCHASE_INVOICE_ROLES': ['registerPurchaseInvoice'],
  'invoicing.MANAGE_PURCHASING_SETTINGS_ROLES': ['managePurchasingSettings'],
  'invoicing.VIEW_SUPPLIER_ADDRESS_ROLES': ['viewPurchaseInternalData'],
  'parties.READ_ROLES': ['readCompanyData'],
  'parties.MANAGE_PARTY_ROLES': ['manageParty'],
  'parties.VIEW_CONTACT_ROLES': ['viewPartyContact'],
};

const ROLE_NAMES: Record<string, Role> = {
  'Role.ADMIN': 'admin',
  'Role.ACCOUNTANT': 'accountant',
  'Role.VIEWER': 'viewer',
};

/** Roles de cada acción de las vistas de un archivo (`action_roles = {"get": (…), …}`). */
function actionRoles(source: string, viewName?: string): Role[][] {
  const scope =
    viewName === undefined
      ? source
      : (new RegExp(`class ${viewName}\\b[\\s\\S]*?(?=\\nclass |$)`).exec(source)?.[0] ?? '');
  const result: Role[][] = [];
  for (const block of scope.matchAll(/action_roles\s*=\s*\{([^}]*)\}/g)) {
    for (const entry of (block[1] ?? '').matchAll(/"(\w+)":\s*\(([^)]*)\)/g)) {
      result.push(
        (entry[2] ?? '')
          .split(',')
          .map((item) => item.trim())
          .filter(Boolean)
          .map((item) => {
            const role = ROLE_NAMES[item];
            if (!role) throw new Error(`Rol desconocido: ${item}`);
            return role;
          }),
      );
    }
  }
  return result;
}

function expectSameRoles(permission: Permission, roles: readonly Role[], source: string) {
  for (const role of ALL_ROLES) {
    expect(can(role, permission), `${permission} / ${role} (${source})`).toBe(roles.includes(role));
  }
}

describe('permissions.ts = todas las tablas de permisos del backend', () => {
  it('no hay archivos de permisos del backend sin revisar', () => {
    const apps = Object.keys(PERMISSION_FILES)
      .map((path) => /apps\/(\w+)\/permissions\.py$/.exec(path)?.[1])
      .sort();
    expect(apps).toEqual(Object.keys(FILES).sort());
  });

  it.each(Object.entries(FILES))(
    'cada tabla *_ROLES de %s tiene su permiso en la interfaz',
    (app, source) => {
      const declared = [...source.matchAll(/^([A-Z_]+_ROLES)\s*=/gm)].map((m) => m[1] ?? '');
      const parsed = pythonRoleTable(source);
      for (const name of declared) {
        // Una tabla escrita en varias líneas o con otra forma no se leería: que se vea.
        expect(parsed.has(name), `${app}.${name} no se ha podido leer`).toBe(true);
        expect(
          TABLES[`${app}.${name}`],
          `${app}.${name} sin permiso en permissions.ts`,
        ).toBeDefined();
      }
      // Y ninguna tabla de la lista ha desaparecido del backend.
      const listed = Object.keys(TABLES).filter((key) => key.startsWith(`${app}.`));
      expect(listed.sort()).toEqual(declared.map((name) => `${app}.${name}`).sort());
    },
  );

  it.each(Object.entries(TABLES))('%s da los mismos roles que %s', (key, permissions) => {
    const [app = '', name = ''] = key.split('.');
    const roles = pythonRoleTable(FILES[app] ?? '').get(name);
    expect(roles, key).toBeDefined();
    for (const permission of permissions) expectSameRoles(permission, roles ?? [], key);
  });

  it('manageUsers = roles de todas las acciones de membresías e invitaciones', () => {
    const actions = [...actionRoles(membershipsPy), ...actionRoles(invitationsPy)];
    expect(actions.length).toBeGreaterThanOrEqual(5);
    for (const roles of actions) expectSameRoles('manageUsers', roles, 'action_roles');
  });

  it('viewAuditLog = action_roles de AuditLogListView', () => {
    const actions = actionRoles(coreViewsPy, 'AuditLogListView');
    expect(actions).toHaveLength(1);
    expectSameRoles('viewAuditLog', actions[0] ?? [], 'AuditLogListView');
  });

  it('viewNotices = action_roles de NoticesView', () => {
    const actions = actionRoles(noticesPy, 'NoticesView');
    expect(actions).toHaveLength(1);
    expectSameRoles('viewNotices', actions[0] ?? [], 'NoticesView');
  });

  it('manageDashboard = ACTIVITY_ROLES y action_roles de DashboardAccessView', () => {
    const access = actionRoles(dashboardAccessPy, 'DashboardAccessView');
    expect(access).toHaveLength(1);
    expectSameRoles('manageDashboard', access[0] ?? [], 'DashboardAccessView');
    const activity = /^ACTIVITY_ROLES\s*=\s*\(([^)]*)\)/m.exec(dashboardActivityPy)?.[1] ?? '';
    const roles = activity
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean)
      .map((item) => ROLE_NAMES[item]);
    expect(roles.length).toBeGreaterThan(0);
    expect(roles.every((role) => role !== undefined)).toBe(true);
    expectSameRoles('manageDashboard', roles as Role[], 'ACTIVITY_ROLES');
    // La vista de actividad usa esa tabla (y no otra).
    expect(dashboardActivityPy).toMatch(/action_roles\s*=\s*\{\s*"get":\s*ACTIVITY_ROLES\s*\}/);
  });

  it('todo permiso de la interfaz sale de alguna tabla o vista del backend', () => {
    const fromBackend = new Set<Permission>([
      ...Object.values(TABLES).flat(),
      'manageUsers',
      'viewAuditLog',
      'viewNotices',
      'manageDashboard',
    ]);
    expect([...PERMISSION_NAMES].filter((permission) => !fromBackend.has(permission))).toEqual([]);
  });
});
