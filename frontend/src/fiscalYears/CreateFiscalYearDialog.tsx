import { type SyntheticEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { FiscalYear } from '../api/contract';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { DateField } from '../components/DateField';
import { useFocusFirstInvalid } from '../components/useFocusFirstInvalid';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { useCreateFiscalYear } from '../data/accountingQueries';
import { describeApiError } from '../data/apiErrorMessage';
import { useFormat } from '../format/useFormat';
import { isValidIsoDate } from '../format/today';
import { firstYearEndOptions, lastFiscalYear, nextFiscalYear } from './fiscalYears';
import styles from './FiscalYears.module.css';

export interface CreateFiscalYearDialogProps {
  companyId: string;
  years: readonly FiscalYear[];
  onClose: () => void;
  onCreated: (year: FiscalYear) => void;
}

/**
 * Alta de un ejercicio. El primero: fecha de inicio libre y, si empieza en el segundo
 * semestre, elegir entre fin corto o largo (POR VERIFICAR). Los siguientes: el backend
 * solo admite el contiguo, así que se propone tal cual.
 */
export function CreateFiscalYearDialog({
  companyId,
  years,
  onClose,
  onCreated,
}: CreateFiscalYearDialogProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const mutation = useCreateFiscalYear(companyId);
  const { formRef, focusFirstInvalid } = useFocusFirstInvalid();
  const submitGuard = useSubmitGuard();
  const last = lastFiscalYear(years);
  const next = last ? nextFiscalYear(last) : null;
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState<string | null>(null);
  const [errors, setErrors] = useState<{ startDate?: string; endDate?: string }>({});
  const legendId = useId();

  const endOptions = !next && isValidIsoDate(startDate) ? firstYearEndOptions(startDate) : [];
  const chosenEnd = endOptions.length > 1 ? (endDate ?? endOptions[0]) : undefined;

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (mutation.isPending) return;
    const start = next ? next.startDate : startDate;
    if (!next) {
      const error =
        startDate === ''
          ? t('fiscal.form.errors.startRequired')
          : !isValidIsoDate(startDate)
            ? t('fiscal.form.errors.startInvalid')
            : undefined;
      setErrors(error ? { startDate: error } : {});
      if (error) {
        focusFirstInvalid();
        return;
      }
    }
    if (!submitGuard.acquire()) return;
    mutation.reset();
    mutation.mutate(
      { startDate: start, endDate: chosenEnd },
      {
        onSettled: submitGuard.release,
        onSuccess: onCreated,
        onError: (error) => {
          const fields = describeApiError(error, t).fields;
          setErrors({
            ...(fields.startDate ? { startDate: fields.startDate } : {}),
            ...(fields.endDate ? { endDate: fields.endDate } : {}),
          });
          focusFirstInvalid();
        },
      },
    );
  };

  return (
    <Dialog
      icon="periods"
      title={t('fiscal.form.title')}
      onClose={onClose}
      busy={mutation.isPending}
    >
      <form ref={formRef} className={styles.form} onSubmit={onSubmit} noValidate>
        {mutation.isError && <ApiErrorNotice error={mutation.error} />}
        {next ? (
          <p>
            {t('fiscal.form.next', {
              start: format.date(next.startDate),
              end: format.date(next.endDate),
            })}
          </p>
        ) : (
          <>
            <DateField
              label={t('fiscal.form.startDate')}
              name="start_date"
              value={startDate}
              onChange={(date) => {
                setStartDate(date);
                setEndDate(null);
              }}
              hint={t('fiscal.form.firstHint')}
              error={errors.startDate}
            />
            {endOptions.length > 1 && (
              <fieldset className={styles.fieldset} aria-describedby={`${legendId}-note`}>
                <legend className={styles.legend}>{t('fiscal.form.endLegend')}</legend>
                {endOptions.map((option, index) => (
                  <label key={option} className={styles.radio}>
                    <input
                      type="radio"
                      name="end_date"
                      value={option}
                      checked={chosenEnd === option}
                      onChange={() => setEndDate(option)}
                    />
                    {index === 0
                      ? t('fiscal.form.endShort', { date: format.date(option) })
                      : t('fiscal.form.endLong', { date: format.date(option) })}
                  </label>
                ))}
                <p id={`${legendId}-note`} className={styles.note}>
                  {t('fiscal.form.longNote')}
                </p>
                {errors.endDate && <p className={styles.error}>{errors.endDate}</p>}
              </fieldset>
            )}
          </>
        )}
        <p className={styles.note}>{t('fiscal.form.periods')}</p>
        <DialogActions>
          <DialogCancel onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel')}
          </DialogCancel>
          <Button type="submit" variant="primary" disabled={mutation.isPending}>
            {mutation.isPending ? t('fiscal.form.submitting') : t('fiscal.form.submit')}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
