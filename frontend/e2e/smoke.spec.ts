import { expect, test } from '@playwright/test';

const email = process.env['E2E_EMAIL'];
const password = process.env['E2E_PASSWORD'];

async function backendIsUp(request: import('@playwright/test').APIRequestContext) {
  try {
    const response = await request.get('/api/health/', { timeout: 3_000 });
    return response.ok();
  } catch {
    return false;
  }
}

// baseURL es el subdominio de la empresa de demostración (playwright.config.ts).
test('la pantalla de inicio de sesión se muestra en el subdominio', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Acceder' })).toBeVisible();
});

test('inicio de sesión, menú y Ctrl K', async ({ page, request }) => {
  test.skip(
    !(await backendIsUp(request)),
    'Backend no disponible en :8000 (o sin la empresa empresa-demo)',
  );
  test.skip(!email || !password, 'Faltan E2E_EMAIL y E2E_PASSWORD');

  await page.goto('/login');
  await page.getByLabel('Correo electrónico').fill(email ?? '');
  await page.getByLabel('Contraseña').fill(password ?? '');
  await page.getByRole('button', { name: 'Acceder' }).click();
  await expect(page.getByRole('navigation', { name: 'Menú principal' })).toBeVisible();

  // POR COMPROBAR (docs/diseno.md): que Ctrl K no abre la función del navegador.
  await page.keyboard.press('Control+k');
  await expect(page.getByRole('dialog', { name: 'Buscar' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'Buscar' })).toBeHidden();

  // Al recargar se recupera la sesión con la cookie del refresh.
  await page.reload();
  await expect(page.getByRole('navigation', { name: 'Menú principal' })).toBeVisible();
});
