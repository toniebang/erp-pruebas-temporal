import { useTranslation } from 'react-i18next';
import type { ValidationErrorParser } from '../api/contract';
import { describeApiError } from '../data/apiErrorMessage';
import { Button } from './Button';
import { Notice } from './Notice';
import styles from './ApiErrorNotice.module.css';

export interface ApiErrorNoticeProps {
  error: unknown;
  /** Frase que dice qué ha fallado («No se ha podido cargar el plan de cuentas.»). */
  title?: string | undefined;
  /** Si se da, muestra «Reintentar». */
  onRetry?: (() => void) | undefined;
  /** Oculta los errores de campo (ya se muestran bajo cada campo). */
  omitFieldErrors?: boolean;
  /** Lector de errores de la pantalla (los mensajes que van a un campo no se repiten aquí). */
  parseErrors?: ValidationErrorParser | undefined;
}

/** Error de la API: qué ha pasado, el motivo del servidor y, si cabe, «Reintentar». */
export function ApiErrorNotice({
  error,
  title,
  onRetry,
  omitFieldErrors = true,
  parseErrors,
}: ApiErrorNoticeProps) {
  const { t } = useTranslation();
  const described = describeApiError(error, t, parseErrors);
  const fieldMessages = omitFieldErrors ? [] : Object.values(described.fields);
  return (
    <Notice variant="error">
      <div className={styles.body}>
        {title && <p className={styles.title}>{title}</p>}
        <p>{described.message}</p>
        {[...described.serverMessages, ...fieldMessages].map((message) => (
          <p key={message}>{t('errors.serverSays', { message })}</p>
        ))}
        {onRetry && (
          <div>
            <Button onClick={onRetry}>{t('errors.retry')}</Button>
          </div>
        )}
      </div>
    </Notice>
  );
}
