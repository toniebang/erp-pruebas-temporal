import { serverFields, serverMessage } from '../i18n/serverMessages';
import type { TFunction } from 'i18next';
import {
  ContractError,
  isRecord,
  parseValidationErrors,
  type ValidationErrorParser,
  type ValidationErrors,
} from '../api/contract';
import { isApiError } from '../api/errors';

export interface DescribedError {
  /** Mensaje traducido según el tipo de error. */
  message: string;
  /** Motivos del servidor (sus textos están en español), traducidos cuando hay equivalencia. */
  serverMessages: string[];
  /** Errores por campo del formulario, si el servidor los da. */
  fields: ValidationErrors['fields'];
}

/**
 * Traduce un error de la API para la interfaz. Los motivos del servidor (reglas de
 * negocio como «La cuenta 41 tiene subcuentas activas…») se traducen después de clasificarlos: el backend
 * aún no envía códigos de error, solo el texto en español. `parse`: lector de errores de
 * la pantalla (p. ej. el de terceros, que lleva algunas reglas a su campo).
 */
export function describeApiError(
  error: unknown,
  t: TFunction,
  parse: ValidationErrorParser = parseValidationErrors,
): DescribedError {
  if (error instanceof ContractError) {
    return { message: t('errors.api.contract'), serverMessages: [], fields: {} };
  }
  if (!isApiError(error)) {
    return { message: t('errors.api.unexpected'), serverMessages: [], fields: {} };
  }
  if (error.kind === 'validation' && isRecord(error.body) && error.body['code'] === 'stale_total') {
    return { message: t('purchases.register.staleTotal'), serverMessages: [], fields: {} };
  }
  if (error.kind === 'conflict' && isRecord(error.body)) {
    const code = error.body['code'];
    if (code === 'invoice_locked') {
      const editor = error.body['editor'];
      const message =
        error.body['own'] === true
          ? t('invoiceEdit.own')
          : typeof editor === 'string' && editor
            ? t('invoiceEdit.busy', { editor })
            : t('invoiceEdit.other');
      return { message, serverMessages: [], fields: {} };
    }
    if (code === 'edit_lock_expired' || code === 'edit_lock_failed' || code === 'not_draft') {
      return {
        message: code === 'not_draft' ? t('invoiceEdit.closed') : t('invoiceEdit.lost'),
        serverMessages: [],
        fields: {},
      };
    }
  }
  const parsed = parse(error.body);
  const withBody = ['validation', 'forbidden', 'conflict', 'notFound'].includes(error.kind);
  const serverMessages = withBody ? parsed.general.map(serverMessage) : [];
  const fields = error.kind === 'validation' ? serverFields(parsed.fields) : {};
  switch (error.kind) {
    case 'network':
    case 'forbidden':
    case 'notFound':
    case 'conflict':
    case 'validation':
    case 'serverBusy':
    case 'rateLimited':
    case 'server':
    case 'sessionExpired':
      return { message: t(`errors.api.${error.kind}`), serverMessages, fields };
    default:
      return { message: t('errors.api.unexpected'), serverMessages, fields };
  }
}
