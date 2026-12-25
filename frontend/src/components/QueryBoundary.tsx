import type { UseQueryResult } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { isApiError } from '../api/errors';
import { isTransientError, MAX_SHOWN_RETRY_WAIT_SECONDS } from '../data/queryClient';
import { useOnline } from '../data/useOnline';
import { ApiErrorNotice } from './ApiErrorNotice';
import { BalanceLoader } from './BalanceLoader';
import { Button } from './Button';
import { Notice } from './Notice';

export interface QueryBoundaryProps<T> {
  query: UseQueryResult<T>;
  /** «Cargando el plan de cuentas…» */
  loadingText: string;
  /** «No se ha podido cargar el plan de cuentas.» */
  errorTitle: string;
  children: (data: T) => ReactNode;
}

/** Aviso de un 429: cuánto esperar, si el servidor lo dice (`Retry-After`). */
function useRateLimitText(error: unknown): string | null {
  const { t } = useTranslation();
  if (!isApiError(error) || error.kind !== 'rateLimited') return null;
  if (error.retryAfterSeconds === null) return t('data.rateLimitedNoTime');
  if (error.retryAfterSeconds > MAX_SHOWN_RETRY_WAIT_SECONDS) return t('data.rateLimitedLater');
  return t('data.rateLimited', { count: Math.max(1, error.retryAfterSeconds) });
}

/**
 * Estados de una consulta: cargando, sin conexión, error (con «Reintentar», salvo un 400,
 * que se repetiría igual) y datos.
 * Si una actualización falla por un fallo transitorio (sin conexión, servidor ocupado,
 * 5xx, demasiadas peticiones) y hay datos anteriores de la misma empresa, se siguen
 * mostrando con un aviso. Con cualquier otro error (403 por haber perdido el acceso,
 * 404…) los datos anteriores ya no se muestran: solo el error.
 */
export function QueryBoundary<T>({
  query,
  loadingText,
  errorTitle,
  children,
}: QueryBoundaryProps<T>) {
  const { t } = useTranslation();
  const online = useOnline();
  const retry = () => void query.refetch();
  // Mientras se reintenta solo, el último fallo está en `failureReason` (aún no es error).
  const problem: unknown = query.error ?? query.failureReason;
  const rateLimitText = useRateLimitText(problem);

  const { data } = query;
  if (data !== undefined && (!query.isError || isTransientError(query.error))) {
    return (
      <>
        {!online && <Notice>{t('data.offline')}</Notice>}
        {online && rateLimitText !== null && (
          <Notice variant="warning">
            {rateLimitText} <Button onClick={retry}>{t('errors.retry')}</Button>
          </Notice>
        )}
        {online && rateLimitText === null && query.isError && (
          <Notice variant="warning">
            {t('data.refreshFailed')} <Button onClick={retry}>{t('errors.retry')}</Button>
          </Notice>
        )}
        {children(data)}
      </>
    );
  }
  if (!online || query.fetchStatus === 'paused') return <Notice>{t('data.offline')}</Notice>;
  if (query.isError) {
    // Un 400 (petición no válida) se repetiría igual: se explica el motivo, sin «Reintentar».
    const repeatable = !isApiError(query.error) || query.error.kind !== 'validation';
    return (
      <ApiErrorNotice
        error={query.error}
        title={errorTitle}
        onRetry={repeatable ? retry : undefined}
      />
    );
  }
  return (
    <BalanceLoader>
      {loadingText}
      {rateLimitText !== null && ` ${t('data.rateLimitedRetrying')}`}
    </BalanceLoader>
  );
}
