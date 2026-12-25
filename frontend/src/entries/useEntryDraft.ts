import { type QueryClient, useQueryClient } from '@tanstack/react-query';
import { useCallback, useState } from 'react';
import type { ApiError } from '../api/errors';
import { queryKeys } from '../data/queryKeys';
import { emptyEntryForm, type EntryFormValues } from './entryForm';

/**
 * Claves `Idempotency-Key` ya usadas, por contenido enviado (JSON del cuerpo → clave),
 * como en el alta de terceros: si un envío se cortó (quizá se contabilizó) y se repite
 * con el mismo contenido, el servidor devuelve el asiento ya creado en vez de duplicarlo.
 */
export type IdempotencyMemory = Map<string, string>;

export interface EntryDraft {
  values: EntryFormValues;
  idempotencyKeys: IdempotencyMemory;
}

/**
 * Borrador del alta de asiento de la empresa: vive en la caché de datos de la sesión
 * (clave `['company', id, 'entry-draft']`), nunca en el disco. Sobrevive a cambiar de
 * pantalla y a un error de red; se borra al cerrar sesión y al recargar la página.
 * Persistirlo en el navegador es una propuesta pendiente del usuario.
 */
export function useEntryDraft(companyId: string, today: string) {
  const queryClient = useQueryClient();
  const key = queryKeys.entryDraft(companyId);
  const [draft] = useState<EntryDraft>(() => {
    // Sin recogida de basura: el borrador no tiene quien lo «observe» con useQuery.
    queryClient.setQueryDefaults(key, { gcTime: Infinity, staleTime: Infinity });
    const saved = queryClient.getQueryData<EntryDraft>(key);
    if (saved) return saved;
    const created: EntryDraft = { values: emptyEntryForm(today), idempotencyKeys: new Map() };
    queryClient.setQueryData(key, created);
    return created;
  });
  const [values, setValuesState] = useState(draft.values);

  const setValues = useCallback(
    (next: EntryFormValues) => {
      setValuesState(next);
      // Si la sesión ha terminado, la caché ya se vació: no se vuelve a escribir en ella.
      const draftKey = queryKeys.entryDraft(companyId);
      if (queryClient.getQueryData(draftKey) === undefined) return;
      queryClient.setQueryData<EntryDraft>(draftKey, {
        values: next,
        idempotencyKeys: draft.idempotencyKeys,
      });
    },
    [companyId, draft, queryClient],
  );

  /** Tras contabilizar o al vaciar: formulario nuevo (las claves usadas se conservan). */
  const reset = useCallback(
    (todayNow: string) => {
      setValues(emptyEntryForm(todayNow));
    },
    [setValues],
  );

  return { values, setValues, reset, idempotencyKeys: draft.idempotencyKeys };
}

/**
 * Tras contabilizar (lo llama la escritura, aunque la pantalla ya esté cerrada): el
 * borrador vuelve a estar vacío y se olvida la clave usada, para que otro asiento con el
 * mismo contenido sea otro asiento. Si no hay borrador (sesión terminada), no hace nada.
 */
export function clearPostedDraft(
  queryClient: QueryClient,
  companyId: string,
  idempotencyKey: string,
  today: string,
): void {
  const key = queryKeys.entryDraft(companyId);
  const draft = queryClient.getQueryData<EntryDraft>(key);
  if (!draft) return;
  for (const [body, used] of draft.idempotencyKeys) {
    if (used === idempotencyKey) draft.idempotencyKeys.delete(body);
  }
  queryClient.setQueryData<EntryDraft>(key, {
    values: emptyEntryForm(today),
    idempotencyKeys: draft.idempotencyKeys,
  });
}

/**
 * El servidor respondió y no contabilizó: la clave de ese contenido se olvida (un error
 * no gasta la clave en el servidor). Se conserva si no se sabe si se contabilizó: sin
 * respuesta (red), 409 (otra petición con la misma clave en curso), 429 (transitorio) o
 * 5xx.
 */
export function answeredWithoutPosting(error: ApiError): boolean {
  const { status } = error;
  return status !== null && status >= 400 && status < 500 && status !== 409 && status !== 429;
}
