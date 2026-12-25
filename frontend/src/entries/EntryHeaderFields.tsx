import { stripControlChars } from '../format/unicodeText';
import { useTranslation } from 'react-i18next';
import {
  DESCRIPTION_MAX_LENGTH,
  DOCUMENT_REFERENCE_MAX_LENGTH,
  type EntryHeaderField,
  type Journal,
} from '../api/entryContract';
import { Field } from '../components/Field';
import { DateField } from '../components/DateField';
import { SelectField } from '../components/SelectField';
import { htmlMaxLength } from '../format/unicodeText';
import type { EntryFormValues } from './entryForm';
import styles from './Entries.module.css';

export interface EntryHeaderFieldsProps {
  values: EntryFormValues;
  onChange: (change: Partial<EntryFormValues>) => void;
  /** Solo los diarios activos (no se contabiliza en uno desactivado). */
  journals: readonly Journal[];
  today: string;
  errors: Partial<Record<EntryHeaderField, string>>;
}

/** Cabecera del asiento: diario, fecha, justificante y su fecha, concepto. */
export function EntryHeaderFields({
  values,
  onChange,
  journals,
  today,
  errors,
}: EntryHeaderFieldsProps) {
  const { t } = useTranslation();
  return (
    <fieldset className={`${styles.document} ${styles.headerFields}`}>
      <legend className="visually-hidden">{t('entries.form.header')}</legend>
      <SelectField
        label={t('entries.form.journal')}
        hint={t('entries.form.journalHint')}
        value={values.journalId}
        error={errors.journal}
        onChange={(event) => onChange({ journalId: event.target.value })}
        options={[
          { value: '', label: t('entries.form.journalChoose') },
          ...journals.map((journal) => ({
            value: journal.id,
            label: `${journal.code} — ${stripControlChars(journal.name)}`,
          })),
        ]}
      />
      <DateField
        label={t('entries.form.date')}
        hint={t('entries.form.dateHint')}
        max={today}
        value={values.date}
        error={errors.date}
        onChange={(date) => onChange({ date })}
      />
      <Field
        label={t('entries.form.documentReference')}
        hint={t('entries.form.documentReferenceHint')}
        autoComplete="off"
        maxLength={htmlMaxLength(DOCUMENT_REFERENCE_MAX_LENGTH)}
        value={values.documentReference}
        error={errors.documentReference}
        onChange={(event) => onChange({ documentReference: event.target.value })}
      />
      <DateField
        label={t('entries.form.documentDate')}
        hint={t('entries.form.documentDateHint')}
        max={today}
        value={values.documentDate}
        error={errors.documentDate}
        onChange={(date) => onChange({ documentDate: date })}
      />
      <Field
        className={styles.fullRow}
        label={t('entries.form.description')}
        autoComplete="off"
        maxLength={htmlMaxLength(DESCRIPTION_MAX_LENGTH)}
        value={values.description}
        error={errors.description}
        onChange={(event) => onChange({ description: event.target.value })}
      />
    </fieldset>
  );
}
