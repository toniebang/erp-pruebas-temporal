/**
 * Configuración de la API en un único sitio.
 *
 * Ajustes que dependen del contrato final de autenticación del backend:
 * - `refreshHeaders`: cabecera anti-CSRF que exige el refresh (y el logout), si la exige.
 * - Las rutas de `endpoints`.
 */
export const apiConfig = {
  baseUrl: '/api',
  endpoints: {
    login: '/auth/login/',
    refresh: '/auth/refresh/',
    logout: '/auth/logout/',
    logoutAll: '/auth/logout-all/',
    // Segundo paso del login y verificación en dos pasos propia (backend/apps/core/two_factor_views.py).
    loginVerify: '/auth/login/verify/',
    twoFactor: '/auth/2fa/',
    // Contraseña olvidada (públicos, como el login) y cambio con la sesión abierta.
    passwordForgot: '/auth/password/forgot/',
    passwordReset: '/auth/password/reset/',
    passwordChange: '/auth/password/change/',
    me: '/me/',
    meName: '/me/name/',
    // Contabilidad (backend/apps/accounting/urls.py). La empresa es la del Host.
    accounts: '/accounting/accounts/',
    loadChartTemplate: '/accounting/accounts/load-template/',
    completeChartTemplate: '/accounting/accounts/complete-template/',
    fiscalYears: '/accounting/fiscal-years/',
    journals: '/accounting/journals/',
    entries: '/accounting/entries/',
    generalJournal: '/accounting/reports/general-journal/',
    centralization: '/accounting/reports/centralization/',
    // Terceros (backend/apps/parties/urls.py) y sus informes. La empresa es la del Host.
    parties: '/parties/',
    employees: '/payroll/employees/',
    incidents: '/payroll/incidents/',
    monthly: '/payroll/monthly/',
    notices: '/notices/',
    advances: '/payroll/advances/',
    loans: '/payroll/loans/',
    payrollSettings: '/payroll/settings/',
    ledger: '/accounting/reports/ledger/',
    trialBalance: '/accounting/reports/trial-balance/',
    financialStatements: '/accounting/reports/financial-statements/',
    partyLedger: '/accounting/reports/party-ledger/',
    partyBalance: '/accounting/reports/party-balance/',
    // Facturas de venta y de compra (backend/apps/invoicing/urls.py).
    salesInvoices: '/invoicing/invoices/',
    invoicingSettings: '/invoicing/settings/',
    purchaseInvoices: '/invoicing/purchase-invoices/',
    purchaseSettings: '/invoicing/purchase-settings/',
    receivedInvoices: '/invoicing/reports/received-invoices/',
    // Usuarios de la empresa (backend/apps/core/memberships.py e invitations.py, D-152).
    memberships: '/memberships/',
    invitations: '/invitations/',
    // Auditoría (backend/apps/core/audit_log.py, D-269).
    auditLog: '/audit-log/',
    auditPeople: '/audit-log/people/',
    // Dashboard de Inicio (función C, docs/dashboard.md): cifras y actividad reciente.
    dashboard: '/dashboard/',
    dashboardActivity: '/dashboard/activity/',
    // Públicos, sin sesión, en el subdominio de la empresa (como el login).
    invitationLookup: '/invitations/lookup/',
    invitationAccept: '/invitations/accept/',
  },
  /** Acciones sobre un tercero: POST `parties/{id}/{acción}/`. */
  partyActions: {
    edit: 'edit',
    activate: 'activate',
    deactivate: 'deactivate',
  },
  /** Cabecera opcional de las altas: un reintento con la misma clave no crea otro registro. */
  idempotencyHeader: 'Idempotency-Key',
  /** Acciones sobre una cuenta: POST `accounts/{id}/{acción}/` con cuerpo vacío o `{ name }`. */
  accountActions: {
    rename: 'rename',
    activate: 'activate',
    deactivate: 'deactivate',
    allowPosting: 'allow-posting',
    disallowPosting: 'disallow-posting',
    requireParty: 'require-party',
    unrequireParty: 'unrequire-party',
  },
  /**
   * Zona horaria con la que el backend calcula «hoy» (settings.TIME_ZONE, la misma para
   * todas las empresas; ARCHITECTURE.md, D-053). El selector la usa para elegir el
   * ejercicio de hoy, así coincide con lo que el servidor considera hoy.
   */
  businessTimeZone: 'Africa/Malabo',
  /** Cabeceras extra de las peticiones que usan la cookie del refresh (anti-CSRF). */
  cookieAuthHeaders: { 'X-Requested-With': 'XMLHttpRequest' } as Readonly<Record<string, string>>,
  /**
   * Nombre del Web Lock que serializa el refresh entre pestañas. Los Web Locks y el
   * BroadcastChannel son por origen: como cada empresa tiene su propio origen
   * (`<subdominio>.<dominio base>`), solo coordinan las pestañas de la misma empresa, que
   * son las que comparten la cookie del refresh.
   */
  refreshLockName: 'ohadaerp-auth-refresh',
  /** Canal entre pestañas (del mismo origen) para avisar de un cierre de sesión. */
  broadcastChannelName: 'ohadaerp-auth',
} as const;
