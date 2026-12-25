import { expect, test } from '@playwright/test';

import { mockSession } from './fakeSession';

/**
 * Menú lateral plegable (D-192) con la API simulada: se pliega a una columna de iconos,
 * se navega plegado, la página no se desborda y la preferencia sobrevive a la recarga.
 */
test.beforeEach(async ({ page }) => {
  // Lo que no se simula responde con una lista vacía (nunca llega a un backend real).
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    (route) =>
      route.fulfill({ status: 200, json: { count: 0, next: null, previous: null, results: [] } }),
  );
  await mockSession(page);
});

test('plegar el menú, navegar y recordar la preferencia (API simulada)', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('/');
  const nav = page.getByRole('navigation', { name: 'Menú principal' });
  await expect(nav).toBeVisible();
  const sidebar = page.locator('#app-sidebar');
  const expandedWidth = (await sidebar.boundingBox())?.width ?? 0;

  const toggle = page.getByRole('button', { name: 'Plegar menú' });
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await toggle.click();
  const expand = page.getByRole('button', { name: 'Desplegar menú' });
  await expect(expand).toHaveAttribute('aria-expanded', 'false');
  await expect.poll(async () => (await sidebar.boundingBox())?.width ?? 0).toBeLessThan(100);
  expect(expandedWidth).toBeGreaterThan(200);

  // Plegado: el texto no se ve, pero el enlace conserva nombre y tooltip.
  const sales = nav.getByRole('link', { name: 'Facturas de venta' });
  await expect(sales).toHaveAttribute('title', 'Facturas de venta');
  const label = sales.getByText('Facturas de venta');
  expect((await label.boundingBox())?.width ?? 0).toBeLessThanOrEqual(1);
  await sales.click();
  await expect(page.getByRole('heading', { level: 1, name: 'Facturas de venta' })).toBeVisible();
  // Nada se desborda horizontalmente al cambiar el ancho.
  const overflow = await page.evaluate<number>(
    'document.documentElement.scrollWidth - document.documentElement.clientWidth',
  );
  expect(overflow).toBeLessThanOrEqual(0);

  await page.reload();
  await expect(page.getByRole('button', { name: 'Desplegar menú' })).toBeVisible();
  await page.getByRole('button', { name: 'Desplegar menú' }).click();
  await expect.poll(async () => (await sidebar.boundingBox())?.width ?? 0).toBeGreaterThan(200);
});

test('el menú móvil se abre sin cambiar la preferencia de escritorio', async ({ page }) => {
  await page.goto('/');
  await page.evaluate('localStorage.setItem("ohadaerp.navCollapsed", "1")');
  await page.setViewportSize({ width: 600, height: 900 });
  await page.reload();
  const nav = page.getByRole('navigation', { name: 'Menú principal' });
  const toggle = page.getByRole('button', { name: 'Menú principal' });
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(nav).toBeHidden();
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(nav.getByText('Facturas de venta')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Desplegar menú' })).toBeHidden();
  await toggle.click();
  await expect(nav).toBeHidden();
  await page.setViewportSize({ width: 1280, height: 800 });
  await expect(page.getByRole('button', { name: 'Desplegar menú' })).toBeVisible();
});

test('el perfil está en la cabecera y el menú de administrador cabe sin desplazamiento interno', async ({
  page,
}) => {
  await page.goto('/');
  const profile = page.getByRole('button', { name: 'Tu perfil: Prueba E2E' });
  await expect(profile).toBeVisible();
  await expect(profile.getByText('Prueba E2E')).toBeVisible();
  await expect(profile.getByText('Administrador')).toBeVisible();
  const sidebar = page.locator('#app-sidebar');
  await expect(sidebar).not.toContainText('Prueba E2E');
  await expect(sidebar.getByText('Anticipos')).toBeVisible();
  await page.evaluate('document.fonts.ready.then(() => true)');
  for (const [width, height] of [
    [1440, 900],
    [1366, 768],
    [1280, 720],
    [1024, 700],
    [800, 768],
    [390, 844],
    [320, 640],
  ] as const) {
    await page.setViewportSize({ width, height });
    if (width > 760) {
      await expect(sidebar.getByRole('button', { name: 'Cerrar sesión' })).toBeInViewport({
        ratio: 1,
      });
      const heightUsed = await page.evaluate<number>(
        'document.getElementById("app-sidebar").scrollHeight',
      );
      expect(heightUsed).toBeLessThanOrEqual(height);
    }
    const box = await profile.boundingBox();
    if (!box) throw new Error('Perfil oculto');
    expect(box.x + box.width).toBeLessThanOrEqual(width);
  }
  await page.setViewportSize({ width: 1280, height: 720 });
  await profile.click();
  await expect(page.getByRole('dialog', { name: 'Tu perfil' })).toBeVisible();
});

test('cancelar o pulsar Escape conserva la sesión y devuelve el foco', async ({ page }) => {
  let requests = 0;
  await page.route('**/api/auth/logout/', (route) => {
    requests++;
    return route.fulfill({ status: 204 });
  });
  await page.goto('/');
  const logout = page.getByRole('button', { name: 'Cerrar sesión', exact: true });
  await logout.click();
  const dialog = page.getByRole('dialog', { name: '¿Cerrar sesión?' });
  await expect(dialog.getByRole('button', { name: 'Cancelar' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(logout).toBeFocused();
  await logout.click();
  await dialog.getByRole('button', { name: 'Cancelar' }).click();
  await expect(logout).toBeFocused();
  expect(requests).toBe(0);
  await logout.click();
  await dialog.getByRole('button', { name: 'Sí, cerrar sesión' }).click();
  await expect.poll(() => requests).toBe(1);
});
