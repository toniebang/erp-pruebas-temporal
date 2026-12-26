import { expect, test } from '@playwright/test';
import { balance, ledger, period } from '../src/journalReports/reportFixtures';
import { ME_BODY, mockSession } from './fakeSession';

test('del balance al mayor en tres idiomas y con las mismas fechas', async ({ page }, testInfo) => {
  await mockSession(page);
  await page.route('**/api/me/', (route) =>
    route.fulfill({ json: { ...ME_BODY, today: period.dateTo } }),
  );
  await page.route('**/api/accounting/reports/trial-balance/**', (route) =>
    route.fulfill({ json: balance }),
  );
  await page.route('**/api/accounting/reports/ledger/**', (route) =>
    route.fulfill({ json: ledger }),
  );
  await page.goto('/trial-balance');
  await expect(page.getByText('Total general', { exact: true })).toBeVisible({ timeout: 15000 });
  await page.screenshot({ path: testInfo.outputPath('balance.png') });
  await page.getByRole('button', { name: /^(Ajustes|Settings|Paramètres)$/ }).click();
  await page.getByRole('menuitem', { name: /^(Idioma|Language|Langue)/ }).click();
  await page.getByRole('menuitemradio', { name: /English/ }).click();
  await expect(page.getByRole('heading', { name: 'Trial balance' })).toBeVisible();
  await page.getByRole('link', { name: '5 Tesorería' }).click();
  await expect(page.getByRole('link', { name: 'OD-2026-000004' })).toHaveAttribute(
    'href',
    '/entries/4',
  );
  await expect(page).toHaveURL(/date_from=2026-01-01&date_to=2026-06-30&account_code=5/);
  await page.getByRole('button', { name: /^(Ajustes|Settings|Paramètres)$/ }).click();
  await page.getByRole('menuitem', { name: /^(Idioma|Language|Langue)/ }).click();
  await page.getByRole('menuitemradio', { name: /Français/ }).click();
  await expect(page.getByRole('combobox', { name: 'Compte du grand livre' })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  const width = await page
    .locator('body')
    .evaluate((el: { scrollWidth: number }) => el.scrollWidth);
  expect(width).toBeLessThanOrEqual(390);
});
