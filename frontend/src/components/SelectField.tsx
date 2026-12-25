import { type SelectHTMLAttributes, useId } from 'react';
import fieldStyles from './Field.module.css';
import { Icon } from './Icon';
import { useInListBar } from './listBarContext';
import selectStyles from './SelectField.module.css';

export interface SelectOption {
  value: string;
  label: string;
}

export interface SelectFieldProps extends Omit<SelectHTMLAttributes<HTMLSelectElement>, 'id'> {
  label: string;
  options: readonly SelectOption[];
  hint?: string | undefined;
  /** Error de validación: qué falla y cómo arreglarlo. */
  error?: string | null | undefined;
}

/**
 * Desplegable con etiqueta visible encima, con el mismo aspecto que `Field`. Por dentro
 * es un `<select>` nativo (teclado, lectores de pantalla y móvil como siempre); el campo
 * cerrado lleva el estilo del diseño y, donde el navegador lo permite
 * (`appearance: base-select`), también la lista abierta.
 */
export function SelectField({
  label,
  options,
  hint,
  error,
  className,
  ...selectProps
}: SelectFieldProps) {
  const id = useId();
  const inListBar = useInListBar();
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(' ') || undefined;
  return (
    <div className={[fieldStyles.field, className].filter(Boolean).join(' ')}>
      <label className={fieldStyles.label} htmlFor={id}>
        {label}
      </label>
      <div className={selectStyles.control}>
        <select
          id={id}
          className={`${fieldStyles.input} ${selectStyles.select}`}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy}
          title={inListBar ? label : undefined}
          {...selectProps}
        >
          {options.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
        <Icon name="chevronDown" className={selectStyles.chevron} />
      </div>
      {hint && (
        <p id={hintId} className={fieldStyles.hint}>
          {hint}
        </p>
      )}
      {error && (
        <p id={errorId} className={fieldStyles.error}>
          {error}
        </p>
      )}
    </div>
  );
}
