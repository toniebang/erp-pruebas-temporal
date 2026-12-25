import { fileURLToPath } from 'node:url';
import { searchForWorkspaceRoot } from 'vite';
import { defineConfig, mergeConfig } from 'vitest/config';
import viteConfig from './vite.config.ts';

const frontendDir = fileURLToPath(new URL('.', import.meta.url));
// Las pruebas de paridad leen archivos del backend (`../../../backend/apps/…?raw`). Solo
// en Vitest y solo `backend/apps` (nunca `backend/.env` ni el resto del repositorio): el
// servidor de desarrollo (vite.config.ts) sigue sirviendo únicamente `frontend/`.
const backendAppsDir = fileURLToPath(new URL('../backend/apps', import.meta.url));

export default defineConfig((env) =>
  mergeConfig(viteConfig(env), {
    server: {
      fs: {
        allow: [searchForWorkspaceRoot(frontendDir), backendAppsDir],
      },
    },
    test: {
      environment: 'jsdom',
      globals: true,
      setupFiles: ['./src/test/setup.ts'],
      include: ['src/**/*.test.{ts,tsx}'],
      restoreMocks: true,
      // Las pantallas completas de jsdom compiten por CPU y memoria en equipos pequeños.
      maxWorkers: 2,
      // Por encima de la espera de Testing Library (setup.ts): si un findBy agota sus 5 s,
      // se ve su mensaje («Unable to find…») y no un tiempo de prueba agotado.
      testTimeout: 15_000,
    },
  }),
);
