import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useState } from 'react';
import { queryKeys } from '../data/queryKeys';
import { emptySalesForm, type SalesFormValues } from './salesForm';

/**
 * Claves `Idempotency-Key` ya usadas, por contenido enviado (JSON del cuerpo → clave):
 * si un envío se cortó (quizá se creó el borrador) y se repite con el mismo contenido, el
 * servidor devuelve el borrador ya creado en vez de crear otro.
 */
export type IdempotencyMemory = Map<string, string>;

export interface SalesNewDraft {
  values: SalesFormValues;
  /** Se ha escrito algo desde que se abrió el alta (para avisar al volver). */
  touched: boolean;
  idempotencyKeys: IdempotencyMemory;
}

/**
 * Lo escrito en el alta de una factura de venta que aún no se ha guardado: vive en la
 * caché de la sesión (`queryKeys.salesNewDraft`), nunca en el disco, como el borrador
 * del alta de asientos. Sobrevive a salir de la pantalla, a un error de red y a un
 * reintento; se borra al guardar, al vaciarlo, al cerrar sesión y al recargar la página.
 */
export function useSalesNewDraft(companyId: string) {
  const queryClient = useQueryClient();
  const key = queryKeys.salesNewDraft(companyId);
  const [draft] = useState<SalesNewDraft & { restored: boolean }>(() => {
    // Sin recogida de basura: el borrador no tiene quien lo «observe» con useQuery.
    queryClient.setQueryDefaults(key, { gcTime: Infinity, staleTime: Infinity });
    const saved = queryClient.getQueryData<SalesNewDraft>(key);
    if (saved) return { ...saved, restored: saved.touched };
    const created: SalesNewDraft = {
      values: emptySalesForm(),
      touched: false,
      idempotencyKeys: new Map(),
    };
    queryClient.setQueryData(key, created);
    return { ...created, restored: false };
  });
  const [values, setValuesState] = useState(draft.values);

  const write = useCallback(
    (next: SalesFormValues, touched: boolean) => {
      setValuesState(next);
      // Si la sesión ha terminado, la caché ya se vació: no se vuelve a escribir en ella.
      const draftKey = queryKeys.salesNewDraft(companyId);
      if (queryClient.getQueryData(draftKey) === undefined) return;
      queryClient.setQueryData<SalesNewDraft>(draftKey, {
        values: next,
        touched,
        idempotencyKeys: draft.idempotencyKeys,
      });
    },
    [companyId, draft, queryClient],
  );

  const setValues = useCallback((next: SalesFormValues) => write(next, true), [write]);

  /** Tras guardar o al vaciar: formulario nuevo (las claves usadas se conservan). */
  const reset = useCallback(() => write(emptySalesForm(), false), [write]);

  return {
    values,
    setValues,
    reset,
    /** Al abrir el alta había algo escrito antes en esta sesión. */
    restored: draft.restored,
    idempotencyKeys: draft.idempotencyKeys,
  };
}
