/**
 * Ayudas comunes de ventas y compras para el control de concurrencia optimista de los
 * borradores (`api/documentVersion.ts`).
 */
import { useRef } from 'react';
import { isVersionConflict } from '../api/documentVersion';
import type { ApiError } from '../api/errors';
import { answeredWithoutPosting } from '../entries/useEntryDraft';
import { newIdempotencyKey } from '../parties/partyForm';

/**
 * El servidor respondió sin escribir. Como `answeredWithoutPosting`, más el 409 de
 * versión: con esa respuesta seguro que no se aplicó nada (los otros 409, como una
 * petición con la misma clave en curso, siguen sin respuesta clara).
 */
export function answeredWithoutWriting(error: ApiError): boolean {
  return answeredWithoutPosting(error) || isVersionConflict(error);
}

/**
 * `Idempotency-Key` ligada al cuerpo exacto que se envía (con su `expected_version`): un
 * reintento con el mismo cuerpo reutiliza la clave; otro cuerpo (otra versión) estrena
 * clave. `forget` tras una respuesta clara sin escribir: la próxima vez, otra clave.
 */
export function useBodyBoundIdempotencyKey() {
  const bound = useRef<{ body: string; key: string } | null>(null);
  return {
    keyFor(body: Record<string, unknown>): string {
      const text = JSON.stringify(body);
      if (bound.current?.body !== text) bound.current = { body: text, key: newIdempotencyKey() };
      return bound.current.key;
    },
    forget() {
      bound.current = null;
    },
  };
}
