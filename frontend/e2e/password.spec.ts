import { expect, type Page, test } from '@playwright/test';
import { mockSession } from './fakeSession';

/** Foto para revisar el diseño, solo si se pide con E2E_SHOTS=<carpeta>. */
async function shot(page: Page, name: string) {
  const folder = process.env['E2E_SHOTS'];
  if (folder) await page.screenshot({ path: `${folder}/${name}.png`, fullPage: true });
}

async function fitsPhone(page: Page, name: string) {
  await page.setViewportSize({ width: 360, height: 740 });
  const overflow = await page.evaluate<number>(
    'document.documentElement.scrollWidth - document.documentElement.clientWidth',
  );
  expect(overflow).toBeLessThanOrEqual(0);
  await shot(page, `${name}-movil`);
  await page.setViewportSize({ width: 1280, height: 720 });
}

test.beforeEach(async ({ page }) => {
  await page.route(/^https?:\/\/[^/]+\/api\//, (route) =>
    route.fulfill({ status: 503, json: { detail: 'x' } }),
  );
  await mockSession(page);
});

test('recuperar la contraseña: pedir el enlace y crear la nueva', async ({ page }) => {
  await page.route('**/api/auth/refresh/', (route) =>
    route.fulfill({ status: 401, json: { detail: 'x', code: 'token_not_valid' } }),
  );
  await page.route('**/api/auth/password/forgot/', (route) => route.fulfill({ status: 202 }));
  await page.route('**/api/auth/password/reset/', (route) => route.fulfill({ status: 204 }));
  await page.goto('/login');
  await page.getByLabel('Correo electrónico').fill('e2e@example.com');
  await shot(page, 'acceso');
  await fitsPhone(page, 'acceso');
  await page.getByRole('link', { name: '¿Olvidaste tu contraseña?' }).click();
  await shot(page, 'olvidada');
  await fitsPhone(page, 'olvidada');
  await page.getByRole('button', { name: 'Enviar enlace' }).click();
  await expect(page.getByRole('heading', { name: 'Revisa tu correo' })).toBeVisible();
  await shot(page, 'enviado');

  await page.goto('/nueva-contrasena#token=eyJtIjoxfQ:1vXyZ0:Abc_def-123456789');
  await expect(page.getByLabel('Contraseña nueva', { exact: true })).toBeFocused();
  await expect(page).toHaveURL(/\/nueva-contrasena$/);
  await fitsPhone(page, 'nueva');
  await page.getByLabel('Contraseña nueva', { exact: true }).fill('Otra-contraseña-456');
  await page.getByLabel('Repite la contraseña nueva').fill('Otra-contraseña-456');
  await shot(page, 'nueva');
  await page.getByRole('button', { name: 'Guardar contraseña' }).click();
  await expect(page.getByRole('heading', { name: 'Contraseña cambiada' })).toBeVisible();
  await shot(page, 'cambiada');
  await page.goto('/nueva-contrasena');
  await expect(page.getByText('El enlace ya no vale')).toBeVisible();
  await shot(page, 'caducado');
});

test('cambiar la contraseña desde el perfil', async ({ page }) => {
  await page.route('**/api/auth/password/change/', (route) =>
    route.fulfill({ status: 200, json: { access: 'e2e-access' } }),
  );
  await page.goto('/');
  await page.getByRole('button', { name: 'Ajustes' }).click();
  await shot(page, 'menu');
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: /^Tu perfil/ }).click();
  await shot(page, 'perfil');
  await fitsPhone(page, 'perfil');
  await page.getByRole('button', { name: 'Cambiar contraseña' }).click();
  await expect(page.getByLabel('Contraseña actual')).toBeFocused();
  await shot(page, 'cambiar');
  await fitsPhone(page, 'cambiar');
  await page.getByLabel('Contraseña actual').fill('la-de-antes');
  await page.getByLabel('Contraseña nueva', { exact: true }).fill('Otra-contraseña-456');
  await page.getByLabel('Repite la contraseña nueva').fill('Otra-contraseña-456');
  await page.getByRole('button', { name: 'Guardar contraseña' }).click();
  await expect(page.getByText(/Contraseña cambiada/)).toBeVisible();
  await shot(page, 'cambiar-hecho');
});
