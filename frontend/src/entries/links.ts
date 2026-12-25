/** Rutas de las pantallas de asientos. */
export const ENTRIES_PATH = '/entries';
export const NEW_ENTRY_PATH = '/entries/new';

export function entryPath(entryId: string): string {
  return `${ENTRIES_PATH}/${encodeURIComponent(entryId)}`;
}

/** Estado de la navegación al detalle tras contabilizar («Asiento … contabilizado»). */
export interface EntryNavigationState {
  postedNumber?: string;
}

export function postedNumberOf(state: unknown): string | null {
  if (typeof state !== 'object' || state === null) return null;
  const value = (state as EntryNavigationState).postedNumber;
  return typeof value === 'string' ? value : null;
}
