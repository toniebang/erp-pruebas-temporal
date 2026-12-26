/**
 * Qué puede hacer cada rol en la interfaz. Copia de las tablas del backend
 * (backend/apps/accounting/permissions.py, backend/apps/parties/permissions.py,
 * backend/apps/invoicing/permissions.py y backend/apps/core): el
 * backend manda y vuelve a comprobarlo siempre; aquí solo sirve para no ofrecer botones que acabarían en «Tu rol no permite
 * esta acción». Si el backend cambia la tabla, se cambia aquí (y sus pruebas).
 */
import type { Role } from '../api/contract';

const ACCOUNTING_PERMISSIONS = {
  /** CREATE_ACCOUNT_ROLES */
  createAccount: ['admin', 'accountant'],
  /** RENAME_ACCOUNT_ROLES (con movimientos, solo admin: lo decide el servidor). */
  renameAccount: ['admin', 'accountant'],
  /** RENAME_ACCOUNT_WITH_ENTRIES_ROLES: renombrar una cuenta que ya tiene movimientos. */
  renameAccountWithEntries: ['admin'],
  /** SET_ACCOUNT_ACTIVE_ROLES */
  setAccountActive: ['admin'],
  /** SET_ACCOUNT_POSTING_ROLES (también crear una cuenta solo de agrupación). */
  setAccountPosting: ['admin'],
  /** SET_ACCOUNT_PARTY_ROLES (también crear una cuenta que exige tercero). */
  setAccountParty: ['admin'],
  /** LOAD_CHART_TEMPLATE_ROLES */
  loadChartTemplate: ['admin'],
  /** MANAGE_FISCAL_YEAR_ROLES */
  createFiscalYear: ['admin'],
  /** CHANGE_PERIOD_STATUS_ROLES: bloquear, desbloquear y cerrar periodos. */
  changePeriodStatus: ['admin'],
  /** MANAGE_JOURNAL_ROLES: crear, renombrar, activar y desactivar diarios. */
  manageJournals: ['admin'],
  /** CHANGE_BASE_CURRENCY_ROLES (solo sin asientos ni facturas: lo decide el servidor). */
  changeBaseCurrency: ['admin'],
  /** POST_ENTRY_ROLES: contabilizar asientos. */
  postEntry: ['admin', 'accountant'],
  /** REVERSE_ENTRY_ROLES: revertir asientos. */
  reverseEntry: ['admin', 'accountant'],
  /** WRITE_NOTES_ROLES: textos de las notas a los estados financieros. */
  writeNotes: ['admin', 'accountant'],
  /** DECLARE_NOTES_ROLES: declaración de conformidad con el SYSCOHADA (nota 2). */
  declareNotes: ['admin'],
} as const satisfies Record<string, readonly Role[]>;

export type AccountingPermission = keyof typeof ACCOUNTING_PERMISSIONS;

/**
 * Terceros: copia de backend/apps/parties/permissions.py (y de
 * `VIEW_INTERNAL_USER_EMAIL_ROLES` de backend/apps/core/permissions.py).
 */
const PARTY_PERMISSIONS = {
  /** MANAGE_PARTY_ROLES: crear, editar, activar y desactivar. */
  manageParty: ['admin', 'accountant'],
  /**
   * VIEW_CONTACT_ROLES y VIEW_INTERNAL_USER_EMAIL_ROLES (ficha completa, D-065): solo
   * estos roles ven y editan dirección, email, teléfono y notas.
   */
  viewPartyContact: ['admin', 'accountant'],
} as const satisfies Record<string, readonly Role[]>;

export type PartyPermission = keyof typeof PARTY_PERMISSIONS;

/** Facturas de compra: copia de backend/apps/invoicing/permissions.py (función 6b). */
const PURCHASE_PERMISSIONS = {
  /** MANAGE_PURCHASE_INVOICE_ROLES: crear, editar y borrar borradores. */
  managePurchaseInvoice: ['admin', 'accountant'],
  /** REGISTER_PURCHASE_INVOICE_ROLES: registrar (contabiliza el asiento). */
  registerPurchaseInvoice: ['admin', 'accountant'],
  /**
   * VIEW_SUPPLIER_ADDRESS_ROLES y VIEW_INTERNAL_DATA_ROLES: dirección del proveedor y
   * observaciones (el lector no las recibe ni las edita).
   */
  viewPurchaseInternalData: ['admin', 'accountant'],
  /**
   * MANAGE_PURCHASING_SETTINGS_ROLES: configuración de compras (diario de compras, cuenta
   * de proveedores, cuenta de gasto por defecto y prefijos de gasto).
   */
  managePurchasingSettings: ['admin', 'accountant'],
} as const satisfies Record<string, readonly Role[]>;

export type PurchasePermission = keyof typeof PURCHASE_PERMISSIONS;

/** Facturas de venta: copia de backend/apps/invoicing/permissions.py (función 6a). */
const SALES_PERMISSIONS = {
  /** MANAGE_INVOICE_ROLES: crear, editar y borrar borradores. */
  manageSalesInvoice: ['admin', 'accountant'],
  /** ISSUE_INVOICE_ROLES: emitir (numera y contabiliza el asiento). */
  issueSalesInvoice: ['admin', 'accountant'],
  /**
   * VIEW_CUSTOMER_ADDRESS_ROLES, VIEW_INTERNAL_DATA_ROLES y VIEW_INTERNAL_USER_EMAIL_ROLES
   * (`invoice_detail_serializer_class`): dirección del cliente, observaciones y emails de
   * quien creó y emitió. El lector no los recibe.
   */
  viewSalesInternalData: ['admin', 'accountant'],
  /**
   * MANAGE_INVOICING_SETTINGS_ROLES: configuración de facturación (diario de ventas, cuenta
   * de clientes, cuenta de ingresos por defecto y prefijos de ingresos).
   */
  manageInvoicingSettings: ['admin', 'accountant'],
  /** MANAGE_FISCAL_PROFILE_ROLES: datos fiscales y mercantiles de la empresa (emisor). */
  manageFiscalProfile: ['admin'],
} as const satisfies Record<string, readonly Role[]>;

export type SalesPermission = keyof typeof SALES_PERMISSIONS;

/** Comunes a todos los módulos: copia de backend/apps/core/permissions.py. */
const CORE_PERMISSIONS = {
  /**
   * READ_ROLES y REPORT_ROLES de cada módulo (y PURCHASE_REPORT_ROLES): consultar los
   * datos, los informes y los libros, y descargar sus CSV y PDF.
   */
  readCompanyData: ['admin', 'accountant', 'viewer'],
  /**
   * VIEW_INTERNAL_USER_EMAIL_ROLES: ven el email de los usuarios internos (quién
   * contabilizó un asiento...). El backend no se lo envía al lector (D-093).
   */
  viewInternalUserEmail: ['admin', 'accountant'],
  /**
   * Gestión de usuarios (D-152): `action_roles` de las vistas de
   * backend/apps/core/memberships.py e invitations.py (listar, cambiar el rol, retirar el
   * acceso, invitar, reenviar y cancelar invitaciones).
   */
  manageUsers: ['admin'],
  /** `action_roles` de `AuditLogListView` (backend/apps/core/views.py): auditoría. */
  viewAuditLog: ['admin'],
  /** `action_roles` de `NoticesView` (backend/apps/core/notices.py): campana de avisos. */
  viewNotices: ['admin'],
  /**
   * Dashboard de Inicio (D-186, P-C1): `ACTIVITY_ROLES` de backend/apps/core/
   * dashboard_activity.py (columna de actividad) y `action_roles` de
   * `DashboardAccessView` (conceder o retirar el acceso al dashboard desde Ajustes). Ver
   * las cifras no depende del rol sino de `can_view_dashboard` de `/api/me/`.
   */
  manageDashboard: ['admin'],
  managePayroll: ['admin', 'hr'],
} as const satisfies Record<string, readonly Role[]>;

export type CorePermission = keyof typeof CORE_PERMISSIONS;
export type Permission =
  AccountingPermission | PartyPermission | PurchasePermission | SalesPermission | CorePermission;

const PERMISSIONS: Record<Permission, readonly Role[]> = {
  ...ACCOUNTING_PERMISSIONS,
  ...PARTY_PERMISSIONS,
  ...PURCHASE_PERMISSIONS,
  ...SALES_PERMISSIONS,
  ...CORE_PERMISSIONS,
};

/** Todos los permisos de la tabla (la ayuda de roles de Usuarios comprueba que los cubre). */
export const PERMISSION_NAMES = Object.keys(PERMISSIONS) as readonly Permission[];

export function can(role: Role, permission: Permission): boolean {
  return PERMISSIONS[permission].includes(role);
}

export function canManagePayroll(user: import('../api/contract').CurrentUser) {
  return user.canManagePayroll === true || can(user.company.role, 'managePayroll');
}
