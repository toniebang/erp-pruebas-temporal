import { LogoutDialog } from '../layout/LogoutDialog';
import { useCallback, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, NavLink, Outlet } from 'react-router';
import {
  ACCOUNTING_MODULES,
  ADMIN_MODULES,
  CLOSING_MODULES,
  INVOICE_MODULES,
  type ModuleDefinition,
  type AdminModuleDefinition,
} from '../app/modules';
import { useAuth, useCurrentUser } from '../auth/authContext';
import { CompanyHeader } from '../company/CompanyHeader';
import { can, canManagePayroll } from '../company/permissions';
import { Icon, type IconName } from '../components/Icon';
import { HOME_PAGE_PATH } from '../pages/homePath';
import { ChangePasswordDialog } from '../password/ChangePasswordDialog';
import { TwoFactorDialog } from '../twoFactor/TwoFactorDialog';
import { TwoFactorReminder } from '../twoFactor/TwoFactorReminder';
import styles from './AppLayout.module.css';
import { LanguageTransitionOverlay } from './LanguageTransitionOverlay';
import { ProfileDialog } from './ProfileDialog';
import { SearchDialog } from './SearchDialog';
import { SettingsMenu } from './SettingsMenu';
import { TitleSlotContext } from './titleSlot';
import { TopBar } from './TopBar';
import { useNavCollapsed } from './useNavCollapsed';
import { useShortcut } from './useShortcut';

/**
 * Estructura principal (docs/diseno.md): menú lateral oscuro con la empresa, los módulos
 * y, al pie, Ajustes y Cerrar sesión; a la derecha, barra superior
 * (buscador y perfil) y el contenido. El idioma se cambia en Ajustes, con un velo de
 * carga de unos 3 segundos (``LanguageTransitionOverlay``).
 *
 * El menú se pliega (D-192) a una columna de iconos: cada entrada conserva su nombre como
 * texto oculto (nombre accesible) y como `title` (tooltip); los títulos de sección y el
 * texto del pie quedan solo para los lectores de pantalla. La preferencia se recuerda en
 * este navegador. En móvil se abre bajo la marca sin cambiar la preferencia de escritorio.
 */
export function AppLayout() {
  const { t } = useTranslation();
  const { logout } = useAuth();
  const user = useCurrentUser();
  const [searchOpen, setSearchOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const [twoFactorOpen, setTwoFactorOpen] = useState(false);
  const [passwordOpen, setPasswordOpen] = useState(false);
  /** Al cerrar la contraseña o la 2FA se vuelve al perfil, si se abrieron desde él. */
  const [backToProfile, setBackToProfile] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [collapsed, toggleCollapsed] = useNavCollapsed();
  const toggleLabel = collapsed ? t('nav.expand') : t('nav.collapse');

  const openSearch = useCallback(() => setSearchOpen(true), []);
  const openProfile = useCallback(() => setProfileOpen(true), []);
  const openTwoFactor = useCallback(() => setTwoFactorOpen(true), []);
  const fromProfile = (open: (value: boolean) => void) => () => {
    setProfileOpen(false);
    setBackToProfile(true);
    open(true);
  };
  const closeSecurity = () => {
    setPasswordOpen(false);
    setTwoFactorOpen(false);
    setProfileOpen(backToProfile);
    setBackToProfile(false);
  };
  useShortcut({ key: 'k', ctrl: true }, openSearch);

  const [titleSlot, setTitleSlot] = useState<HTMLElement | null>(null);

  const navLink = (path: string, icon: IconName, label: string, end = false) => (
    <NavLink
      to={path}
      end={end}
      onClick={() => setMobileOpen(false)}
      className={styles.navLink ?? ''}
      title={collapsed ? label : undefined}
    >
      <Icon name={icon} size={16} />
      <span className={styles.label}>{label}</span>
    </NavLink>
  );

  const moduleLink = (module: ModuleDefinition | AdminModuleDefinition) => (
    <li key={module.path}>{navLink(module.path, module.icon, t(module.labelKey))}</li>
  );

  const onLogout = () => {
    setConfirming(false);
    setLoggingOut(true);
    setProfileOpen(false);
    setTwoFactorOpen(false);
    setPasswordOpen(false);
    void logout();
  };

  return (
    <div className={styles.shell} data-nav={collapsed ? 'collapsed' : 'expanded'}>
      <LanguageTransitionOverlay />
      <a href="#main" className={styles.skipLink}>
        {t('app.skipToContent')}
      </a>
      <aside id="app-sidebar" data-open={mobileOpen} className={styles.sidebar}>
        <div className={styles.brandRow}>
          <Link to={HOME_PAGE_PATH} className={styles.brand} onClick={() => setMobileOpen(false)}>
            {t('app.name')}
          </Link>
          <button
            type="button"
            className={styles.navToggle}
            aria-expanded={!collapsed}
            aria-controls="app-sidebar"
            aria-label={toggleLabel}
            title={toggleLabel}
            onClick={toggleCollapsed}
          >
            <Icon name={collapsed ? 'navExpand' : 'navCollapse'} />
          </button>
          <button
            type="button"
            className={`${styles.navToggle} ${styles.mobileToggle}`}
            aria-expanded={mobileOpen}
            aria-label={t('nav.label')}
            aria-controls="app-sidebar"
            onClick={() => setMobileOpen(!mobileOpen)}
          >
            <Icon name={mobileOpen ? 'close' : 'menu'} />
          </button>
        </div>
        <div className={styles.company}>
          <CompanyHeader />
        </div>
        <nav aria-label={t('nav.label')} className={styles.nav}>
          <ul className={styles.navList}>
            {user.company.role !== 'hr' && (
              <>
                <li>{navLink(HOME_PAGE_PATH, 'home', t('nav.home'), true)}</li>
                {ACCOUNTING_MODULES.map(moduleLink)}
                <li className={styles.invoiceGroup}>
                  <h2 id="nav-invoices" className={styles.groupTitle}>
                    {t('nav.invoices')}
                  </h2>
                  <ul className={styles.navList} aria-labelledby="nav-invoices">
                    {INVOICE_MODULES.map(moduleLink)}
                  </ul>
                </li>
                {CLOSING_MODULES.map(moduleLink)}
              </>
            )}
            {canManagePayroll(user) && (
              <li className={styles.invoiceGroup}>
                <h2 id="nav-payroll" className={styles.groupTitle}>
                  {t('nav.payroll')}
                </h2>
                <ul className={styles.navList} aria-labelledby="nav-payroll">
                  {ADMIN_MODULES.filter((module) => module.permission === 'managePayroll').map(
                    moduleLink,
                  )}
                </ul>
              </li>
            )}
            {ADMIN_MODULES.filter(
              (module) =>
                module.permission !== 'managePayroll' && can(user.company.role, module.permission),
            ).map(moduleLink)}
          </ul>
        </nav>
        <div className={styles.accountActions}>
          <SettingsMenu onOpenProfile={openProfile} />
          <button
            type="button"
            className={styles.logout}
            onClick={() => setConfirming(true)}
            disabled={loggingOut}
            title={collapsed ? t('nav.logout') : undefined}
          >
            <Icon name="logout" />
            <span className={styles.label}>
              {loggingOut ? t('nav.loggingOut') : t('nav.logout')}
            </span>
          </button>
        </div>
      </aside>
      <div className={styles.workspace}>
        <TopBar onOpenSearch={openSearch} onOpenProfile={openProfile} titleRef={setTitleSlot} />
        <main id="main" tabIndex={-1} className={styles.main}>
          {/* Al cerrar sesión, ningún dato queda a la vista mientras responde el servidor. */}
          {loggingOut ? null : (
            <>
              <TwoFactorReminder onOpen={openTwoFactor} />
              <TitleSlotContext value={titleSlot}>
                <Outlet />
              </TitleSlotContext>
            </>
          )}
        </main>
      </div>
      {confirming && <LogoutDialog cancel={() => setConfirming(false)} confirm={onLogout} />}
      <SearchDialog open={searchOpen} onClose={() => setSearchOpen(false)} />
      {profileOpen && !loggingOut && (
        <ProfileDialog
          onClose={() => setProfileOpen(false)}
          onOpenPassword={fromProfile(setPasswordOpen)}
          onOpenTwoFactor={fromProfile(setTwoFactorOpen)}
        />
      )}
      {passwordOpen && !loggingOut && <ChangePasswordDialog onClose={closeSecurity} />}
      {twoFactorOpen && !loggingOut && <TwoFactorDialog onClose={closeSecurity} />}
    </div>
  );
}
