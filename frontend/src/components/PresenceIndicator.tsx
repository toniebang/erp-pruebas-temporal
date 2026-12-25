import styles from './PresenceIndicator.module.css';

export interface PresenceIndicatorProps {
  /** Texto del estado: siempre visible, el punto nunca va solo. */
  label: string;
  /** Punto delante del texto: `online` verde (--color-ok), `idle` gris; sin él, solo texto. */
  dot?: 'online' | 'idle' | undefined;
  /** Precisión (p. ej. la fecha exacta): `title` y texto para lectores de pantalla. */
  detail?: string | undefined;
}

/** Estado de conexión de una persona (docs/diseno.md, «Indicador de conexión»). */
export function PresenceIndicator({ label, dot, detail }: PresenceIndicatorProps) {
  return (
    <span className={styles.presence} data-dot={dot ?? 'none'} title={detail}>
      {dot && <span className={styles.dot} aria-hidden="true" />}
      <span>{label}</span>
      {detail && <span className="visually-hidden">{` (${detail})`}</span>}
    </span>
  );
}
