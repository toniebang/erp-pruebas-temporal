import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { ADMIN_MODULES, MODULES } from '../app/modules';
import { useCurrentUser } from '../auth/authContext';
import { Button } from '../components/Button';
import { can, canManagePayroll } from '../company/permissions';
import { HOME_PAGE_PATH } from '../pages/homePath';
import styles from './SearchDialog.module.css';

export interface SearchDialogProps {
  open: boolean;
  onClose: () => void;
}

/** Texto comparable: sin mayúsculas ni acentos («Período» encuentra «periodo»). */
function comparable(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().trim();
}

/**
 * Buscador universal (Ctrl K). De momento solo busca pantallas (las del menú lateral, con
 * las de administración solo para quien tiene el permiso); cuentas, terceros y documentos
 * llegarán más adelante. Diálogo modal nativo: atrapa el foco, Esc lo cierra y al
 * cerrarse el foco vuelve al elemento que lo abrió.
 */
export function SearchDialog({ open, onClose }: SearchDialogProps) {
  const { t } = useTranslation();
  const user = useCurrentUser();
  const role = user.company.role;
  const dialogRef = useRef<HTMLDialogElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState('');
  const titleId = useId();
  const inputId = useId();
  const helpId = useId();
  const resultsId = useId();

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      dialog.showModal();
      inputRef.current?.focus();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  const close = () => {
    setQuery('');
    onClose();
  };

  const screens = [
    ...(role === 'hr'
      ? []
      : [
          { path: HOME_PAGE_PATH, label: t('nav.home') },
          ...MODULES.map((module) => ({ path: module.path, label: t(module.labelKey) })),
        ]),
    ...ADMIN_MODULES.filter((module) =>
      module.permission === 'managePayroll' ? canManagePayroll(user) : can(role, module.permission),
    ).map((module) => ({
      path: module.path,
      label: t(module.labelKey),
    })),
  ];
  const term = comparable(query);
  const found = screens.filter((screen) => comparable(screen.label).includes(term));

  return (
    <dialog
      ref={dialogRef}
      className={styles.dialog}
      aria-labelledby={titleId}
      onClose={close}
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
    >
      <h2 id={titleId}>{t('search.title')}</h2>
      <label htmlFor={inputId} className={styles.label}>
        {t('search.inputLabel')}
      </label>
      <input
        ref={inputRef}
        id={inputId}
        type="search"
        className={styles.input}
        autoComplete="off"
        aria-describedby={helpId}
        aria-controls={resultsId}
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        onKeyDown={(event) => {
          // Con texto, Chromium usa Esc para vaciar el campo de búsqueda y no cierra el
          // diálogo; aquí Esc siempre cierra, como en el resto de diálogos.
          if (event.key === 'Escape') {
            event.preventDefault();
            close();
          }
        }}
      />
      <p id={helpId} className={styles.help}>
        {t('search.comingSoon')}
      </p>
      {/* Solo con el diálogo abierto: cerrado, sus enlaces no deben contar como del menú. */}
      {open && (
        <>
          <h3 className={styles.label}>{t('search.screens')}</h3>
          {found.length === 0 ? (
            <p id={resultsId} role="status" className={styles.help}>
              {t('search.noScreens')}
            </p>
          ) : (
            <ul id={resultsId} className={styles.results} aria-label={t('search.screens')}>
              {found.map((screen) => (
                <li key={screen.path}>
                  <Link to={screen.path} className={styles.result} onClick={close}>
                    {screen.label}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      <div className={styles.actions}>
        <span className={styles.hint}>{t('search.closeHint')}</span>
        <Button onClick={close}>{t('search.close')}</Button>
      </div>
    </dialog>
  );
}
