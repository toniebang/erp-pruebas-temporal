import { useCompany } from '../company/useCompany';
import { currencyFractionDigits } from '../format/amount';
import { parseAmountInput } from '../format/amountInput';
import { compareDecimals, sumDecimals } from '../format/decimalMath';
import { serverFields } from '../i18n/serverMessages';
import { type SyntheticEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  DESCRIPTION_MAX_LENGTH,
  DOCUMENT_REFERENCE_MAX_LENGTH,
  type EntryDetail,
  type EntryHeaderField,
  entryReverseBody,
  parseEntryErrors,
  type ReverseInput,
} from '../api/entryContract';
import type { ValidationErrorParser } from '../api/contract';
import { isApiError } from '../api/errors';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Field } from '../components/Field';
import { DateField } from '../components/DateField';
import { useFocusFirstInvalid } from '../components/useFocusFirstInvalid';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { useFiscalYears } from '../data/accountingQueries';
import { useReverseEntry } from '../data/entryQueries';
import { isValidIsoDate } from '../format/today';
import { charCount, hasControlChars, htmlMaxLength } from '../format/unicodeText';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { newIdempotencyKey } from '../parties/partyForm';
import { answeredWithoutPosting, type IdempotencyMemory } from './useEntryDraft';
import styles from './Entries.module.css';

type ReverseField = Extract<
  EntryHeaderField,
  'date' | 'documentReference' | 'documentDate' | 'description'
>;
type ReverseErrors = Partial<Record<ReverseField, string>>;

/**
 * En el aviso van los mensajes del servidor que no son de un campo del diálogo: los
 * generales («ya está revertido», «es el de la factura…»), los del diario y los de las
 * líneas del storno (p. ej. una cuenta desactivada que quedaría con saldo).
 */
const generalOnly: ValidationErrorParser = (body) => {
  const parsed = parseEntryErrors(body);
  // Se reconstruye el mensaje original del servidor («Línea 2: …», en español como todos).
  const lineMessages = Object.entries(parsed.lines).flatMap(([index, line]) =>
    Object.values(line).map((message) => `Línea ${String(Number(index) + 1)}: ${message}`),
  );
  const journal = parsed.header.journal ? [parsed.header.journal] : [];
  return { fields: {}, general: [...parsed.general, ...journal, ...lineMessages] };
};

export interface ReverseEntryDialogProps {
  companyId: string;
  entry: EntryDetail;
  /** Claves `Idempotency-Key` por contenido; viven en la pantalla (sobreviven al cierre). */
  idempotencyKeys: IdempotencyMemory;
  onClose: () => void;
  onReversed: (reversal: EntryDetail) => void;
}

/**
 * Reversión de un asiento: fecha (obligatoria, sin «hoy» implícito, D-011), justificante
 * propio (propuesto «Corrección de …») y concepto propuesto. El servidor contabiliza el
 * storno en el mismo diario, con importes negativos en la columna de origen.
 * La corrección parcial solo admite líneas con saldo en moneda base (0023).
 */
export function ReverseEntryDialog({
  companyId,
  entry: currentEntry,
  idempotencyKeys,
  onClose,
  onReversed,
}: ReverseEntryDialogProps) {
  // Mantener el saldo que vio el usuario aunque la ficha se actualice en segundo plano.
  const [entry] = useState(currentEntry);
  const { t } = useTranslation();
  const format = useFormat();
  const today = useBusinessToday();
  const { currency } = useCompany();
  const decimals = currencyFractionDigits(currency);
  const [partial, setPartial] = useState(false);
  const [amounts, setAmounts] = useState<Record<number, string>>({});
  const rows = entry.lines
    .map((line) => {
      const debit = compareDecimals(line.debit, '0') > 0;
      const remaining = line.remaining ?? (debit ? line.debit : line.credit);
      const value = amounts[line.lineNo] ?? '';
      const parsed = parseAmountInput(value, format.locale, decimals);
      const amount = parsed.kind === 'ok' ? parsed.value : '0';
      const invalid =
        parsed.kind !== 'empty' &&
        (parsed.kind !== 'ok' ||
          compareDecimals(amount, '0') <= 0 ||
          compareDecimals(amount, remaining) > 0);
      return { line, debit, remaining, value, amount, invalid };
    })
    .filter((row) => compareDecimals(row.remaining, '0') > 0);
  const debit = sumDecimals(rows.filter((r) => r.debit).map((r) => r.amount));
  const credit = sumDecimals(rows.filter((r) => !r.debit).map((r) => r.amount));
  const balanced = compareDecimals(debit, credit) === 0 && compareDecimals(debit, '0') > 0;
  const valid = !partial || (balanced && !rows.some((r) => r.invalid));
  const allocations = rows
    .filter((r) => compareDecimals(r.amount, '0') > 0)
    .map((r) => ({ line_no: r.line.lineNo, amount: r.amount }));
  const complete = rows.every((r) => compareDecimals(r.amount, r.remaining) === 0);
  const money = (value: string) => format.amount(value, { currency });
  const mutation = useReverseEntry(companyId);
  // El storno no se hace en otro ejercicio (decisión provisional del usuario, POR
  // VERIFICAR en la segunda consulta al contador): la fecha no pasa del fin del ejercicio
  // del asiento. Si la lista de ejercicios no ha cargado, decide el servidor.
  const fiscalYear = useFiscalYears(companyId).data?.find((year) => year.id === entry.fiscalYearId);
  const yearEnd = fiscalYear?.endDate ?? null;
  const lastDate = yearEnd !== null && yearEnd < today ? yearEnd : today;
  const { formRef, focusFirstInvalid } = useFocusFirstInvalid();
  const submitGuard = useSubmitGuard();
  const [date, setDate] = useState('');
  const [documentReference, setDocumentReference] = useState(
    t('entries.reverse.defaultReference', { number: entry.number }),
  );
  const [documentDate, setDocumentDate] = useState('');
  const [customDescription, setDescription] = useState<string | null>(null);
  const description =
    customDescription ??
    t(partial && !complete ? 'storno.of' : 'entries.reverse.defaultDescription', {
      number: entry.number,
    });
  const [errors, setErrors] = useState<ReverseErrors>({});

  const validate = (): ReverseErrors => {
    const found: ReverseErrors = {};
    const todayText = format.date(today);
    if (date === '') found.date = t('entries.form.errors.dateRequired');
    else if (!isValidIsoDate(date)) found.date = t('entries.form.errors.dateInvalid');
    else if (date < entry.date) {
      found.date = t('entries.reverse.errors.dateBefore', { date: format.date(entry.date) });
    } else if (yearEnd !== null && date > yearEnd) {
      found.date = t('entries.reverse.errors.otherFiscalYear', { end: format.date(yearEnd) });
    } else if (date > today) found.date = t('entries.form.errors.dateFuture', { today: todayText });
    const reference = documentReference.trim();
    if (reference === '') found.documentReference = t('entries.form.errors.referenceRequired');
    else if (charCount(reference) > DOCUMENT_REFERENCE_MAX_LENGTH) {
      found.documentReference = t('entries.form.errors.tooLong', {
        max: DOCUMENT_REFERENCE_MAX_LENGTH,
      });
    } else if (hasControlChars(reference)) {
      found.documentReference = t('entries.form.errors.controlChars');
    }
    if (documentDate !== '') {
      if (!isValidIsoDate(documentDate)) {
        found.documentDate = t('entries.form.errors.documentDateInvalid');
      } else if (documentDate > today) {
        found.documentDate = t('entries.form.errors.documentDateFuture', { today: todayText });
      }
    }
    const concept = description.trim();
    if (charCount(concept) > DESCRIPTION_MAX_LENGTH) {
      found.description = t('entries.form.errors.tooLong', { max: DESCRIPTION_MAX_LENGTH });
    } else if (hasControlChars(concept)) {
      found.description = t('entries.form.errors.controlChars');
    }
    return found;
  };

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (mutation.isPending || !valid) return;
    const found = validate();
    setErrors(found);
    if (Object.keys(found).length > 0) {
      focusFirstInvalid();
      return;
    }
    if (!submitGuard.acquire()) return;
    const input: ReverseInput = {
      ...(partial ? { allocations } : {}),
      ...(entry.corrections ? { previousCorrections: entry.corrections.length } : {}),
      date,
      documentReference: documentReference.trim(),
      documentDate,
      description: description.trim(),
    };
    const body = JSON.stringify(entryReverseBody(input));
    let key = idempotencyKeys.get(body);
    if (key === undefined) {
      key = newIdempotencyKey();
      idempotencyKeys.set(body, key);
    }
    mutation.reset();
    mutation.mutate(
      { entryId: entry.id, input, idempotencyKey: key },
      {
        onSettled: submitGuard.release,
        onSuccess: (reversal) => {
          idempotencyKeys.delete(body);
          onReversed(reversal);
        },
        onError: (error) => {
          // Rechazado sin contabilizar (p. ej. «ya está revertido»): el próximo envío lleva
          // otra clave. El motivo concreto del servidor se ve en el aviso (generalOnly).
          if (isApiError(error) && answeredWithoutPosting(error)) idempotencyKeys.delete(body);
          if (isApiError(error) && error.kind === 'validation') {
            const header = serverFields(parseEntryErrors(error.body).header);
            setErrors({
              ...(header.date ? { date: header.date } : {}),
              ...(header.documentReference ? { documentReference: header.documentReference } : {}),
              ...(header.documentDate ? { documentDate: header.documentDate } : {}),
              ...(header.description ? { description: header.description } : {}),
            });
            focusFirstInvalid();
          }
        },
      },
    );
  };

  return (
    <Dialog
      icon="reversal"
      tone="warning"
      title={t('entries.reverse.title', { number: entry.number })}
      onClose={onClose}
      wide={partial}
      busy={mutation.isPending}
    >
      <form ref={formRef} className={styles.dialogForm} onSubmit={onSubmit} noValidate>
        {!entry.lines.some((l) => l.foreign) && (
          <div className={styles.stornoMode}>
            <button
              type="button"
              disabled={mutation.isPending}
              aria-pressed={!partial}
              onClick={() => setPartial(false)}
            >
              {t(entry.hasPartials ? 'storno.close' : 'storno.full')}
            </button>
            <button
              type="button"
              disabled={mutation.isPending}
              aria-pressed={partial}
              onClick={() => setPartial(true)}
            >
              {t('storno.partial')}
            </button>
          </div>
        )}
        {partial ? (
          <div className={styles.stornoBody}>
            <p className={styles.note}>{t('storno.help', { currency })}</p>
            {rows.map(({ line, debit, remaining, value, invalid }) => (
              <label key={line.lineNo} className={styles.stornoLine}>
                <span>
                  <strong>
                    {line.lineNo} · {line.accountCode} ·{' '}
                    {t(debit ? 'entries.lines.debit' : 'entries.lines.credit')}
                  </strong>
                  <small>
                    {line.accountName}
                    {line.party && ' · ' + line.party.name}
                  </small>
                  {line.description && <small>{line.description}</small>}
                </span>
                <span>
                  {t('storno.available')}
                  <strong>{money(remaining)}</strong>
                </span>
                <input
                  aria-label={t('storno.amount', { n: line.lineNo })}
                  inputMode="decimal"
                  disabled={mutation.isPending}
                  aria-invalid={invalid}
                  placeholder="0"
                  value={value}
                  onChange={(e) => setAmounts({ ...amounts, [line.lineNo]: e.target.value })}
                />
              </label>
            ))}
            <div className={styles.stornoTotals} role="status">
              <span>
                {t('entries.lines.debit')} <strong>{money(debit)}</strong>
              </span>
              <span>
                {t('entries.lines.credit')} <strong>{money(credit)}</strong>
              </span>
            </div>
            {rows.some((r) => r.invalid) ? (
              <p role="alert">{t('storno.invalid')}</p>
            ) : !balanced && allocations.length > 0 ? (
              <p role="alert">{t('storno.balance')}</p>
            ) : complete ? (
              <p>{t('storno.complete')}</p>
            ) : null}
          </div>
        ) : (
          <p>
            {entry.hasPartials
              ? t('storno.rest', {
                  amount: money(sumDecimals(rows.filter((r) => r.debit).map((r) => r.remaining))),
                })
              : t('entries.reverse.text', { number: entry.number, journal: entry.journalCode })}
          </p>
        )}
        <p className={styles.note}>{t('entries.detail.invoiceNote')}</p>
        {mutation.isError && (
          <ApiErrorNotice
            error={mutation.error}
            title={t('entries.form.postError')}
            parseErrors={generalOnly}
          />
        )}
        <DateField
          label={t('entries.reverse.date')}
          hint={
            yearEnd !== null && yearEnd < today
              ? t('entries.reverse.dateHintYearEnd', {
                  from: format.date(entry.date),
                  to: format.date(yearEnd),
                })
              : t('entries.reverse.dateHint', { from: format.date(entry.date) })
          }
          min={entry.date}
          max={lastDate}
          value={date}
          error={errors.date}
          onChange={setDate}
        />
        <Field
          label={t('entries.reverse.documentReference')}
          hint={t('entries.reverse.documentReferenceHint')}
          maxLength={htmlMaxLength(DOCUMENT_REFERENCE_MAX_LENGTH)}
          value={documentReference}
          error={errors.documentReference}
          onChange={(event) => setDocumentReference(event.target.value)}
        />
        <DateField
          label={t('entries.reverse.documentDate')}
          hint={t('entries.reverse.documentDateHint')}
          max={today}
          value={documentDate}
          error={errors.documentDate}
          onChange={setDocumentDate}
        />
        <Field
          label={t('entries.reverse.description')}
          hint={t('entries.reverse.descriptionHint')}
          maxLength={htmlMaxLength(DESCRIPTION_MAX_LENGTH)}
          value={description}
          error={errors.description}
          onChange={(event) => setDescription(event.target.value)}
        />
        <DialogActions>
          <DialogCancel onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel')}
          </DialogCancel>
          <Button type="submit" variant="primary" disabled={mutation.isPending || !valid}>
            {mutation.isPending
              ? t('entries.reverse.submitting')
              : partial && !complete
                ? t('storno.submit')
                : t('entries.reverse.submit')}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
