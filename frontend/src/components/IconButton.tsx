import type { ButtonHTMLAttributes } from 'react';
import { Icon, type IconName } from './Icon';
import styles from './IconButton.module.css';

/** Acción secundaria con solo un icono. `label` la nombra (ratón y lector de pantalla). */
export function IconButton({
  label,
  icon,
  danger = false,
  className,
  ...props
}: Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'type' | 'title' | 'children'> & {
  label: string;
  icon: IconName;
  /** Retira o borra algo: se pone en rojo al señalarla. */
  danger?: boolean;
}) {
  return (
    <button
      type="button"
      className={[styles.button, danger && styles.danger, className].filter(Boolean).join(' ')}
      aria-label={label}
      title={label}
      {...props}
    >
      <Icon name={icon} size={18} />
    </button>
  );
}
