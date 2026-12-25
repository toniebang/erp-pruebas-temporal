import { expect, test } from '@playwright/test';

import { mockSession } from './fakeSession';

/**
 * Ctrl K con la API simulada (page.route): no necesita backend ni credenciales y no
 * escribe en ninguna base. El refresh devuelve un access y /api/me/ la empresa del
 * subdominio, como si la cookie del refresh fuera válida.
 */
test.beforeEach(async ({ page }) => {
  await mockSession(page);
});

test('Ctrl K abre el buscador y Escape lo cierra (API simulada)', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('navigation', { name: 'Menú principal' })).toBeVisible();
  // Sin selector: el nombre de la empresa del subdominio, fijo en la cabecera.
  await expect(page.getByText('Empresa Demo SA')).toBeVisible();
  await expect(page.getByRole('combobox', { name: /empresa/i })).toHaveCount(0);

  await page.keyboard.press('Control+k');
  await expect(page.getByRole('dialog', { name: 'Buscar' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'Buscar' })).toBeHidden();
});
