/**
 * Lectura estricta de los campos comunes de las facturas de compra y de venta
 * (backend/apps/invoicing): identificadores, fechas, instantes, importes no negativos,
 * moneda y números con formato. Una forma inesperada es un `ContractError`.
 */
import { compareDecimals } from '../format/decimalMath';
import {
  ContractError,
  CURRENCY_CODE,
  optionalString,
  requireDate,
  requireDecimal,
  requireString,
} from './contract';

/** Importe de una factura: nunca negativo (el backend lo garantiza). */
export function nonNegativeDecimal(record: Record<string, unknown>, key: string): string {
  const value = requireDecimal(record, key);
  if (compareDecimals(value, '0') < 0) throw new ContractError(`Campo «${key}» es negativo`);
  return value;
}

export function positiveId(record: Record<string, unknown>, key: string): string {
  const value = record[key];
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 1) {
    throw new ContractError(`Campo «${key}» no es un identificador positivo`);
  }
  return String(value);
}

export function optionalPositiveId(record: Record<string, unknown>, key: string): string | null {
  return record[key] === null || record[key] === undefined ? null : positiveId(record, key);
}

export function optionalDate(record: Record<string, unknown>, key: string): string | null {
  return record[key] === null || record[key] === undefined ? null : requireDate(record, key);
}

export function instant(record: Record<string, unknown>, key: string): string {
  const value = requireString(record, key);
  if (Number.isNaN(new Date(value).getTime())) {
    throw new ContractError(`Campo «${key}» no es un instante`);
  }
  return value;
}

export function optionalInstant(record: Record<string, unknown>, key: string): string | null {
  return record[key] === null || record[key] === undefined ? null : instant(record, key);
}

/** Número de asiento: `{diario}-{año}-{6 cifras o más}`. */
export const ENTRY_NUMBER = /^[A-Z][A-Z0-9]{1,4}-\d{4}-\d{6,}$/;

/** Texto opcional que, si viene, cumple `pattern`. */
export function matching(
  record: Record<string, unknown>,
  key: string,
  pattern: RegExp,
  what: string,
): string | null {
  const value = optionalString(record, key);
  if (value !== null && !pattern.test(value)) throw new ContractError(`Campo «${key}» ${what}`);
  return value;
}

/** Moneda del documento (código ISO). */
export function currencyOf(record: Record<string, unknown>): string {
  const value = requireString(record, 'currency');
  if (!CURRENCY_CODE.test(value)) throw new ContractError('Moneda de la factura no válida');
  return value;
}
