/**
 * Control de concurrencia optimista de los fakes de venta y compra, como
 * backend/apps/invoicing: primero el serializador valida la forma de `expected_version`
 * (entero de JSON entre 1 y 2^31-1; si falta donde es obligatoria, 400 con
 * `error_codes.expected_version = ["required"]`) y después el servicio, ya comprobado que
 * es un borrador, la compara (`check_version`): si no coincide, 409 `version_conflict` con
 * `current_version`.
 */
import { json } from './fakeApi';

export const MAX_VERSION = 2 ** 31 - 1;
export const REQUIRED_MESSAGE = 'Este campo es obligatorio.';
export const VERSION_CONFLICT_MESSAGE =
  'La factura ha cambiado desde que la abriste (otra persona la ha modificado). ' +
  'Vuelve a cargarla, revisa los cambios e inténtalo de nuevo.';

/**
 * Saca `expected_version` de `body` y valida su forma. `error`: el 400, si lo hay;
 * `expected`: la versión (null si no vino).
 */
export function takeExpectedVersion(
  body: Record<string, unknown>,
  { required }: { required: boolean },
): { error: Response | null; expected: number | null } {
  const has = 'expected_version' in body;
  const value = body['expected_version'];
  delete body['expected_version'];
  if (!has) {
    if (!required) return { error: null, expected: null };
    return {
      error: json(
        {
          expected_version: [REQUIRED_MESSAGE],
          error_codes: { expected_version: ['required'] },
        },
        400,
      ),
      expected: null,
    };
  }
  if (typeof value !== 'number' || !Number.isInteger(value) || value < 1 || value > MAX_VERSION) {
    return {
      error: json(
        {
          expected_version: ['Introduzca un número entero válido.'],
          error_codes: { expected_version: ['invalid'] },
        },
        400,
      ),
      expected: null,
    };
  }
  return { error: null, expected: value };
}

/** `check_version`: 409 si `expected` (no null) no es la versión guardada. */
export function versionConflict(expected: number | null, current: number): Response | null {
  if (expected === null || expected === current) return null;
  return json(
    {
      detail: VERSION_CONFLICT_MESSAGE,
      code: 'version_conflict',
      field: 'expected_version',
      current_version: current,
    },
    409,
  );
}
