import { useTranslation } from 'react-i18next';
import { CODE_MAX_LENGTH, twoFactorErrorCode } from '../api/twoFactor';
import { Field } from '../components/Field';

export interface CodeFieldProps {
  value: string;
  onChange: (value: string) => void;
  /** Último error de la petición: el del código se muestra bajo el campo. */
  error: unknown;
  /** Se ha enviado sin escribir el código. */
  missing: boolean;
  /** Pide un código de recuperación en lugar del de la aplicación. */
  recovery?: boolean;
  hint?: string | undefined;
  autoFocus?: boolean;
}

/** Código de 6 cifras de la aplicación o código de recuperación. */
export function CodeField({
  value,
  onChange,
  error,
  missing,
  recovery = false,
  hint,
  autoFocus = false,
}: CodeFieldProps) {
  const { t } = useTranslation();
  const rejected = twoFactorErrorCode(error) === 'invalid_code';
  return (
    <Field
      label={t(recovery ? 'twoFactor.recoveryCode' : 'twoFactor.code')}
      name="code"
      type="text"
      inputMode={recovery ? 'text' : 'numeric'}
      autoComplete={recovery ? 'off' : 'one-time-code'}
      autoCapitalize={recovery ? 'characters' : 'none'}
      spellCheck={false}
      maxLength={CODE_MAX_LENGTH}
      placeholder={recovery ? 'XXXX-XXXX-XXXX-XXXX' : '000000'}
      hint={hint}
      autoFocus={autoFocus}
      value={value}
      onChange={(event) => onChange(event.target.value)}
      error={
        missing
          ? t('twoFactor.errors.codeRequired')
          : rejected
            ? t('twoFactor.errors.invalid_code')
            : null
      }
    />
  );
}
