import { skipToken, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { useEffect, useMemo } from 'react';
import { useCurrentUser } from '../auth/authContext';
import { queryKeys } from './queryKeys';

export type DocumentKind = 'entries' | 'sales' | 'purchases';
type DocumentRef = { id: string; number: string | null };
type Recent = DocumentRef & { kind: DocumentKind };

function useRecentKey() {
  const { id, company } = useCurrentUser();
  return useMemo(
    () => [...queryKeys.company(company.id), 'recent', id, company.role] as const,
    [company.id, id, company.role],
  );
}

export function useRecentDocuments() {
  const queryKey = useRecentKey();
  const client = useQueryClient();
  const { data = [] } = useQuery<Recent[]>({ queryKey, queryFn: skipToken, gcTime: Infinity });
  return { documents: data, clear: () => client.setQueryData(queryKey, []) };
}

// Solo desde un detalle cargado. La caché se vacía al terminar la sesión.
export function useRememberDocument(kind: DocumentKind, document: DocumentRef | undefined) {
  const client = useQueryClient();
  const queryKey = useRecentKey();
  const id = document?.id;
  const number = document?.number;
  useEffect(() => {
    if (!id || number === undefined) return;
    client.setQueryData<Recent[]>(queryKey, (previous = []) => [
      { kind, id, number },
      ...previous.filter((item) => item.kind !== kind || item.id !== id).slice(0, 7),
    ]);
  }, [client, queryKey, kind, id, number]);
}

export function forgetDocument(
  client: QueryClient,
  company: string,
  kind: DocumentKind,
  id: string,
) {
  client.setQueriesData<Recent[]>(
    { queryKey: [...queryKeys.company(company), 'recent'] },
    (items) => items?.filter((item) => item.kind !== kind || item.id !== id),
  );
}
