/**
 * Control de concurrencia optimista de los borradores de venta y compra
 * (backend/apps/invoicing): cada factura lleva `version` (entero >= 1) y las acciones
 * sobre un borrador (editar, emitir, registrar y borrar) envían `expected_version`. Si no
 * coincide con la guardada, el servidor responde 409 con
 * `{ code: "version_conflict", field: "expected_version", current_version }`.
 */
import { ContractError, isRecord } from './contract';
import { type ApiError, isApiError } from './errors';

/** Límite del backend para `expected_version` (entero de 32 bits con signo). */
export const MAX_DOCUMENT_VERSION = 2 ** 31 - 1;

/** `VERSION_CONFLICT_CODE` del backend. */
export const VERSION_CONFLICT_CODE = 'version_conflict';

export function isDocumentVersion(value: unknown): value is number {
  return (
    typeof value === 'number' &&
    Number.isSafeInteger(value) &&
    value >= 1 &&
    value <= MAX_DOCUMENT_VERSION
  );
}

/** `version` de una factura: obligatoria, entera, entre 1 y 2^31-1. */
export function documentVersion(record: Record<string, unknown>, key = 'version'): number {
  const value = record[key];
  if (!isDocumentVersion(value)) {
    throw new ContractError(`Campo «${key}» no es una versión válida`);
  }
  return value;
}

/** Cuerpo de una acción sobre un borrador: `expected_version` y el resto de campos. */
export function withExpectedVersion(
  expectedVersion: number,
  body: Record<string, unknown> = {},
): Record<string, unknown> {
  if (!isDocumentVersion(expectedVersion)) throw new Error('Versión esperada no válida');
  return { ...body, expected_version: expectedVersion };
}

/** ¿Es el 409 de versión (otra persona cambió el borrador)? Otros 409 no lo son. */
export function isVersionConflict(error: unknown): error is ApiError {
  return (
    isApiError(error) &&
    error.status === 409 &&
    isRecord(error.body) &&
    error.body['code'] === VERSION_CONFLICT_CODE
  );
}

/** La versión guardada que da el 409, si es válida (solo informativa). */
export function conflictCurrentVersion(error: unknown): number | null {
  if (!isVersionConflict(error) || !isRecord(error.body)) return null;
  const value = error.body['current_version'];
  return isDocumentVersion(value) ? value : null;
}
