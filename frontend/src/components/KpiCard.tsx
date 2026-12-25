import type { ReactNode } from 'react';
import styles from './KpiCard.module.css';

/**
 * Fila de cifras clave encima de un informe (docs/diseno.md, «Tarjetas de cifras»).
 * Es una lista con nombre: el lector de pantalla anuncia «Resumen…, lista, 4 elementos».
 * Con `busy` (cargando) las tarjetas muestran un guion en lugar de la cifra.
 */
export function KpiGroup({
  label,
  busy = false,
  columns = 4,
  children,
}: {
  label: string;
  busy?: boolean;
  /** Tarjetas por fila en escritorio: 4 (informes) o 3 (dashboard, dos filas de 3). */
  columns?: 3 | 4;
  children: ReactNode;
}) {
  return (
    // role="list" explícito: Safari quita el rol de lista con list-style: none.
    <ul
      role="list"
      className={styles.group}
      data-columns={columns}
      aria-label={label}
      aria-busy={busy || undefined}
    >
      {children}
    </ul>
  );
}

/** `pending`: dato por confirmar; el tema puede resaltarlo. */
export interface KpiMark {
  text: string;
  tone?: 'pending';
}

/**
 * Una cifra: etiqueta pequeña y valor grande con cifras tabulares. El valor llega ya
 * formateado (importes con `useFormat().amount`); `null` mientras carga.
 */
export function KpiCard({
  label,
  value,
  unit,
  accent = false,
  marks,
  children,
}: {
  label: ReactNode;
  value: string | null;
  /** Moneda u otra unidad, más pequeña tras la cifra («XAF»). */
  unit?: string | undefined;
  /** Cifra principal del grupo (saldo final): raya superior del color principal. */
  accent?: boolean;
  /** Etiquetas junto al nombre («Provisional», «POR VERIFICAR»): texto, nunca solo color. */
  marks?: readonly KpiMark[] | undefined;
  /** Debajo de la cifra: líneas aparte y texto de apoyo (`KpiDetail`, `KpiNote`). */
  children?: ReactNode;
}) {
  return (
    <li className={styles.card} data-accent={accent || undefined}>
      <span className={styles.labelRow}>
        <span className={styles.label}>{label}</span>
        {marks?.map((mark) => (
          <span key={mark.text} className={styles.mark} data-tone={mark.tone}>
            {mark.text}
          </span>
        ))}
      </span>
      {value === null ? (
        <span className={styles.value} aria-hidden="true">
          —
        </span>
      ) : (
        <span className={styles.value}>
          {value}
          {unit && <span className={styles.unit}> {unit}</span>}
        </span>
      )}
      {children}
    </li>
  );
}

/** Línea aparte bajo la cifra de una tarjeta («Anticipos de clientes (419): 0 XAF»). */
export function KpiDetail({ label, value }: { label: string; value: string }) {
  return (
    <span className={styles.detail}>
      <span>{label}</span>
      <span className={styles.detailValue}>{value}</span>
    </span>
  );
}

/** Texto de apoyo de una tarjeta (qué incluye la cifra), en 12 px. */
export function KpiNote({ children }: { children: ReactNode }) {
  return <span className={styles.note}>{children}</span>;
}

/**
 * Sello de estado en el lugar de una tarjeta («Cuadrado», «Descuadre: 5.000 XAF»). El
 * texto dice el estado; el color solo lo acompaña. `label` es el nombre de la tarjeta
 * para el lector de pantalla (no se ve).
 */
export function KpiSeal({
  label,
  text,
  tone,
}: {
  label: string;
  text: string | null;
  tone: 'ok' | 'error';
}) {
  return (
    <li className={styles.card} data-seal="">
      <span className="visually-hidden">{label}: </span>
      {text === null ? (
        <span className={styles.value} aria-hidden="true">
          —
        </span>
      ) : (
        <span className={styles.seal} data-tone={tone}>
          {text}
        </span>
      )}
    </li>
  );
}
