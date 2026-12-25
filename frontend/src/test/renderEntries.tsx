import { type EntriesWorld, worldRoutes } from './entryFixtures';
import { json, meFor, type RecordedRequest, type TestCompanyId } from './fakeApi';
import { renderApp } from './renderApp';

export type ExtraRoutes = Record<string, (r: RecordedRequest) => Response | Promise<Response>>;

/**
 * Aplicación con los falsos de asientos, abierta en `path` en la dirección de la empresa
 * `company`: Alfa (1) admin (XAF), Beta (2) lectora (EUR), Gamma (3) contadora (XAF).
 */
export function renderEntries(
  world: EntriesWorld,
  path: string,
  company: TestCompanyId = '1',
  extra: ExtraRoutes = {},
) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor(company)),
      ...worldRoutes(world),
      ...extra,
    },
    path,
    { company },
  );
}

export const callsTo = (requests: RecordedRequest[], path: string, method = 'GET') =>
  requests.filter((r) => r.method === method && r.url.split('?')[0] === `/api${path}`);
