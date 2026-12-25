/**
 * Formulario del borrador de factura de venta: valores tal como se escriben, validación
 * en el navegador con las reglas de forma del backend (serializers.py y services.py de
 * apps/invoicing; el servidor decide al final), total en vivo exacto (`decimalMath`,
 * nunca `number`) y paso a los datos que se envían.
 *
 * Solo se comprueba lo que el backend comprueba al guardar el borrador: cliente elegido,
 * fechas reales (AAAA-MM-DD), vencimiento no anterior a la emisión si están las dos,
 * observaciones y líneas. La fecha futura, el periodo abierto o el orden de la serie los
 * comprueba el servidor al emitir.
 */
import type { TFunction } from 'i18next';
import type { Account } from '../api/contract';
import {
  DEFAULT_INVOICE_LANGUAGE,
  type InvoiceLanguage,
  isZeroDecimal,
  MAX_SALES_INVOICE_LINES,
  plainDecimal,
  revenueAccountAllowed,
  SALES_LINE_DESCRIPTION_MAX_LENGTH,
  SALES_NOTES_MAX_LENGTH,
  type SalesErrors,
  type SalesHeaderField,
  type SalesInvoiceDetail,
  type SalesInvoiceInput,
} from '../api/salesInvoiceContract';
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

export interface SalesFormValues {
  customerId: string;
  customerText: string;
  issueDate: string;
  dueDate: string;
  deliveryDate: string;
  language: InvoiceLanguage;
  notes: string;
  lines: InvoiceLineValues[];
}

export type SalesFormErrors = SalesErrors;

export const NO_SALES_ERRORS: SalesFormErrors = { header: {}, lines: {}, general: [] };

export function emptySalesLine(): InvoiceLineValues {
  return emptyInvoiceLine('sline');
}

export function emptySalesForm(): SalesFormValues {
  return {
    customerId: '',
    customerText: '',
    issueDate: '',
    dueDate: '',
    deliveryDate: '',
    language: DEFAULT_INVOICE_LANGUAGE,
    notes: '',
    lines: [emptySalesLine()],
  };
}

/** Formulario con los datos de un borrador guardado. */
export function salesDetailToForm(invoice: SalesInvoiceDetail): SalesFormValues {
  return {
    customerId: invoice.customerId,
    customerText: stripControlChars(invoice.customerName),
    issueDate: invoice.issueDate ?? '',
    dueDate: invoice.dueDate ?? '',
    deliveryDate: invoice.deliveryDate ?? '',
    language: invoice.language,
    notes: invoice.notes ?? '',
    lines:
      invoice.lines.length === 0
        ? [emptySalesLine()]
        : invoice.lines.map((line) => ({
            ...emptySalesLine(),
            accountId: line.accountId,
            accountText: accountText({ code: line.accountCode, name: line.accountName }),
            description: line.description,
            quantity: plainDecimal(line.quantity),
            unitPrice: plainDecimal(line.unitPrice),
            discountPercent: isZeroDecimal(line.discountPercent)
              ? ''
              : plainDecimal(line.discountPercent),
          })),
  };
}

/**
 * Cuentas que admite una línea de venta (services.check_revenue_accounts): que admiten
 * movimientos ahora (activas, no de agrupación, sin subcuentas), sin tercero obligatorio
 * y de ingresos según la regla (70 salvo 709 y 70x9, más los prefijos adicionales).
 */
export function revenueAccounts(
  accounts: readonly Account[],
  extraPrefixes: readonly string[],
): Account[] {
  return accounts.filter(
    (account) =>
      account.acceptsEntries &&
      !account.requiresParty &&
      revenueAccountAllowed(account.code, extraPrefixes),
  );
}

export interface SalesFormContext {
  t: TFunction;
  locale: string;
  /** Decimales de la moneda base (XAF 0, EUR 2). */
  decimals: number;
  /** Hay cuenta de ingresos por defecto: una línea puede dejar la cuenta vacía. */
  hasDefaultAccount: boolean;
}

/** Mensajes de las líneas con los textos de ventas. */
export function salesLineMessages(t: TFunction): LineMessages {
  return {
    plain: (key) => t(`sales.form.errors.${key}`),
    tooLong: (max) => t('sales.form.errors.tooLong', { max }),
    tooManyLines: (max) => t('sales.form.errors.tooManyLines', { max }),
    decimals: (field, count) => t(`sales.form.errors.${field}Decimals`, { count }),
  };
}

/** Validación de forma antes de guardar el borrador (el servidor decide al final). */
export function validateSalesForm(
  values: SalesFormValues,
  ctx: SalesFormContext,
  options: { withNotes: boolean },
): SalesFormErrors {
  const { t } = ctx;
  const header: Partial<Record<SalesHeaderField, string>> = {};
  const messages = salesLineMessages(t);

  if (values.customerId === '') {
    header.customer =
      values.customerText.trim() === ''
        ? t('sales.form.errors.customerRequired')
        : t('sales.form.errors.customerChoose');
  }
  // DateField entrega lo escrito tal cual si no es una fecha: nunca se trata como vacío.
  for (const field of ['issueDate', 'dueDate', 'deliveryDate'] as const) {
    const value = values[field];
    if (value !== '' && !isValidIsoDate(value)) header[field] = t('sales.form.errors.date');
  }
  if (
    header.issueDate === undefined &&
    header.dueDate === undefined &&
    values.issueDate !== '' &&
    values.dueDate !== '' &&
    values.dueDate < values.issueDate
  ) {
    header.dueDate = t('sales.form.errors.dueBeforeIssue');
  }
  if (options.withNotes) {
    // Se envían recortadas y DRF recorta antes de comprobar: se valida lo que se envía.
    const problem = textProblem(messages, values.notes.trim(), SALES_NOTES_MAX_LENGTH);
    if (problem) header.notes = problem;
  }
  const { lines, general } = validateInvoiceLines(
    values.lines,
    {
      locale: ctx.locale,
      decimals: ctx.decimals,
      hasDefaultAccount: ctx.hasDefaultAccount,
      maxLines: MAX_SALES_INVOICE_LINES,
      descriptionMaxLength: SALES_LINE_DESCRIPTION_MAX_LENGTH,
    },
    messages,
  );
  return { header, lines, general };
}

export function countSalesErrors(errors: SalesFormErrors): number {
  return countDocumentErrors(errors);
}

export function mergeSalesErrors(a: SalesFormErrors, b: SalesFormErrors): SalesFormErrors {
  return mergeDocumentErrors(a, b);
}

/** Total en vivo: suma exacta de las líneas que se pueden calcular. */
export function liveSalesTotal(values: SalesFormValues, locale: string, decimals: number) {
  return liveLinesTotal(values.lines, locale, decimals);
}

/** Datos que se envían (llamar solo con el formulario ya validado). */
export function formToSalesInput(
  values: SalesFormValues,
  locale: string,
  withNotes: boolean,
): SalesInvoiceInput {
  return {
    customerId: values.customerId,
    issueDate: values.issueDate,
    dueDate: values.dueDate,
    deliveryDate: values.deliveryDate,
    language: values.language,
    notes: withNotes ? values.notes.trim() : null,
    lines: values.lines.map((line) => lineInputValues(line, locale)),
  };
}
