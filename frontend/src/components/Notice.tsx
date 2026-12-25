import type { ReactNode } from 'react';
import { Icon } from './Icon';
import styles from './Notice.module.css';

export interface NoticeProps {
  /** Usar success solo para acciones completadas y confirmadas. */
  variant?: 'info' | 'success' | 'warning' | 'error';
  children: ReactNode;
}

const ROLES = { info: 'status', success: 'status', warning: 'note', error: 'alert' } as const;

/** Bloque de aviso. El significado va escrito, nunca solo en el color. */
export function Notice({ variant = 'info', children }: NoticeProps) {
  return (
    <div role={ROLES[variant]} className={`${styles.notice} ${styles[variant]}`}>
      {variant === 'success' && <Icon name="confirmed" size={18} className={styles.check} />}
      {children}
    </div>
  );
}
