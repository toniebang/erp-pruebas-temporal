import type { ReactNode } from 'react';
import styles from './BalanceLoader.module.css';

/**
 * Carga: dos arcos, el Debe y el Haber, giran despacio y crecen hasta cerrar el círculo.
 * El texto dice qué se espera; el dibujo es decorativo. Tarda un instante en aparecer para
 * que una carga rápida no parpadee.
 */
export function BalanceLoader({ children, large }: { children: ReactNode; large?: boolean }) {
  return (
    <div role="status" className={large ? `${styles.loader} ${styles.large}` : styles.loader}>
      <svg viewBox="0 0 64 64" aria-hidden="true" focusable="false">
        <circle className={styles.track} cx={32} cy={32} r={28} />
        <g className={styles.ring}>
          <circle className={styles.debit} cx={32} cy={32} r={28} pathLength={100} />
          <circle className={styles.credit} cx={32} cy={32} r={28} pathLength={100} />
        </g>
        <path className={styles.equals} d="M25 28.5 H39 M25 35.5 H39" />
      </svg>
      <p>{children}</p>
    </div>
  );
}
