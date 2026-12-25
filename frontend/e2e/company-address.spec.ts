import { expect, test } from '@playwright/test';

import { ROOT_ORIGIN } from './fakeSession';

/**
 * Dominio raíz (D-115): sin backend. Solo existe la página «Tu empresa»; no hay inicio
 * de sesión ni peticiones a la API, y el envío lleva al subdominio con el mismo esquema
 * y puerto.
 */
test('el dominio raíz muestra «Tu empresa» y no el inicio de sesión', async ({ page }) => {
  const apiCalls: string[] = [];
  page.on('request', (request) => {
    if (new URL(request.url()).pathname.startsWith('/api/')) apiCalls.push(request.url());
  });

  await page.goto(`${ROOT_ORIGIN}/login`);
  await expect(page.getByRole('heading', { level: 1, name: 'Tu empresa' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Acceder' })).toHaveCount(0);
  await expect(page.getByLabel('Contraseña')).toHaveCount(0);
  expect(apiCalls).toEqual([]);
});

test('rechaza un nombre reservado y lleva al subdominio en minúsculas', async ({ page }) => {
  await page.route('http://empresa-demo.localhost:5173/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/html', body: '<h1>Destino</h1>' }),
  );
  await page.goto(ROOT_ORIGIN);
  const field = page.getByLabel('Dirección de tu empresa');

  await field.fill('www');
  await page.getByRole('button', { name: 'Ir a mi empresa' }).click();
  await expect(page.getByText(/no es la dirección de ninguna empresa/)).toBeVisible();
  await expect(field).toBeFocused();

  await field.fill('Empresa-Demo');
  await page.getByRole('button', { name: 'Ir a mi empresa' }).click();
  await expect(page).toHaveURL('http://empresa-demo.localhost:5173/');
});
