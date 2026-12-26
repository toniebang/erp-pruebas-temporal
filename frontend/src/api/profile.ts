/**
 * Perfil propio (backend/apps/core/profile.py, D-293).
 *   PATCH me/name/ { full_name } → { full_name }: siempre el del usuario de la sesión.
 */
import type { ApiClient } from './client';
import { apiConfig } from './config';

export async function changeName(client: ApiClient, fullName: string): Promise<void> {
  await client.request(apiConfig.endpoints.meName, {
    method: 'PATCH',
    body: { full_name: fullName },
  });
}
