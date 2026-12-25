import type { ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useTitleSlot } from '../layout/titleSlot';
import { InfoTip } from './InfoTip';
import styles from './PageHeader.module.css';

export interface PageHeaderProps {
  title: string;
  eyebrow?: string;
  intro?: string;
  /** Acciones de cabecera (botones de 44 px). */
  actions?: ReactNode;
}

/** Título de pantalla con su explicación y las acciones a la derecha. */
export function PageHeader({ title, intro, actions, eyebrow }: PageHeaderProps) {
  return (
    <header className={styles.header}>
      <div className={styles.text}>
        {eyebrow && <span className={styles.eyebrow}>{eyebrow}</span>}
        <h1>{title}</h1>
        {intro && <p className={styles.intro}>{intro}</p>}
      </div>
      {actions && <div className={styles.actions}>{actions}</div>}
    </header>
  );
}

/**
 * Título de una lista o un informe, en la barra superior (D-271): la tabla empieza arriba.
 * La explicación se abre con el icono de al lado.
 */
export function ListHeader({ title, intro }: Pick<PageHeaderProps, 'title' | 'intro'>) {
  const slot = useTitleSlot();
  const heading = (
    <div className={styles.listHeading}>
      <h1 className={styles.listTitle} title={title}>
        {title}
      </h1>
      {intro && <InfoTip text={intro} />}
    </div>
  );
  // data-list-page: AppLayout.module.css sube la tabla. Fuera de la barra (sin AppLayout), el
  // título queda en su sitio.
  return (
    <>
      {slot ? createPortal(heading, slot) : heading}
      <span hidden data-list-page="" />
    </>
  );
}
