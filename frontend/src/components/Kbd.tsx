import styles from './Kbd.module.css';

export interface KbdProps {
  /** Teclas del atajo, ya traducidas (p. ej. ["Ctrl", "K"]). */
  keys: readonly string[];
  /** Variante para el menú oscuro. */
  tone?: 'light' | 'dark';
}

/** Atajo de teclado visible, en 12 px. */
export function Kbd({ keys, tone = 'light' }: KbdProps) {
  return (
    <kbd className={`${styles.shortcut} ${styles[tone]}`}>
      {keys.map((key, index) => (
        <kbd key={`${key}-${String(index)}`} className={styles.key}>
          {key}
        </kbd>
      ))}
    </kbd>
  );
}
