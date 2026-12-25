/**
 * Líneas del borrador de una factura (compra o venta), comunes a los dos formularios:
 * valores tal como se escriben, importe en vivo (exacto, con `decimalMath`, nunca
 * `number`) y validación de forma con las reglas que comparten los dos serializers del
 * backend (InvoiceLineInputSerializer y su gemelo de compras: cantidad y precio con 4
 * decimales, descuento con 2, de 0 a 100). El servidor decide al final.
 */
import { type AmountInput, readAmount } from '../format/amountInput';
import { compareDecimals, lineAmount, sumDecimals } from '../format/decimalMath';
import { charCount, hasControlChars, stripControlChars } from '../format/unicodeText';

/** Cantidad y precio con 4 decimales; descuento con 2. */
export const QUANTITY_DECIMALS = 4;
export const PRICE_DECIMALS = 4;
export const DISCOUNT_DECIMALS = 2;
/** QUANTITY_RE y PRICE_RE: cifras enteras máximas. */
const QUANTITY_MAX_INTEGER_DIGITS = 14;
const PRICE_MAX_INTEGER_DIGITS = 16;
/** accounting.services.MAX_AMOUNT: límite de NUMERIC(20, 2) (importe de línea y total). */
export const MAX_AMOUNT = '999999999999999999.99';

export interface InvoiceLineValues {
  key: string;
  /** '' = la cuenta por defecto de la configuración. */
  accountId: string;
  accountText: string;
  description: string;
  /** Guardados como en `AmountField`: canónico si se puede leer, si no lo escrito. */
  quantity: string;
  unitPrice: string;
  discountPercent: string;
}

export type InvoiceLineField =
  'description' | 'quantity' | 'unitPrice' | 'discountPercent' | 'account' | 'line';

let lineCounter = 0;

export function emptyInvoiceLine(prefix = 'line'): InvoiceLineValues {
  lineCounter += 1;
  return {
    key: `${prefix}-${String(lineCounter)}`,
    accountId: '',
    accountText: '',
    description: '',
    quantity: '1',
    unitPrice: '',
    discountPercent: '',
  };
}

export function accountText(account: { code: string; name: string }): string {
  return `${account.code} ${stripControlChars(account.name)}`;
}

interface LineNumbers {
  quantity: AmountInput;
  unitPrice: AmountInput;
  discountPercent: AmountInput;
}

function lineNumbers(line: InvoiceLineValues, locale: string): LineNumbers {
  return {
    quantity: readAmount(line.quantity, locale, QUANTITY_DECIMALS),
    unitPrice: readAmount(line.unitPrice, locale, PRICE_DECIMALS),
    discountPercent: readAmount(line.discountPercent, locale, DISCOUNT_DECIMALS),
  };
}

/** Importe de la línea en vivo, o null si falta algún dato o no es válido. */
export function liveLineAmount(
  line: InvoiceLineValues,
  locale: string,
  decimals: number,
): string | null {
  const { quantity, unitPrice, discountPercent } = lineNumbers(line, locale);
  if (quantity.kind !== 'ok' || unitPrice.kind !== 'ok') return null;
  if (discountPercent.kind !== 'ok' && discountPercent.kind !== 'empty') return null;
  const discount = discountPercent.kind === 'ok' ? discountPercent.value : '0';
  if (compareDecimals(discount, '100') > 0) return null;
  return lineAmount(quantity.value, unitPrice.value, discount, decimals);
}

/** Suma en vivo de las líneas que se pueden calcular y si se pueden calcular todas. */
export function liveLinesTotal(
  lines: readonly InvoiceLineValues[],
  locale: string,
  decimals: number,
): { total: string; complete: boolean } {
  const amounts = lines.map((line) => liveLineAmount(line, locale, decimals));
  const known = amounts.filter((amount): amount is string => amount !== null);
  return { total: sumDecimals(known), complete: known.length === amounts.length };
}

/** Mensajes de error de las líneas; cada formulario los toma de su parte de los textos. */
export type LineMessageKey =
  | 'ambiguous'
  | 'tooLarge'
  | 'number'
  | 'controlChars'
  | 'descriptionRequired'
  | 'quantityRequired'
  | 'quantityPositive'
  | 'priceRequired'
  | 'discountRange'
  | 'accountChoose'
  | 'accountRequired'
  | 'lineAmountTooLarge'
  | 'totalTooLarge';

export interface LineMessages {
  plain: (key: LineMessageKey) => string;
  tooLong: (max: number) => string;
  tooManyLines: (max: number) => string;
  decimals: (field: 'quantity' | 'unitPrice' | 'discountPercent', count: number) => string;
}

export interface LineValidationContext {
  locale: string;
  /** Decimales de la moneda base (XAF 0, EUR 2). */
  decimals: number;
  maxAmount?: string | undefined;
  /** Hay cuenta por defecto: una línea puede dejar la cuenta vacía. */
  hasDefaultAccount: boolean;
  maxLines: number;
  descriptionMaxLength: number;
}

function amountMessage(
  messages: LineMessages,
  amount: AmountInput,
  field: 'quantity' | 'unitPrice' | 'discountPercent',
  decimals: number,
): string | null {
  switch (amount.kind) {
    case 'ok':
    case 'empty':
      return null;
    case 'ambiguous':
      return messages.plain('ambiguous');
    case 'decimals':
      return messages.decimals(field, decimals);
    case 'tooLarge':
      return messages.plain('tooLarge');
    case 'format':
    case 'negative':
      return messages.plain('number');
  }
}

/** Caracteres de control o texto demasiado largo (null si vale). */
export function textProblem(
  messages: Pick<LineMessages, 'plain' | 'tooLong'>,
  value: string,
  max: number,
): string | null {
  if (hasControlChars(value)) return messages.plain('controlChars');
  if (charCount(value) > max) return messages.tooLong(max);
  return null;
}

function integerDigits(value: string): number {
  return (value.split('.')[0] ?? '').length;
}

/**
 * Validación de forma de las líneas: errores por línea (índice 0 = primera) y generales
 * (demasiadas líneas, total por encima del máximo), en este orden.
 */
export function validateInvoiceLines(
  lines: readonly InvoiceLineValues[],
  ctx: LineValidationContext,
  messages: LineMessages,
): {
  lines: Record<number, Partial<Record<InvoiceLineField, string>>>;
  general: string[];
} {
  const found: Record<number, Partial<Record<InvoiceLineField, string>>> = {};
  const general: string[] = [];
  if (lines.length > ctx.maxLines) general.push(messages.tooManyLines(ctx.maxLines));
  const max = ctx.maxAmount ?? MAX_AMOUNT;
  lines.forEach((line, index) => {
    const errors: Partial<Record<InvoiceLineField, string>> = {};
    const description = line.description.trim();
    if (description === '') errors.description = messages.plain('descriptionRequired');
    else {
      const problem = textProblem(messages, description, ctx.descriptionMaxLength);
      if (problem) errors.description = problem;
    }
    const numbers = lineNumbers(line, ctx.locale);
    if (numbers.quantity.kind === 'empty') {
      errors.quantity = messages.plain('quantityRequired');
    } else if (numbers.quantity.kind === 'ok') {
      if (compareDecimals(numbers.quantity.value, '0') <= 0) {
        errors.quantity = messages.plain('quantityPositive');
      } else if (integerDigits(numbers.quantity.value) > QUANTITY_MAX_INTEGER_DIGITS) {
        errors.quantity = messages.plain('tooLarge');
      }
    } else {
      const message = amountMessage(messages, numbers.quantity, 'quantity', QUANTITY_DECIMALS);
      if (message) errors.quantity = message;
    }
    if (numbers.unitPrice.kind === 'empty') {
      errors.unitPrice = messages.plain('priceRequired');
    } else if (numbers.unitPrice.kind === 'ok') {
      if (integerDigits(numbers.unitPrice.value) > PRICE_MAX_INTEGER_DIGITS) {
        errors.unitPrice = messages.plain('tooLarge');
      }
    } else {
      const message = amountMessage(messages, numbers.unitPrice, 'unitPrice', PRICE_DECIMALS);
      if (message) errors.unitPrice = message;
    }
    if (numbers.discountPercent.kind === 'ok') {
      if (compareDecimals(numbers.discountPercent.value, '100') > 0) {
        errors.discountPercent = messages.plain('discountRange');
      }
    } else if (numbers.discountPercent.kind !== 'empty') {
      const message = amountMessage(
        messages,
        numbers.discountPercent,
        'discountPercent',
        DISCOUNT_DECIMALS,
      );
      if (message) errors.discountPercent = message;
    }
    if (line.accountId === '') {
      if (line.accountText.trim() !== '') errors.account = messages.plain('accountChoose');
      else if (!ctx.hasDefaultAccount) errors.account = messages.plain('accountRequired');
    }
    if (Object.keys(errors).length === 0) {
      const amount = liveLineAmount(line, ctx.locale, ctx.decimals);
      if (amount !== null && compareDecimals(amount, max) > 0) {
        errors.line = messages.plain('lineAmountTooLarge');
      }
    }
    if (Object.keys(errors).length > 0) found[index] = errors;
  });
  const { total } = liveLinesTotal(lines, ctx.locale, ctx.decimals);
  if (compareDecimals(total, max) > 0) general.push(messages.plain('totalTooLarge'));
  return { lines: found, general };
}

/** Lo que se envía de una línea (llamar solo con el formulario ya validado). */
export function lineInputValues(line: InvoiceLineValues, locale: string) {
  const value = (stored: string, max: number) => {
    const read = readAmount(stored, locale, max);
    return read.kind === 'ok' ? read.value : '';
  };
  return {
    description: line.description.trim(),
    quantity: value(line.quantity, QUANTITY_DECIMALS),
    unitPrice: value(line.unitPrice, PRICE_DECIMALS),
    discountPercent: value(line.discountPercent, DISCOUNT_DECIMALS),
    accountId: line.accountId === '' ? null : line.accountId,
  };
}

/** Une los errores del navegador y los del servidor (los del servidor mandan). */
export function mergeDocumentErrors<
  T extends {
    header: Partial<Record<string, string>>;
    lines: Record<number, Partial<Record<string, string>>>;
    general: string[];
  },
>(a: T, b: T): T {
  const lines: T['lines'] = { ...a.lines };
  for (const [index, line] of Object.entries(b.lines)) {
    lines[Number(index)] = { ...lines[Number(index)], ...line };
  }
  return {
    header: { ...a.header, ...b.header },
    lines,
    general: [...a.general, ...b.general],
  } as T;
}

export function countDocumentErrors(errors: {
  header: Partial<Record<string, string>>;
  lines: Record<number, Partial<Record<string, string>>>;
  general: string[];
}): number {
  return (
    Object.keys(errors.header).length +
    Object.values(errors.lines).reduce((sum, line) => sum + Object.keys(line).length, 0) +
    errors.general.length
  );
}
