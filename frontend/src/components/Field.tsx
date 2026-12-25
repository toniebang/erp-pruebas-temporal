import { type InputHTMLAttributes, type ReactNode, type Ref, useId } from 'react';
import styles from './Field.module.css';

export interface FieldProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'id'> {
  label: string;
  /** Error de validación: qué falla y cómo arreglarlo. */
  error?: string | null | undefined;
  hint?: string | undefined;
  /** Texto fijo que se ve a la derecha del campo (p. ej. el dominio de una dirección). */
  suffix?: string | undefined;
  /** Botón dentro del campo, a la derecha (p. ej. mostrar u ocultar la contraseña). */
  adornment?: ReactNode;
  /**
   * Etiqueta solo para lectores de pantalla. Únicamente en celdas de una tabla de líneas,
   * donde la cabecera de la columna hace de etiqueta visible.
   */
  hideLabel?: boolean;
  id?: string;
  ref?: Ref<HTMLInputElement>;
}

/** Campo de texto con etiqueta visible encima y error debajo (docs/diseno.md). */
export function Field({
  label,
  error,
  hint,
  suffix,
  adornment,
  hideLabel = false,
  id,
  className,
  ref,
  ...inputProps
}: FieldProps) {
  const generatedId = useId();
  const inputId = id ?? generatedId;
  const hintId = hint ? `${inputId}-hint` : undefined;
  const errorId = error ? `${inputId}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(' ') || undefined;

  return (
    <div className={[styles.field, className].filter(Boolean).join(' ')}>
      <label className={hideLabel ? 'visually-hidden' : styles.label} htmlFor={inputId}>
        {label}
      </label>
      {adornment !== undefined ? (
        <div className={styles.withAdornment}>
          <input
            ref={ref}
            id={inputId}
            className={styles.input}
            aria-invalid={error ? true : undefined}
            aria-describedby={describedBy}
            {...inputProps}
          />
          {adornment}
        </div>
      ) : suffix === undefined ? (
        <input
          ref={ref}
          id={inputId}
          className={styles.input}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy}
          {...inputProps}
        />
      ) : (
        <div className={styles.withSuffix}>
          <input
            ref={ref}
            id={inputId}
            className={styles.input}
            aria-invalid={error ? true : undefined}
            aria-describedby={describedBy}
            {...inputProps}
          />
          <span className={styles.suffix}>{suffix}</span>
        </div>
      )}
      {hint && (
        <p id={hintId} className={styles.hint}>
          {hint}
        </p>
      )}
      {error && (
        <p id={errorId} className={styles.error}>
          {error}
        </p>
      )}
    </div>
  );
}
