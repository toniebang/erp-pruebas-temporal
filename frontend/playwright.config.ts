import { defineConfig, devices } from '@playwright/test';

/**
 * Pruebas de extremo a extremo. Levantan el servidor de desarrollo de Vite.
 * Las que necesitan sesión se saltan si no está el backend en :8000 o faltan
 * E2E_EMAIL / E2E_PASSWORD (ver e2e/smoke.spec.ts).
 *
 * La empresa sale del subdominio (D-111): las pruebas abren `empresa-demo.localhost`,
 * que Chromium y Firefox resuelven a 127.0.0.1 sin tocar el archivo hosts. El dominio
 * raíz (`localhost:5173`) solo muestra la página «Tu empresa» (e2e/company-address.spec.ts).
 */
export default defineConfig({
  testDir: './e2e',
  timeout: 30_000,
  use: {
    baseURL: 'http://empresa-demo.localhost:5173',
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] } },
    { name: 'firefox', use: { ...devices['Desktop Firefox'] } },
  ],
  webServer: {
    command: 'npm run dev',
    url: 'http://localhost:5173',
    reuseExistingServer: true,
    timeout: 60_000,
  },
});
