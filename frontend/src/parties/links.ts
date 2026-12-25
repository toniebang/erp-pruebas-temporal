/** Rutas de la pantalla de terceros. */
export const PARTIES_PATH = '/parties';

export function partyPath(partyId: string): string {
  return `${PARTIES_PATH}/${encodeURIComponent(partyId)}`;
}
