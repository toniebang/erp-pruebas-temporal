/**
 * Comprobaciones sobre importes en texto decimal del servidor, sin pasar por `number`
 * ni hacer aritmética.
 */
const ZERO = /^[+-]?0*(\.0*)?$/;

/** true si el importe es cero («0», «0.00», «-0»). */
export function isZeroAmount(value: string): boolean {
  return ZERO.test(value.trim());
}
