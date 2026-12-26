/** Claves de caché. Los datos de empresa llevan siempre el id de la empresa. */
import type { AuditQuery } from '../api/audit';
import type { PartyListQuery, ReportPeriod } from '../api/contract';
import type { EntryListQuery, GeneralJournalQuery } from '../api/entryContract';
import type { PartyLedgerQuery } from '../api/parties';
import type {
  PurchaseInvoiceListQuery,
  ReceivedInvoicesQuery,
} from '../api/purchaseInvoiceContract';
import type { SalesInvoiceListQuery } from '../api/salesInvoiceContract';

export const COMPANY_SCOPE = 'company';

export const queryKeys = {
  company: (companyId: string) => [COMPANY_SCOPE, companyId] as const,
  accounts: (companyId: string) => [COMPANY_SCOPE, companyId, 'accounts'] as const,
  /** Cuentas oficiales que faltan (solo admin). Cuelga de `accounts`: se invalidan juntas. */
  chartCompletion: (companyId: string, language: string) =>
    [COMPANY_SCOPE, companyId, 'accounts', 'completion', language] as const,
  fiscalYears: (companyId: string) => [COMPANY_SCOPE, companyId, 'fiscal-years'] as const,
  /** Todo lo de terceros de una empresa (lista, fichas e informes por tercero). */
  parties: (companyId: string) => [COMPANY_SCOPE, companyId, 'parties'] as const,
  partyList: (companyId: string, query: PartyListQuery) =>
    [COMPANY_SCOPE, companyId, 'parties', 'list', query] as const,
  party: (companyId: string, partyId: string) =>
    [COMPANY_SCOPE, companyId, 'parties', 'detail', partyId] as const,
  partyLedger: (companyId: string, partyId: string, query: PartyLedgerQuery) =>
    [COMPANY_SCOPE, companyId, 'parties', 'ledger', partyId, query] as const,
  partyBalance: (
    companyId: string,
    partyId: string,
    period: ReportPeriod,
    flags: { isCustomer: boolean; isSupplier: boolean },
  ) => [COMPANY_SCOPE, companyId, 'parties', 'balance', partyId, period, flags] as const,
  notices: (companyId: string) => [COMPANY_SCOPE, companyId, 'notices'] as const,
  journals: (companyId: string) => [COMPANY_SCOPE, companyId, 'journals'] as const,
  /** Todo lo de asientos de una empresa (lista y detalles). */
  entries: (companyId: string) => [COMPANY_SCOPE, companyId, 'entries'] as const,
  entryList: (companyId: string, query: EntryListQuery) =>
    [COMPANY_SCOPE, companyId, 'entries', 'list', query] as const,
  entry: (companyId: string, entryId: string) =>
    [COMPANY_SCOPE, companyId, 'entries', 'detail', entryId] as const,
  /**
   * Borrador del alta de asiento: solo en memoria (en esta caché, sin consulta al
   * servidor). Se borra al cerrar sesión, como todo lo de la empresa.
   */
  entryDraft: (companyId: string) => [COMPANY_SCOPE, companyId, 'entry-draft'] as const,
  /** Informes «Libro diario» y «Centralización». */
  journalReports: (companyId: string) => [COMPANY_SCOPE, companyId, 'journal-reports'] as const,
  closing: (companyId: string) => [COMPANY_SCOPE, companyId, 'journal-reports', 'closing'] as const,
  generalJournal: (companyId: string, query: GeneralJournalQuery) =>
    [COMPANY_SCOPE, companyId, 'journal-reports', 'general', query] as const,
  centralization: (companyId: string, period: ReportPeriod | null) =>
    [COMPANY_SCOPE, companyId, 'journal-reports', 'centralization', period] as const,
  /** Estados financieros de todos los ejercicios e idiomas. */
  statements: (companyId: string) =>
    [COMPANY_SCOPE, companyId, 'journal-reports', 'statements'] as const,
  financialStatements: (companyId: string, fiscalYearId: string, language: string) =>
    [COMPANY_SCOPE, companyId, 'journal-reports', 'statements', fiscalYearId, language] as const,
  /** Todo lo de compras de una empresa (lista, detalles, configuración y libro). */
  purchases: (companyId: string) => [COMPANY_SCOPE, companyId, 'purchases'] as const,
  purchaseInvoiceList: (companyId: string, query: PurchaseInvoiceListQuery) =>
    [COMPANY_SCOPE, companyId, 'purchases', 'list', query] as const,
  purchaseInvoice: (companyId: string, invoiceId: string) =>
    [COMPANY_SCOPE, companyId, 'purchases', 'detail', invoiceId] as const,
  purchasingSettings: (companyId: string) =>
    [COMPANY_SCOPE, companyId, 'purchases', 'settings'] as const,
  receivedInvoices: (companyId: string, query: ReceivedInvoicesQuery) =>
    [COMPANY_SCOPE, companyId, 'purchases', 'received-book', query] as const,
  /** Todo lo de ventas de una empresa (lista y detalles). */
  sales: (companyId: string) => [COMPANY_SCOPE, companyId, 'sales'] as const,
  salesInvoiceList: (companyId: string, query: SalesInvoiceListQuery) =>
    [COMPANY_SCOPE, companyId, 'sales', 'list', query] as const,
  salesInvoice: (companyId: string, invoiceId: string) =>
    [COMPANY_SCOPE, companyId, 'sales', 'detail', invoiceId] as const,
  invoicingSettings: (companyId: string) =>
    [COMPANY_SCOPE, companyId, 'sales', 'settings'] as const,
  /**
   * Borrador del alta de factura de venta aún sin guardar: solo en memoria (en esta
   * caché, sin consulta al servidor), fuera de `sales` para que no lo toque una
   * invalidación. Se borra al cerrar sesión, como todo lo de la empresa.
   */
  salesNewDraft: (companyId: string) => [COMPANY_SCOPE, companyId, 'sales-new-draft'] as const,
  /** Dashboard de Inicio (función C): cifras del ejercicio en curso. */
  dashboard: (companyId: string) => [COMPANY_SCOPE, companyId, 'dashboard'] as const,
  /** Columna de actividad del dashboard (solo administradores). */
  dashboardActivity: (companyId: string) =>
    [COMPANY_SCOPE, companyId, 'dashboard', 'activity'] as const,
  /** Gestión de usuarios (solo admin): accesos e invitaciones pendientes. */
  /** Verificación en dos pasos de la persona de la sesión en esta empresa. */
  twoFactor: (companyId: string) => [COMPANY_SCOPE, companyId, 'two-factor'] as const,
  users: (companyId: string) => [COMPANY_SCOPE, companyId, 'users'] as const,
  memberList: (companyId: string, page: number, search: string) =>
    [COMPANY_SCOPE, companyId, 'users', 'members', page, search] as const,
  invitationList: (companyId: string, page: number) =>
    [COMPANY_SCOPE, companyId, 'users', 'invitations', page] as const,
  auditLog: (companyId: string, query: AuditQuery) =>
    [COMPANY_SCOPE, companyId, 'audit', 'list', query] as const,
  auditPeople: (companyId: string) => [COMPANY_SCOPE, companyId, 'audit', 'people'] as const,
};
