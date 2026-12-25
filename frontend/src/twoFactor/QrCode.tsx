import styles from './TwoFactor.module.css';

/** Margen claro que exige la norma del QR, en módulos. */
const QUIET_ZONE = 4;

/**
 * Código QR dibujado aquí a partir de la matriz del servidor: el secreto no sale a
 * ningún servicio externo y no hace falta una imagen `data:` (la CSP no las permite).
 * Siempre oscuro sobre blanco, también en el tema oscuro: si no, muchas cámaras no lo leen.
 */
export function QrCode({ rows, label }: { rows: readonly string[]; label: string }) {
  const size = rows.length + QUIET_ZONE * 2;
  const path = rows
    .flatMap((row, y) =>
      Array.from(row, (cell, x) =>
        cell === '1' ? `M${String(x + QUIET_ZONE)} ${String(y + QUIET_ZONE)}h1v1h-1z` : '',
      ),
    )
    .join('');
  return (
    <svg
      role="img"
      aria-label={label}
      className={styles.qr}
      viewBox={`0 0 ${String(size)} ${String(size)}`}
      shapeRendering="crispEdges"
    >
      <rect width={size} height={size} fill="#fff" />
      <path d={path} fill="#000" />
    </svg>
  );
}
