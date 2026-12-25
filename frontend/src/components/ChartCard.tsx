import { type ReactNode, useId } from 'react';
import styles from './ChartCard.module.css';

export interface ChartLegendItem {
  label: string;
  /** Variable CSS del color de la serie (`var(--color-chart-revenue)`). */
  color: string;
}

export interface ChartCardProps {
  title: string;
  /** Nota bajo el título («Cifras del ejercicio en XAF»). */
  note?: string | undefined;
  /** Leyenda en HTML (texto, no solo color). */
  legend?: readonly ChartLegendItem[] | undefined;
  /** Texto del estado vacío; si llega, sustituye al gráfico y a la tabla. */
  empty?: string | null | undefined;
  /**
   * Tabla equivalente al gráfico para los lectores de pantalla (oculta a la vista): las
   * mismas cifras, con el texto del servidor.
   */
  table: ReactNode;
  /** El gráfico (decorativo para los lectores de pantalla: las cifras van en la tabla). */
  children: ReactNode;
}

/**
 * Contenedor de gráfico (docs/diseno.md, «Gráficos»): tarjeta con título, nota, leyenda,
 * estado vacío y la versión en tabla accesible. Los estados de carga y error los da la
 * pantalla (QueryBoundary), que conoce la consulta.
 */
export function ChartCard({ title, note, legend, empty, table, children }: ChartCardProps) {
  const titleId = useId();
  return (
    <section className={styles.card} aria-labelledby={titleId}>
      <header className={styles.header}>
        <h2 id={titleId} className={styles.title}>
          {title}
        </h2>
        {note && <p className={styles.note}>{note}</p>}
      </header>
      {empty ? (
        <p className={styles.empty}>{empty}</p>
      ) : (
        <>
          {legend && legend.length > 0 && (
            <ul role="list" className={styles.legend}>
              {legend.map((item) => (
                <li key={item.label}>
                  <span
                    aria-hidden="true"
                    className={styles.swatch}
                    style={{ background: item.color }}
                  />
                  {item.label}
                </li>
              ))}
            </ul>
          )}
          <div className={styles.chart}>{children}</div>
          <div className="visually-hidden">{table}</div>
        </>
      )}
    </section>
  );
}
