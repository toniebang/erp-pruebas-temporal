import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isApiError } from '../api/errors';
import { passwordErrorCode } from '../api/password';
import { fieldMessages, PASSWORD_MIN_LENGTH } from '../api/usersContract';
import { charCount } from '../format/unicodeText';
import { serverMessage } from '../i18n/serverMessages';

/** Contraseña nueva escrita dos veces: valores, comprobaciones y motivos del servidor. */
export function useNewPassword() {
  const { t } = useTranslation();
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [errors, setErrors] = useState<{ password?: string; confirm?: string }>({});
  const passwordRef = useRef<HTMLInputElement>(null);
  const confirmRef = useRef<HTMLInputElement>(null);

  /** Comprueba lo escrito. Con `focus`, lleva el foco al primer campo con error. */
  const validate = (focus = true): boolean => {
    const found: typeof errors = {};
    if (password === '') {
      found.password = t('password.errors.required');
    } else if (charCount(password) < PASSWORD_MIN_LENGTH) {
      found.password = t('invitation.errors.passwordShort', { count: PASSWORD_MIN_LENGTH });
    } else if (confirm !== password) {
      found.confirm = t('invitation.errors.passwordMismatch');
    }
    setErrors(found);
    if (focus && found.password) passwordRef.current?.focus();
    else if (focus && found.confirm) confirmRef.current?.focus();
    return Object.keys(found).length === 0;
  };

  /** Si el servidor rechaza la contraseña nueva, lo explica en su campo y devuelve true. */
  const reject = (error: unknown): boolean => {
    let message: string | null = null;
    if (passwordErrorCode(error) === 'same_password') {
      message = t('password.errors.same');
    } else if (isApiError(error) && error.kind === 'validation') {
      const reasons = fieldMessages(error.body, 'password');
      if (reasons.length > 0) {
        message = [
          t('invitation.errors.passwordRejected', { count: PASSWORD_MIN_LENGTH }),
          ...reasons.map(serverMessage),
        ].join(' ');
      }
    }
    if (message === null) return false;
    setErrors({ password: message });
    passwordRef.current?.focus();
    return true;
  };

  return {
    password,
    setPassword,
    confirm,
    setConfirm,
    errors,
    passwordRef,
    confirmRef,
    validate,
    reject,
  };
}

export type NewPassword = ReturnType<typeof useNewPassword>;
