/**
 * Formulario del borrador de factura de compra: valores tal como se escriben, validación
 * en el navegador con las reglas de forma del backend (purchase_serializers.py y
 * purchase_services.py; el servidor decide al final), suma en vivo de las líneas (exacta,
 * con `decimalMath`) y paso a los datos que se envían.
 */
import type { TFunction } from 'i18next';
import type { Account } from '../api/contract';
import {
  canonicalDecimal,
  expenseAccountAllowed,
  type ExpenseRule,
  MAX_PURCHASE_INVOICE_LINES,
  PURCHASE_LINE_DESCRIPTION_MAX_LENGTH,
  PURCHASE_NOTES_MAX_LENGTH,
  type PurchaseErrors,
  type PurchaseHeaderField,
  type PurchaseInvoiceDetail,
  type PurchaseInvoiceInput,
  SUPPLIER_NUMBER_MAX_LENGTH,
} from '../api/purchaseInvoiceContract';
import { readAmount } from '../format/amountInput';
import { compareDecimals } from '../format/decimalMath';
import { isValidIsoDate } from '../format/today';
import { stripControlChars } from '../format/unicodeText';
import {
  accountText,
  countDocumentErrors,
  emptyInvoiceLine,
  type InvoiceLineValues,
  lineInputValues,
  type LineMessages,
  liveLinesTotal,
  mergeDocumentErrors,
  textProblem,
  validateInvoiceLines,
} from '../invoicing/invoiceLineForm';

// Las líneas son comunes con las facturas de venta (`invoicing/invoiceLineForm.ts`).
export {
  accountText,
  DISCOUNT_DECIMALS,
  liveLineAmount,
  MAX_AMOUNT,
  PRICE_DECIMALS,
  QUANTITY_DECIMALS,
} from '../invoicing/invoiceLineForm';

export type PurchaseLineValues = InvoiceLineValues;

export interface PurchaseFormValues {
  supplierId: string;
  supplierText: string;
  supplierInvoiceNumber: string;
  supplierInvoiceDate: string;
  registrationDate: string;
  dueDate: string;
  supplierTotal: string;
  notes: string;
  lines: PurchaseLineValues[];
}

export function emptyPurchaseLine(): PurchaseLineValues {
  return emptyInvoiceLine('pline');
}

export function emptyPurchaseForm(): PurchaseFormValues {
  return {
    supplierId: '',
    supplierText: '',
    supplierInvoiceNumber: '',
    supplierInvoiceDate: '',
    registrationDate: '',
    dueDate: '',
    supplierTotal: '',
    notes: '',
    lines: [emptyPurchaseLine()],
  };
}

/** Formulario con los datos de un borrador guardado. */
export function detailToForm(invoice: PurchaseInvoiceDetail): PurchaseFormValues {
  return {
    supplierId: invoice.supplierId,
    supplierText: stripControlChars(invoice.supplierName),
    supplierInvoiceNumber: invoice.supplierInvoiceNumber,
    supplierInvoiceDate: invoice.supplierInvoiceDate,
    registrationDate: invoice.registrationDate ?? '',
    dueDate: invoice.dueDate ?? '',
    supplierTotal: canonicalDecimal(invoice.supplierTotal),
    notes: invoice.notes ?? '',
    lines: invoice.lines.map((line) => ({
      ...emptyPurchaseLine(),
      accountId: line.accountId,
      accountText: accountText({ code: line.accountCode, name: line.accountName }),
      description: line.description,
      quantity: canonicalDecimal(line.quantity),
      unitPrice: canonicalDecimal(line.unitPrice),
      discountPercent: /^0+(\.0+)?$/.test(line.discountPercent)
        ? ''
        : canonicalDecimal(line.discountPercent),
    })),
  };
}

/** Cuentas que admite una línea de compra: que admiten movimientos, sin tercero y de gasto. */
export function expenseAccounts(
  accounts: readonly Account[],
  extraPrefixes: readonly string[],
  rule?: ExpenseRule,
): Account[] {
  return accounts.filter(
    (account) =>
      account.acceptsEntries &&
      !account.requiresParty &&
      expenseAccountAllowed(account.code, extraPrefixes, rule),
  );
}

export interface PurchaseFormContext {
  maxAmount?: string | undefined;
  t: TFunction;
  locale: string;
  /** Decimales de la moneda base (XAF 0, EUR 2). */
  decimals: number;
  today: string;
  /** Hay cuenta de gasto por defecto: una línea puede dejar la cuenta vacía. */
  hasDefaultAccount: boolean;
}

export interface LiveTotals {
  /** Suma de las líneas que se pueden calcular. */
  linesTotal: string;
  /** Todas las líneas se pueden calcular. */
  complete: boolean;
  /** Base del proveedor leída, o null. */
  supplierTotal: string | null;
  /** La suma de las líneas no coincide con la base del proveedor (todo leído). */
  mismatch: boolean;
}

export function liveTotals(
  values: PurchaseFormValues,
  locale: string,
  decimals: number,
): LiveTotals {
  const { total: linesTotal, complete } = liveLinesTotal(values.lines, locale, decimals);
  const base = readAmount(values.supplierTotal, locale, decimals);
  const supplierTotal = base.kind === 'ok' ? base.value : null;
  return {
    linesTotal,
    complete,
    supplierTotal,
    mismatch:
      complete &&
      values.lines.length > 0 &&
      supplierTotal !== null &&
      compareDecimals(linesTotal, supplierTotal) !== 0,
  };
}

export type PurchaseFormErrors = PurchaseErrors;

export function countPurchaseErrors(errors: PurchaseFormErrors): number {
  return countDocumentErrors(errors);
}

function amountMessage(
  t: TFunction,
  kind: ReturnType<typeof readAmount>['kind'],
  decimals: number,
): string | null {
  switch (kind) {
    case 'ok':
    case 'empty':
      return null;
    case 'ambiguous':
      return t('purchases.form.errors.ambiguous');
    case 'decimals':
      return t('purchases.form.errors.supplierTotalDecimals', { count: decimals });
    case 'tooLarge':
      return t('purchases.form.errors.tooLarge');
    case 'format':
    case 'negative':
      return t('purchases.form.errors.number');
  }
}

/** Mensajes de las líneas con los textos de compras. */
export function purchaseLineMessages(t: TFunction): LineMessages {
  return {
    plain: (key) => t(`purchases.form.errors.${key}`),
    tooLong: (max) => t('purchases.form.errors.tooLong', { max }),
    tooManyLines: (max) => t('purchases.form.errors.tooManyLines', { max }),
    decimals: (field, count) => t(`purchases.form.errors.${field}Decimals`, { count }),
  };
}

/** Validación de forma antes de guardar el borrador (el servidor decide al final). */
export function validatePurchaseForm(
  values: PurchaseFormValues,
  ctx: PurchaseFormContext,
  options: { withNotes: boolean },
): PurchaseFormErrors {
  const { t } = ctx;
  const header: Partial<Record<PurchaseHeaderField, string>> = {};
  const messages = purchaseLineMessages(t);

  if (values.supplierId === '') {
    header.supplier =
      values.supplierText.trim() === ''
        ? t('purchases.form.errors.supplierRequired')
        : t('purchases.form.errors.supplierChoose');
  }
  const number = values.supplierInvoiceNumber.trim();
  if (number === '') header.supplierInvoiceNumber = t('purchases.form.errors.numberRequired');
  else {
    const problem = textProblem(messages, number, SUPPLIER_NUMBER_MAX_LENGTH);
    if (problem) header.supplierInvoiceNumber = problem;
    else if (!/[\p{L}\p{N}]/u.test(number)) {
      header.supplierInvoiceNumber = t('purchases.form.errors.numberAlnum');
    }
  }
  const supplierDate = values.supplierInvoiceDate;
  if (supplierDate === '') header.supplierInvoiceDate = t('purchases.form.errors.dateRequired');
  else if (!isValidIsoDate(supplierDate))
    header.supplierInvoiceDate = t('purchases.form.errors.date');
  else if (supplierDate > ctx.today) {
    header.supplierInvoiceDate = t('purchases.form.errors.dateFuture');
  }
  const datesOk = isValidIsoDate(supplierDate);
  for (const field of ['registrationDate', 'dueDate'] as const) {
    const value = values[field];
    if (value === '') continue;
    if (!isValidIsoDate(value)) header[field] = t('purchases.form.errors.date');
    else if (datesOk && value < supplierDate) {
      header[field] = t(`purchases.form.errors.${field}BeforeSupplier`);
    }
  }
  const base = readAmount(values.supplierTotal, ctx.locale, ctx.decimals);
  if (base.kind === 'empty') header.supplierTotal = t('purchases.form.errors.baseRequired');
  else if (base.kind === 'ok') {
    if (compareDecimals(base.value, '0') <= 0) {
      header.supplierTotal = t('purchases.form.errors.basePositive');
    }
  } else {
    const message = amountMessage(t, base.kind, ctx.decimals);
    if (message) header.supplierTotal = message;
  }
  if (options.withNotes) {
    const problem = textProblem(messages, values.notes, PURCHASE_NOTES_MAX_LENGTH);
    if (problem) header.notes = problem;
  }

  const { lines, general } = validateInvoiceLines(
    values.lines,
    {
      locale: ctx.locale,
      decimals: ctx.decimals,
      maxAmount: ctx.maxAmount,
      hasDefaultAccount: ctx.hasDefaultAccount,
      maxLines: MAX_PURCHASE_INVOICE_LINES,
      descriptionMaxLength: PURCHASE_LINE_DESCRIPTION_MAX_LENGTH,
    },
    messages,
  );
  return { header, lines, general };
}

/** Datos que se envían (llamar solo con el formulario ya validado). */
export function formToPurchaseInput(
  values: PurchaseFormValues,
  locale: string,
  decimals: number,
  withNotes: boolean,
): PurchaseInvoiceInput {
  const value = (stored: string, max: number) => {
    const read = readAmount(stored, locale, max);
    return read.kind === 'ok' ? read.value : '';
  };
  return {
    supplierId: values.supplierId,
    supplierInvoiceNumber: values.supplierInvoiceNumber.trim(),
    supplierInvoiceDate: values.supplierInvoiceDate,
    registrationDate: values.registrationDate,
    dueDate: values.dueDate,
    supplierTotal: value(values.supplierTotal, decimals),
    notes: withNotes ? values.notes.trim() : null,
    lines: values.lines.map((line) => lineInputValues(line, locale)),
  };
}

/** Une los errores del navegador y los del servidor (los del servidor mandan). */
export function mergePurchaseErrors(
  a: PurchaseFormErrors,
  b: PurchaseFormErrors,
): PurchaseFormErrors {
  return mergeDocumentErrors(a, b);
}
