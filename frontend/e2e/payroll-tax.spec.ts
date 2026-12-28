import { expect, test } from '@playwright/test';
import { mockSession } from './fakeSession';

/** Impuesto calculado por tramos en la revisión de un recibo (D-311), con datos simulados. */
const slip = {
  id: 1,
  source: {
    name: 'Adriana Edú',
    code: 'EMP-001',
    start: '2025-01-10',
    end: '',
    base: '300000',
    days: 30,
    registered: true,
    rates: {
      day_overtime_rate: '2500',
      night_overtime_rate: '3000',
      social_rate: '4.500',
      fund_rate: '0.500',
      employer_rate: '22.500',
    },
    overtime: [],
    day_overtime: '0',
    night_overtime: '0',
    absence: '0',
    late: '0',
    bonus: '0',
    deduction: '0',
    tax_scale: {
      law: '1/2024',
      brackets: [
        ['1400000', '10'],
        ['5000000', '15'],
        ['12500000', '20'],
        ['20000000', '25'],
      ],
    },
  },
  inputs: {
    salary: '300000',
    method: 'cash',
    day_rate: '2500',
    night_rate: '3000',
    social: '13500',
    fund: '1500',
    tax: '16833',
    employer: '67500',
  },
  gross: '300000',
  deductions: '31833',
  net: '268167',
  paid: '0',
  payment_version: 0,
  changes: [],
  manual_by: null,
  reviewed_by: null,
  reviewed: false,
};

for (const [name, width] of [
  ['escritorio', 1366],
  ['movil', 390],
] as const)
  test(`corrige el impuesto y vuelve al calculado (${name})`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 860 });
    await page.route(
      (url) => url.pathname.startsWith('/api/'),
      (r) => r.fulfill({ json: { results: [], count: 0, next: null, previous: null } }),
    );
    await mockSession(page);
    await page.route('**/api/payroll/monthly/**', (r) =>
      r.fulfill({
        json: {
          results: [slip],
          count: 1,
          next: null,
          previous: null,
          totals: { gross: slip.gross, deductions: slip.deductions, net: slip.net },
          paid: '0',
          version: 1,
          approved: false,
          reviewed: 0,
          own_reviews: 0,
          employees: 1,
        },
      }),
    );
    await page.goto('/payroll/monthly');
    await page.getByRole('button', { name: 'Adriana Edú' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Importes exentos').fill('25000');
    await expect(dialog.getByText('293.167 XAF')).toBeVisible();
    const correct = dialog.getByRole('button', { name: 'Corregir a mano' });
    await correct.scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('calculado.png'), animations: 'disabled' });
    await correct.click();
    const field = dialog.getByLabel('Impuesto sobre la renta');
    await expect(field).toBeFocused();
    await field.fill('30000');
    await expect(dialog.getByText('280.000 XAF')).toBeVisible();
    await page.screenshot({ path: info.outputPath('a-mano.png'), animations: 'disabled' });
    await dialog.getByRole('button', { name: 'Usar el impuesto calculado' }).click();
    await expect(dialog.getByText('293.167 XAF')).toBeVisible();
    const overflow = await page.evaluate<number>(
      'document.documentElement.scrollWidth - document.documentElement.clientWidth',
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });
