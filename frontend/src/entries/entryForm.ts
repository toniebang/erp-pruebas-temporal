/**
 * Formulario de alta de asiento: valores tal como se escriben, totales en vivo (exactos,
 * con `decimalMath`), validación en el navegador con las mismas reglas de forma que el
 * backend (`EntryCreateSerializer` y `services._validate_*`; el servidor decide al final)
 * y paso a los datos que se envían.
 *
 * Solo moneda base (decisión del usuario): ni moneda extranjera ni tipo de cambio.
 */
import type { TFunction } from 'i18next';
import type { Account } from '../api/contract';
import {
  DESCRIPTION_MAX_LENGTH,
  DOCUMENT_REFERENCE_MAX_LENGTH,
  type EntryErrors,
  type EntryHeaderField,
  type EntryInput,
  type EntryLineField,
  MAX_ENTRY_LINES,
  MIN_ENTRY_LINES,
} from '../api/entryContract';
import { type AmountInput, displayAmount, readAmount, toStoredAmount } from '../format/amountInput';
import { compareDecimals, subtractDecimals, sumDecimals, absDecimal } from '../format/decimalMath';
import { formatDate } from '../format/date';
import { isValidIsoDate } from '../format/today';
import { charCount, hasControlChars, stripControlChars } from '../format/unicodeText';

export interface EntryLineValues {
  /** Clave estable de la fila (no se envía). */
  key: string;
  accountId: string;
  /** Texto del buscador de cuentas («411 Clientes» al elegirla). */
  accountText: string;
  partyId: string;
  partyText: string;
  description: string;
  /**
   * Importes guardados: el valor canónico («1500», «12.5») en cuanto lo escrito se puede
   * leer (no cambia al cambiar de idioma); si no, lo escrito tal cual, para señalar el
   * error (format/amountInput.ts: `toStoredAmount`).
   */
  debit: string;
  credit: string;
}

export interface EntryFormValues {
  journalId: string;
  date: string;
  documentReference: string;
  documentDate: string;
  description: string;
  lines: EntryLineValues[];
}

let lineCounter = 0;

export function emptyLine(): EntryLineValues {
  lineCounter += 1;
  return {
    key: `line-${String(lineCounter)}`,
    accountId: '',
    accountText: '',
    partyId: '',
    partyText: '',
    description: '',
    debit: '',
    credit: '',
  };
}

/** Formulario vacío: fecha de hoy (Malabo) y dos líneas, el mínimo de un asiento. */
export function emptyEntryForm(today: string): EntryFormValues {
  return {
    journalId: '',
    date: today,
    documentReference: '',
    documentDate: '',
    description: '',
    lines: [emptyLine(), emptyLine()],
  };
}

export function accountLabel(account: Pick<Account, 'code' | 'name'>): string {
  return `${account.code} ${stripControlChars(account.name)}`;
}

/** Contexto de la validación: idioma (para leer importes), moneda base, hoy y cuentas. */
export interface EntryFormContext {
  t: TFunction;
  locale: string;
  currency: string;
  /** Decimales de la moneda base (XAF 0, EUR 2). */
  decimals: number;
  today: string;
  accounts: ReadonlyMap<string, Account>;
  /**
   * Ids de los diarios activos; null mientras no se han cargado (o si falló la carga):
   * entonces no se puede contabilizar, como sin la lista de cuentas. Sin indicar
   * (undefined) no se comprueba.
   */
  activeJournalIds?: ReadonlySet<string> | null;
}

export interface LineAmounts {
  debit: AmountInput;
  credit: AmountInput;
}

export function lineAmounts(line: EntryLineValues, locale: string, decimals: number): LineAmounts {
  return {
    debit: readAmount(line.debit, locale, decimals),
    credit: readAmount(line.credit, locale, decimals),
  };
}

/** Importe positivo de un lado de la línea, o null si está vacío, es cero o no es válido. */
function positive(amount: AmountInput): string | null {
  return amount.kind === 'ok' && compareDecimals(amount.value, '0') > 0 ? amount.value : null;
}

export interface EntryTotals {
  debit: string;
  credit: string;
  /** Debe − Haber. */
  difference: string;
  balanced: boolean;
  /** Ninguna línea tiene importe todavía. */
  empty: boolean;
}

/** Totales en vivo (las líneas con importes no válidos no suman). */
export function entryTotals(
  lines: readonly EntryLineValues[],
  locale: string,
  decimals: number,
): EntryTotals {
  const debits: string[] = [];
  const credits: string[] = [];
  for (const line of lines) {
    const amounts = lineAmounts(line, locale, decimals);
    const debit = positive(amounts.debit);
    const credit = positive(amounts.credit);
    if (debit) debits.push(debit);
    if (credit) credits.push(credit);
  }
  const debit = sumDecimals(debits);
  const credit = sumDecimals(credits);
  const difference = subtractDecimals(debit, credit);
  return {
    debit,
    credit,
    difference,
    balanced: compareDecimals(difference, '0') === 0,
    empty: debits.length === 0 && credits.length === 0,
  };
}

/** El descuadre en valor absoluto, para «Descuadre de 5.000 XAF». */
export function absoluteDifference(totals: EntryTotals): string {
  return absDecimal(totals.difference);
}

export type EntryFormErrors = EntryErrors;

export function countErrors(errors: EntryFormErrors): number {
  const header = Object.keys(errors.header).length;
  const lines = Object.values(errors.lines).reduce(
    (sum, line) => sum + Object.keys(line).length,
    0,
  );
  return header + lines + errors.general.length;
}

function textError(
  t: TFunction,
  value: string,
  max: number,
  required: string | null,
): string | undefined {
  const trimmed = value.trim();
  if (trimmed === '') return required ?? undefined;
  if (charCount(trimmed) > max) return t('entries.form.errors.tooLong', { max });
  if (hasControlChars(trimmed)) return t('entries.form.errors.controlChars');
  return undefined;
}

function amountError(ctx: EntryFormContext, amount: AmountInput): string | undefined {
  const { t, currency, decimals } = ctx;
  switch (amount.kind) {
    case 'format':
      return t('entries.form.errors.amountFormat');
    case 'negative':
      return t('entries.form.errors.amountNegative');
    case 'ambiguous':
      return t('entries.form.errors.amountAmbiguous');
    case 'decimals':
      return decimals === 0
        ? t('entries.form.errors.amountNoDecimals', { currency })
        : t('entries.form.errors.amountDecimals', { count: decimals, currency });
    case 'tooLarge':
      return t('entries.form.errors.amountTooLarge');
    default:
      return undefined;
  }
}

function validateLine(
  ctx: EntryFormContext,
  line: EntryLineValues,
): Partial<Record<EntryLineField, string>> {
  const { t } = ctx;
  const errors: Partial<Record<EntryLineField, string>> = {};
  const account = ctx.accounts.get(line.accountId);
  if (line.accountId === '') {
    errors.account =
      line.accountText.trim() === ''
        ? t('entries.form.errors.accountRequired')
        : t('entries.form.errors.accountFromList');
  } else if (!account) {
    // No está en la lista cargada (aún no se ha cargado, o ya no existe).
    errors.account = t('entries.form.errors.accountNotFound');
  } else if (!account.acceptsEntries) {
    errors.account = t('entries.form.errors.accountNotAllowed', { code: account.code });
  } else if (account.requiresParty && line.partyId === '') {
    errors.party =
      line.partyText.trim() === ''
        ? t('entries.form.errors.partyRequired', { code: account.code })
        : t('entries.form.errors.partyFromList');
  }

  const description = textError(t, line.description, DESCRIPTION_MAX_LENGTH, null);
  if (description) errors.description = description;

  const amounts = lineAmounts(line, ctx.locale, ctx.decimals);
  const invalid = amountError(ctx, amounts.debit) ?? amountError(ctx, amounts.credit);
  const debit = positive(amounts.debit);
  const credit = positive(amounts.credit);
  if (invalid) errors.amount = invalid;
  else if (debit && credit) errors.amount = t('entries.form.errors.amountBoth');
  else if (!debit && !credit) errors.amount = t('entries.form.errors.amountRequired');
  return errors;
}

/** Errores por campo, por línea (índice) y generales. Vacío: se puede contabilizar. */
export function validateEntryForm(values: EntryFormValues, ctx: EntryFormContext): EntryFormErrors {
  const { t, today, locale } = ctx;
  const header: Partial<Record<EntryHeaderField, string>> = {};
  const todayText = formatDate(today, locale);
  if (values.journalId === '') header.journal = t('entries.form.errors.journalRequired');
  else if (ctx.activeJournalIds === null) {
    header.journal = t('entries.form.errors.journalsNotLoaded');
  } else if (ctx.activeJournalIds && !ctx.activeJournalIds.has(values.journalId)) {
    // El diario del borrador se ha desactivado (o ya no existe) desde que se eligió.
    header.journal = t('entries.form.errors.journalInactive');
  }

  if (values.date === '') header.date = t('entries.form.errors.dateRequired');
  else if (!isValidIsoDate(values.date)) header.date = t('entries.form.errors.dateInvalid');
  else if (values.date > today) {
    header.date = t('entries.form.errors.dateFuture', { today: todayText });
  }

  const reference = textError(
    t,
    values.documentReference,
    DOCUMENT_REFERENCE_MAX_LENGTH,
    t('entries.form.errors.referenceRequired'),
  );
  if (reference) header.documentReference = reference;

  if (values.documentDate !== '') {
    if (!isValidIsoDate(values.documentDate)) {
      header.documentDate = t('entries.form.errors.documentDateInvalid');
    } else if (values.documentDate > today) {
      header.documentDate = t('entries.form.errors.documentDateFuture', { today: todayText });
    }
  }

  const description = textError(
    t,
    values.description,
    DESCRIPTION_MAX_LENGTH,
    t('entries.form.errors.descriptionRequired'),
  );
  if (description) header.description = description;

  const lines: EntryFormErrors['lines'] = {};
  values.lines.forEach((line, index) => {
    const found = validateLine(ctx, line);
    if (Object.keys(found).length > 0) lines[index] = found;
  });

  const general: string[] = [];
  if (values.lines.length < MIN_ENTRY_LINES) general.push(t('entries.form.errors.tooFewLines'));
  if (values.lines.length > MAX_ENTRY_LINES) {
    general.push(t('entries.form.errors.tooManyLines', { max: MAX_ENTRY_LINES }));
  }
  // El descuadre solo cuenta si todas las líneas tienen importes válidos: si no, el
  // aviso de la línea ya dice qué falta.
  const linesOk = Object.values(lines).every((line) => !line.amount);
  if (linesOk && !entryTotals(values.lines, locale, ctx.decimals).balanced) {
    general.push(t('entries.form.errors.unbalanced'));
  }
  return { header, lines, general };
}

/** Datos que se envían (llamar solo con el formulario ya validado). */
export function formToEntryInput(
  values: EntryFormValues,
  locale: string,
  decimals: number,
  accounts: ReadonlyMap<string, Account>,
): EntryInput {
  return {
    journalId: values.journalId,
    date: values.date,
    documentReference: values.documentReference.trim(),
    documentDate: values.documentDate,
    description: values.description.trim(),
    lines: values.lines.map((line) => {
      const amounts = lineAmounts(line, locale, decimals);
      return {
        accountId: line.accountId,
        debit: positive(amounts.debit) ?? '',
        credit: positive(amounts.credit) ?? '',
        description: line.description.trim(),
        // El tercero solo va si la cuenta lo exige (el backend lo prohíbe en las demás).
        partyId:
          line.partyId !== '' && accounts.get(line.accountId)?.requiresParty === true
            ? line.partyId
            : null,
      };
    }),
  };
}

/** Importe escrito, tal como se muestra fuera del campo («1.837.500» en español). */
export function formatAmountInput(
  text: string,
  locale: string,
  decimals: number,
  currency?: string,
): string {
  return displayAmount(toStoredAmount(text, locale, decimals), locale, decimals, currency);
}

/**
 * Errores del servidor para la pantalla: los de una línea que no está en el formulario
 * («Línea 9: …» con dos líneas, `{"lines": {"5": …}}`, «Línea 0: …») no se pierden:
 * pasan a los generales con su número de línea («Línea 9: …»).
 */
export function placeServerErrors(
  errors: EntryFormErrors,
  lineCount: number,
  lineLabel: (number: number) => string,
): EntryFormErrors {
  const lines: EntryFormErrors['lines'] = {};
  const general = [...errors.general];
  for (const [indexText, fields] of Object.entries(errors.lines)) {
    const index = Number(indexText);
    if (Number.isInteger(index) && index >= 0 && index < lineCount) {
      lines[index] = fields;
    } else {
      for (const message of Object.values(fields)) {
        general.push(`${lineLabel(index + 1)}: ${message}`);
      }
    }
  }
  return { header: errors.header, lines, general };
}
