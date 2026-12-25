import type { ReactNode } from 'react';
import styles from './DateField.module.css';

/** «Desde» y «Hasta» juntos: en la barra de una lista no se separan al saltar de línea. */
export function DatePair({ children }: { children: ReactNode }) {
  return <div className={styles.pair}>{children}</div>;
}
