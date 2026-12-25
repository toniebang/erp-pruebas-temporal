import { MonthlyPage } from '../payroll/MonthlyPage';
import { AdvancesPage } from '../payroll/AdvancesPage';
import { IncidentsPage } from '../payroll/IncidentsPage';
import type { ComponentType } from 'react';
import { Navigate, Route, Routes, useLocation } from 'react-router';
import { FORGOT_PASSWORD_PATH, RESET_PASSWORD_PATH } from '../api/password';
import { INVITATION_PATH } from '../api/usersContract';
import { AuditPage } from '../audit/AuditPage';
import { useAuth } from '../auth/authContext';
import { ClosingPage } from '../closing/Closing';
import { ChartOfAccountsPage } from '../chartOfAccounts/ChartOfAccountsPage';
import { DashboardAccessPage } from '../dashboard/DashboardAccessPage';
import { DASHBOARD_ACCESS_PATH } from '../dashboard/links';
import { can, canManagePayroll } from '../company/permissions';
import { EmployeePage } from '../payroll/EmployeePage';
import { EntriesPage } from '../entries/EntriesPage';
import { EntryDetailPage } from '../entries/EntryDetailPage';
import { NewEntryPage } from '../entries/NewEntryPage';
import { FinancialStatementsPage } from '../financialStatements/FinancialStatementsPage';
import { FiscalYearsPage } from '../fiscalYears/FiscalYearsPage';
import { InvitationPage } from '../invitations/InvitationPage';
import { LedgerPage, TrialBalancePage } from '../journalReports/AccountReports';
import { JournalReportsPage } from '../journalReports/JournalReportsPage';
import { AppLayout } from '../layout/AppLayout';
import { ComingSoonPage } from '../pages/ComingSoonPage';
import { HomePage } from '../pages/HomePage';
import { HOME_PAGE_PATH } from '../pages/homePath';
import { LoadingPage } from '../pages/LoadingPage';
import { LoginPage } from '../pages/LoginPage';
import { NoAccessPage } from '../pages/NoAccessPage';
import { PartiesPage } from '../parties/PartiesPage';
import { ForgotPasswordPage } from '../password/ForgotPasswordPage';
import { ResetPasswordPage } from '../password/ResetPasswordPage';
import { EmployeesPage } from '../payroll/EmployeesPage';
import { PartyDetailPage } from '../parties/PartyDetailPage';
import { PurchaseInvoiceFormPage } from '../purchases/PurchaseInvoiceFormPage';
import { PurchaseInvoiceRedirect } from '../purchases/PurchaseInvoiceRedirect';
import { PurchaseInvoicesPage } from '../purchases/PurchaseInvoicesPage';
import { SalesInvoiceFormPage } from '../sales/SalesInvoiceFormPage';
import { SalesInvoiceRedirect } from '../sales/SalesInvoiceRedirect';
import { SalesInvoicesPage } from '../sales/SalesInvoicesPage';
import { TwoFactorRequiredPage } from '../twoFactor/TwoFactorRequiredPage';
import { UsersPage } from '../users/UsersPage';
import { ADMIN_MODULES, MODULES, type ModulePath } from './modules';

const HOME_PATH = MODULES[0].path;

/** Pantallas ya hechas; el resto de módulos muestran «Próximamente». */
const PAGES: Partial<Record<ModulePath, ComponentType>> = {
  '/chart-of-accounts': ChartOfAccountsPage,
  '/entries': EntriesPage,
  '/journal': JournalReportsPage,
  '/ledger': LedgerPage,
  '/trial-balance': TrialBalancePage,
  '/financial-statements': FinancialStatementsPage,
  '/parties': PartiesPage,
  '/sales-invoices': SalesInvoicesPage,
  '/periods': FiscalYearsPage,
  '/closing': ClosingPage,
  '/purchase-invoices': PurchaseInvoicesPage,
};

/** Pantallas de administración ya hechas (solo con el permiso de su módulo). */
const ADMIN_PAGES: Record<(typeof ADMIN_MODULES)[number]['path'], ComponentType> = {
  '/users': UsersPage,
  '/audit': AuditPage,
  '/payroll/employees': EmployeesPage,
  '/payroll/incidents': IncidentsPage,
  '/payroll/monthly': MonthlyPage,
  '/payroll/advances': AdvancesPage,
};

/**
 * Rutas: /login sin menú; el resto dentro del menú lateral y solo con sesión. La
 * aceptación de una invitación y la contraseña nueva son públicas y no dependen de la
 * sesión: se muestran en cuanto se abren, también mientras se comprueba la sesión, para
 * quitar el token de la dirección sin esperar.
 */
export function AppRoutes() {
  const { state } = useAuth();
  const location = useLocation();

  if (location.pathname === INVITATION_PATH) return <InvitationPage />;
  if (location.pathname === RESET_PASSWORD_PATH) return <ResetPasswordPage />;

  if (state.status === 'loading') return <LoadingPage />;

  // Sesión sin acceso a la empresa de esta dirección: ninguna pantalla, solo el aviso.
  if (state.status === 'noAccess') return <NoAccessPage />;

  if (state.status === 'anonymous') {
    return (
      <Routes>
        <Route path="/login" element={<LoginPage notice={state.notice} />} />
        <Route path={FORGOT_PASSWORD_PATH} element={<ForgotPasswordPage />} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes>
    );
  }

  // Plazo de la verificación en dos pasos vencido: el servidor rechaza todo lo demás.
  if (state.user.twoFactor?.setupRequired) return <TwoFactorRequiredPage />;

  return (
    <Routes>
      <Route element={<AppLayout />}>
        {state.user.company.role !== 'hr' &&
          MODULES.map((module) => {
            const Page = PAGES[module.path];
            return (
              <Route
                key={module.path}
                path={module.path}
                element={Page ? <Page /> : <ComingSoonPage module={module} />}
              />
            );
          })}
        {ADMIN_MODULES.filter((module) =>
          module.permission === 'managePayroll'
            ? canManagePayroll(state.user)
            : can(state.user.company.role, module.permission),
        ).map((module) => {
          const Page = ADMIN_PAGES[module.path];
          return <Route key={module.path} path={module.path} element={<Page />} />;
        })}
        {canManagePayroll(state.user) && (
          <Route path="/payroll/employees/:employeeId" element={<EmployeePage />} />
        )}
        {can(state.user.company.role, 'manageDashboard') && (
          <Route path={DASHBOARD_ACCESS_PATH} element={<DashboardAccessPage />} />
        )}
        {state.user.company.role !== 'hr' && (
          <>
            <Route path={HOME_PAGE_PATH} element={<HomePage />} />
            <Route path="/sales-invoices/new" element={<SalesInvoiceFormPage />} />
            <Route path="/sales-invoices/:invoiceId" element={<SalesInvoiceRedirect />} />
            <Route path="/sales-invoices/:invoiceId/edit" element={<SalesInvoiceFormPage />} />
            <Route path="/parties/:partyId" element={<PartyDetailPage />} />
            <Route path="/entries/new" element={<NewEntryPage />} />
            <Route path="/entries/:entryId" element={<EntryDetailPage />} />
            <Route path="/purchase-invoices/new" element={<PurchaseInvoiceFormPage />} />
            <Route path="/purchase-invoices/:invoiceId" element={<PurchaseInvoiceRedirect />} />
            <Route
              path="/purchase-invoices/:invoiceId/edit"
              element={<PurchaseInvoiceFormPage />}
            />
          </>
        )}
        <Route
          path="*"
          element={
            <Navigate
              to={state.user.company.role === 'hr' ? '/payroll/employees' : HOME_PATH}
              replace
            />
          }
        />
      </Route>
    </Routes>
  );
}
