import { type ReactNode, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Icon } from './Icon';
import { ListBarContext } from './listBarContext';
import styles from './ListBar.module.css';

export interface ListBarProps {
  /** Buscador de la lista (`ListSearch`), a la izquierda. */
  search?: ReactNode;
  /** Filtros de la lista. Dentro de la barra, los campos toman el aspecto discreto. */
  children?: ReactNode;
  /** Cuántos registros hay (u otro resumen corto). */
  status?: ReactNode;
  actions?: ReactNode;
  /** En el móvil, los filtros se pliegan tras un botón. */
  collapsible?: boolean;
}

/**
 * Única línea entre la barra superior y la tabla (D-271): buscador y recuento a la
 * izquierda; filtros discretos y acción principal a la derecha.
 */
export function ListBar({ search, children, status, actions, collapsible = true }: ListBarProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const id = useId();
  const collapsed = (collapsible && !open) || undefined;
  return (
    <ListBarContext value={true}>
      <div className={styles.bar} data-list-bar="" data-wide-page="">
        {search}
        {status !== undefined && (
          <div role="status" className={styles.status}>
            {status}
          </div>
        )}
        {children && collapsible && (
          <button
            type="button"
            className={styles.toggle}
            aria-expanded={open}
            aria-controls={id}
            onClick={() => setOpen(!open)}
          >
            <Icon name="filters" size={16} />
            {t('list.filters')}
          </button>
        )}
        {children && (
          <div
            id={id}
            className={styles.filters}
            data-collapsible={collapsible || undefined}
            data-collapsed={collapsed}
          >
            {children}
          </div>
        )}
        {actions && <div className={styles.actions}>{actions}</div>}
      </div>
    </ListBarContext>
  );
}
