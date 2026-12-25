import styles from './LoginPage.module.css';

const SHEET_ROWS = [40, 82, 124, 166, 208, 250, 292, 334];
const SHEET_WIDTHS = [150, 110, 82, 140, 104, 126, 92, 118];
const KEY_ROWS = [0, 1, 2, 3];
const KEY_COLS = [0, 1, 2];

/**
 * Ilustraciones de las esquinas del acceso (D-251): un extracto con doble subrayado
 * arriba a la derecha, una calculadora abajo a la izquierda y un lápiz abajo a la
 * derecha. Cada una va anclada a su esquina y se recorta en el borde de la pantalla.
 */
export function LoginIllustration() {
  return (
    <>
      <svg
        className={`${styles.corner} ${styles.sheet}`}
        viewBox="0 0 400 380"
        aria-hidden="true"
        focusable="false"
      >
        <g transform="translate(95 -172) rotate(10.4)">
          <rect className={styles.shade} x="-14" y="16" width="420" height="470" rx="20" />
          <rect className={styles.paper} x="0" y="0" width="420" height="470" rx="20" />
          <g className={styles.line}>
            {SHEET_ROWS.map((y, index) => (
              <rect key={y} x="36" y={y} width={SHEET_WIDTHS[index] ?? 100} height="13" rx="6.5" />
            ))}
            {SHEET_ROWS.map((y) => (
              <rect key={`r${y}`} x="300" y={y + 8} width="62" height="13" rx="6.5" />
            ))}
          </g>
          <path className={styles.ruleLight} d="M24 382H396" />
          <rect className={styles.soft} x="34" y="400" width="84" height="18" rx="9" />
          <rect className={styles.soft} x="250" y="420" width="92" height="18" rx="9" />
          <path className={styles.rule} d="M238 450H334M238 459H334" />
        </g>
      </svg>
      <svg
        className={`${styles.corner} ${styles.calculator}`}
        viewBox="0 0 360 370"
        aria-hidden="true"
        focusable="false"
      >
        <g transform="translate(75 10) rotate(13.5)">
          <rect className={styles.shade} x="14" y="12" width="290" height="540" rx="36" />
          <rect className={styles.paper} x="0" y="0" width="290" height="540" rx="36" />
          <rect className={styles.soft} x="24" y="30" width="242" height="90" rx="14" />
          {KEY_ROWS.flatMap((row) =>
            KEY_COLS.map((col) =>
              row >= 2 && col === 2 ? null : (
                <rect
                  key={`${row}-${col}`}
                  className={styles.key}
                  x={22 + col * 86}
                  y={140 + row * 60}
                  width="72"
                  height="52"
                  rx="14"
                />
              ),
            ),
          )}
          <rect className={styles.accent} x="194" y="260" width="72" height="112" rx="14" />
        </g>
      </svg>
      <svg
        className={`${styles.corner} ${styles.pencil}`}
        viewBox="0 0 280 240"
        aria-hidden="true"
        focusable="false"
      >
        <g transform="translate(8 7) rotate(49)">
          <rect className={styles.shade} x="40" y="12" width="400" height="22" />
          <path className={styles.wood} d="M0 0L34 -12V12Z" />
          <path className={styles.lead} d="M0 0L11 -4V4Z" />
          <rect className={styles.accent} x="34" y="-12" width="400" height="24" />
          <rect className={styles.accentLight} x="34" y="-3" width="400" height="6" />
        </g>
      </svg>
    </>
  );
}
