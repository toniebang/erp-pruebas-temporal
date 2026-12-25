import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

// Backend Django en desarrollo. El frontend y la API comparten origen gracias al proxy:
// sin CORS y con la cookie del refresh (SameSite=Strict, Path=/).
const BACKEND_URL = process.env['OHADAERP_BACKEND_URL'] ?? 'http://localhost:8000';

// Dominio base de las empresas (D-111): cada una entra por <subdominio>.<dominio base>
// (en desarrollo, empresa-demo.localhost:5173). Debe coincidir con TENANT_BASE_DOMAIN del
// backend. Misma regla que el backend (tenant_base_domain); si no es válido, no arranca.
// Se lee como Vite lee las variables VITE_* (entorno y archivos .env del modo).
const LABEL = '[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?';
const BASE_DOMAIN = new RegExp(`^${LABEL}(?:\\.${LABEL})*$`);

/** Dominios que solo resuelven en la máquina local o en pruebas. */
function isLocalDomain(domain: string): boolean {
  return (
    domain === 'localhost' ||
    domain.endsWith('.localhost') ||
    domain === 'test' ||
    domain.endsWith('.test')
  );
}

function tenantBaseDomain(command: 'build' | 'serve', mode: string): string {
  const configured = loadEnv(mode, process.cwd(), 'VITE_')['VITE_TENANT_BASE_DOMAIN'];
  if (configured === undefined || configured === '') {
    // Un build de producción con «localhost» llevaría a los usuarios a una dirección que
    // no existe: sin la variable, no se compila.
    if (command === 'build' && mode === 'production') {
      throw new Error(
        'VITE_TENANT_BASE_DOMAIN es obligatoria en un build de producción (el dominio base ' +
          'real, p. ej. VITE_TENANT_BASE_DOMAIN=ohadaerp.com npm run build). ' +
          'Ver frontend/deploy/subdominios.md.',
      );
    }
    return 'localhost';
  }
  if (configured.length > 200 || !BASE_DOMAIN.test(configured)) {
    throw new Error(`VITE_TENANT_BASE_DOMAIN no es un dominio válido: ${configured}`);
  }
  return configured;
}

export default defineConfig(({ command, mode }) => {
  const TENANT_BASE_DOMAIN = tenantBaseDomain(command, mode);
  if (command === 'serve' && !isLocalDomain(TENANT_BASE_DOMAIN)) {
    console.warn(
      [
        '',
        '!'.repeat(78),
        `!! ATENCIÓN: servidor de desarrollo con VITE_TENANT_BASE_DOMAIN=${TENANT_BASE_DOMAIN}`,
        '!! No es localhost, *.localhost ni *.test: Vite aceptará peticiones con ese Host',
        '!! y las reenviará al backend. Para desarrollar, quita la variable (localhost).',
        '!'.repeat(78),
        '',
      ].join('\n'),
    );
  }
  return {
    plugins: [react()],
    server: {
      port: 5173,
      strictPort: true,
      // El dominio raíz y los subdominios de empresa (`.localhost` admite ambos). Vite
      // rechaza cualquier otro Host (protección frente a DNS rebinding).
      allowedHosts: [`.${TENANT_BASE_DOMAIN}`],
      proxy: {
        '/api': {
          target: BACKEND_URL,
          // Se conserva el Host del navegador (empresa-demo.localhost:5173): de él saca el
          // backend la empresa y el origen propio con el que compara `Origin` en login,
          // refresh y logout. Con `changeOrigin: true` llegaría `localhost:8000`: ninguna
          // empresa y el Origin del navegador rechazado.
          changeOrigin: false,
        },
      },
    },
  };
});
