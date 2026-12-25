import { amountKeys, type SettingKey } from '../api/payrollSettings';
import { compareDecimals, sumDecimals } from '../format/decimalMath';

/** Tope conjunto de las retenciones del trabajador (art. 89.3 documentado, POR VERIFICAR). */
export const WORKER_CAP = '5';

/** Seguridad social más fondo por encima del tope: solo se avisa (decisión del usuario). */
export function overWorkerCap(social: string | null, fund: string | null): boolean {
  return compareDecimals(sumDecimals([social ?? '0', fund ?? '0']), WORKER_CAP) > 0;
}

/** Mes siguiente o anterior (primer día) en formato AAAA-MM-01. */
export function shiftMonth(month: string, step: number): string {
  const d = new Date(month + 'T00:00:00Z');
  d.setUTCMonth(d.getUTCMonth() + step);
  return d.toISOString().slice(0, 10);
}

export type ParsedSetting = { ok: true; value: string | null } | { ok: false };

/**
 * Texto del usuario → decimal con punto, o null si está vacío. Los importes son enteros
 * en XAF; los porcentajes admiten hasta tres decimales con coma o punto, entre 0 y 100.
 */
export function parseSetting(key: SettingKey, text: string): ParsedSetting {
  const value = text.trim().replace(/\s/g, '');
  if (value === '') return { ok: true, value: null };
  if (amountKeys.includes(key))
    return /^\d{1,14}$/.test(value) ? { ok: true, value } : { ok: false };
  const normal = value.replace(',', '.');
  if (!/^\d{1,3}(\.\d{1,3})?$/.test(normal) || Number(normal) > 100) return { ok: false };
  return { ok: true, value: normal };
}

/** Valor guardado para editarlo: el importe tal cual y el porcentaje sin ceros finales. */
export function display(key: SettingKey, value: string, locale: string): string {
  if (amountKeys.includes(key)) return value;
  const trimmed = value.includes('.') ? value.replace(/\.?0+$/, '') : value;
  const comma = new Intl.NumberFormat(locale).format(1.5).includes(',');
  return comma ? trimmed.replace('.', ',') : trimmed;
}
