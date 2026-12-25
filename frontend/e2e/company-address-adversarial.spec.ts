import { expect, test } from '@playwright/test';

import { ROOT_ORIGIN } from './fakeSession';

/**
 * «Tu empresa» (D-115) en un navegador real, sin backend: entradas hostiles, direcciones
 * que no son de una empresa y el límite de longitud del campo.
 */
function trackApi(page: import('@playwright/test').Page): string[] {
  const calls: string[] = [];
  page.on('request', (request) => {
    if (new URL(request.url()).pathname.startsWith('/api/')) calls.push(request.url());
  });
  return calls;
}

for (const value of [
  'javascript:alert(1)',
  '//evil.com',
  'https://evil.com/.localhost',
  'acme.localhost@evil.com',
]) {
  test(`«${value}»: no sale de la página ni hace peticiones a la API`, async ({ page }) => {
    const apiCalls = trackApi(page);
    await page.goto(ROOT_ORIGIN);
    await page.getByLabel('Dirección de tu empresa').fill(value);
    await page.getByRole('button', { name: 'Ir a mi empresa' }).click();
    await expect(page.getByLabel('Dirección de tu empresa')).toHaveAttribute(
      'aria-invalid',
      'true',
    );
    expect(new URL(page.url()).origin).toBe(ROOT_ORIGIN);
    expect(apiCalls).toEqual([]);
  });
}

for (const host of ['www.localhost', 'api.localhost', 'a.b.localhost']) {
  test(`${host}: solo «Tu empresa», sin inicio de sesión ni API`, async ({ page }) => {
    const apiCalls = trackApi(page);
    await page.goto(`http://${host}:5173/parties`);
    await expect(page.getByRole('heading', { level: 1, name: 'Tu empresa' })).toBeVisible();
    await expect(page.getByLabel('Contraseña')).toHaveCount(0);
    expect(apiCalls).toEqual([]);
  });
}

// Corregido (antes DEFECTO BAJA, `test.fail()`): el maxLength del campo cortaba lo pegado
// antes de quitar los espacios («85 espacios + acmecorp» → acme.localhost). Ya no hay
// maxLength; la longitud se valida al enviar.
test('el límite de longitud no convierte lo pegado en otra empresa', async ({ page }) => {
  await page.route('http://acme.localhost:5173/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/html', body: '<h1>acme</h1>' }),
  );
  await page.route('http://acmecorp.localhost:5173/**', (route) =>
    route.fulfill({ status: 200, contentType: 'text/html', body: '<h1>acmecorp</h1>' }),
  );
  await page.goto(ROOT_ORIGIN);
  const field = page.getByLabel('Dirección de tu empresa');
  await field.focus();
  await page.keyboard.insertText(`${' '.repeat(85)}acmecorp`);
  await page.getByRole('button', { name: 'Ir a mi empresa' }).click();
  await page.waitForTimeout(500);
  expect(page.url()).not.toBe('http://acme.localhost:5173/');
});
