import { useState } from 'react';
import { Field } from '../components/Field';
import { displayAmount, toStoredAmount } from '../format/amountInput';

export interface AmountFieldProps {
  label: string;
  /** Lo guardado en el borrador: valor canónico («1500») o lo escrito si no se lee. */
  value: string;
  locale: string;
  decimals: number;
  /** Moneda de la empresa: lo guardado se muestra con sus decimales («1.500,00»). */
  currency: string;
  error?: string | undefined;
  invalid?: boolean;
  /** Etiqueta visible (fuera de una tabla de líneas). Por defecto, oculta. */
  hideLabel?: boolean;
  hint?: string | undefined;
  onChange: (stored: string) => void;
}

/**
 * Importe de una línea. Mientras se escribe se ve lo escrito; el borrador guarda en
 * cada cambio el valor canónico (si se puede leer), y fuera del campo se ve ese valor
 * con el formato del idioma actual. Así cambiar de idioma cambia cómo se ve, nunca el
 * valor que se envía.
 */
export function AmountField({
  label,
  value,
  locale,
  decimals,
  currency,
  error,
  invalid,
  hideLabel = true,
  hint,
  onChange,
}: AmountFieldProps) {
  const [editing, setEditing] = useState<string | null>(null);
  const shown = editing ?? displayAmount(value, locale, decimals, currency);
  return (
    <Field
      label={label}
      hideLabel={hideLabel}
      hint={hint}
      inputMode={decimals === 0 ? 'numeric' : 'decimal'}
      autoComplete="off"
      value={shown}
      error={error}
      aria-invalid={invalid ? true : undefined}
      onFocus={() => setEditing(displayAmount(value, locale, decimals, currency))}
      onChange={(event) => {
        setEditing(event.target.value);
        onChange(toStoredAmount(event.target.value, locale, decimals));
      }}
      onBlur={() => setEditing(null)}
    />
  );
}
