import { type TextareaHTMLAttributes, useId } from 'react';
import { useTranslation } from 'react-i18next';
import { useFormat } from '../format/useFormat';
import styles from './Field.module.css';

/** Texto de varias líneas, con el aspecto de `Field` y los caracteres que quedan. */
export function TextAreaField({
  label,
  hint,
  value,
  maxLength,
  ...props
}: Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, 'id' | 'value' | 'maxLength'> & {
  label: string;
  hint?: string | undefined;
  value: string;
  maxLength: number;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const id = useId();
  const left = maxLength - value.length;
  return (
    <div className={styles.field}>
      <label className={styles.label} htmlFor={id}>
        {label}
      </label>
      <textarea
        id={id}
        className={`${styles.input} ${styles.multiline}`}
        value={value}
        maxLength={maxLength}
        aria-describedby={`${id}-hint`}
        {...props}
      />
      <p id={`${id}-hint`} className={styles.hint}>
        {hint}
        {/* Solo cuando importa: cerca del límite. */}
        {left <= maxLength / 10 && (
          <> {t('common.charactersLeft', { n: format.amount(String(left), {}) })}</>
        )}
      </p>
    </div>
  );
}
