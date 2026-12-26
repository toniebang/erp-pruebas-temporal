import { expect, test } from '@playwright/test';
import { mockSession } from './fakeSession';

const names = ['Adriana Edú', 'Martín Mba', 'Gabriela Obiang', 'Felipe Ndong'];
const list = (results: unknown[]) => ({
  results,
  count: results.length,
  next: null,
  previous: null,
});
const loans = names.map((name, i) => ({
  name,
  id: i + 1,
  employee_id: i + 1,
  code: 'EMP-00' + String(i + 1),
  date: '2026-01-10',
  last_date: '2026-02-10',
  status: i === 2 ? 'paid' : 'open',
  amount: '400000',
  paid: i === 2 ? '400000' : String(i * 100000),
  manual: '0',
  installment: '80000',
  remaining: i === 2 ? '0' : String(400000 - i * 100000),
  version: i,
  first_month: '2026-02-01',
  author: 'rrhh@example.com',
  created_at: '2026-01-10T09:00:00Z',
  note: '',
}));
const slips = loans.map((l, i) => ({
  id: l.id,
  source: {
    ...l,
    start: l.date,
    end: '',
    base: '800000',
    registered: true,
    day_overtime: '0',
    night_overtime: '0',
    absence: '0',
    late: '0',
    bonus: '0',
    deduction: '0',
  },
  inputs: {
    salary: '800000',
    method: i % 2 ? 'cash' : 'transfer',
    day_rate: '0',
    night_rate: '0',
    extra: '0',
    exempt: '0',
    absence_cost: '0',
    social: '36000',
    fund: '4000',
    tax: '60000',
    other: '0',
    employer: '0',
  },
  gross: '800000',
  deductions: '100000',
  net: '700000',
  paid: ['700000', '300000', '0', '700000'][i],
  payment_version: i,
  changes: [],
  manual_by: null,
  reviewed_by: {
    author: 'Ana Nsue',
    email: 'ana@example.com',
    at: '2026-12-26T05:40:00Z',
    own: i % 2 === 0,
  },
  reviewed: true,
}));
test('nómina y préstamos con datos simulados', async ({ page }, info) => {
  // Recorre muchas pantallas con capturas: en Firefox roza el límite normal.
  test.slow();
  await page.setViewportSize({ width: 1366, height: 820 });
  await page.addInitScript(() =>
    localStorage.setItem('ohadaerp.theme', localStorage.getItem('ohadaerp.theme') ?? 'dark'),
  );
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    (r) => r.fulfill({ json: list([]) }),
  );
  await mockSession(page);
  await page.route('**/api/payroll/loans/**', (r) =>
    r.fulfill({ json: { ...list(loans), advance: loans[1] } }),
  );
  await page.route('**/api/payroll/monthly/**', (r) =>
    r.fulfill({
      json: {
        ...list(slips),
        totals: { gross: '3200000', deductions: '400000', net: '2800000' },
        paid: '1700000',
        version: 4,
        approved: true,
        reviewed: 4,
        own_reviews: 0,
        employees: 4,
      },
    }),
  );
  await page.route('**/api/payroll/monthly/2/payments/**', (r) =>
    r.fulfill({
      json: list([
        {
          id: 9,
          month: '2026-12-01',
          date: '2026-12-19',
          amount: '300000',
          method: 'cash',
          author: 'admin@example.com',
          reference: 'CAJA-24',
          reversal: null,
        },
      ]),
    }),
  );
  await page.route('**/api/payroll/monthly/pending/**', (r) =>
    r.fulfill({
      json: {
        count: 2,
        total: '1100000',
        fingerprint: 'f1',
        results: [
          { id: 2, name: 'Martín Mba', code: 'EM2', method: 'cash', due: '400000', changes: [] },
          {
            id: 3,
            name: 'Lucía Obono',
            code: 'EM3',
            method: 'transfer',
            due: '700000',
            changes: [],
          },
        ],
      },
    }),
  );
  const shot = async (name: string) => {
    await page.screenshot({ path: info.outputPath(name + '.png'), animations: 'disabled' });
  };
  await page.goto('/payroll/monthly');
  await expect(page.getByText('Martín Mba')).toBeVisible();
  await shot('monthly');
  // El nombre abre la revisión y se ve como un enlace, sin la caja gris del navegador.
  const name = page.getByRole('button', { name: 'Martín Mba', exact: true });
  await expect(name).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await expect(name).toHaveCSS('border-top-width', '0px');
  await page.getByRole('button', { name: 'Martín Mba', exact: true }).click();
  await expect(page.getByRole('dialog').getByRole('heading', { name: 'Ingresos' })).toBeVisible();
  await shot('review');
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Parcial' }).click();
  await expect(page.getByText(/CAJA-24/).first()).toBeVisible();
  await shot('history');
  await page.getByRole('button', { name: /Revertir pago/ }).click();
  await expect(page.getByRole('button', { name: 'Confirmar reversión' })).toBeDisabled();
  await shot('reverse');
  await page.getByRole('button', { name: 'Cancelar' }).click();
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: /Registrar pago.*Martín/ }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await shot('payment');
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Pagar a todos' }).click();
  await expect(page.getByText('2 empleados pendientes')).toBeVisible();
  await shot('pay-all');
  await page.keyboard.press('Escape');
  await page.evaluate(() => localStorage.setItem('ohadaerp.theme', 'light'));
  await page.goto('/payroll/advances?view=loans');
  await expect(page.getByText('Martín Mba')).toBeVisible();
  await shot('loans');
  await page.getByRole('button', { name: 'Nuevo préstamo' }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await shot('newloan');
  await page.setViewportSize({ width: 390, height: 844 });
  await shot('narrow');
  await page.evaluate(() => localStorage.setItem('ohadaerp.theme', 'dark'));
  await page.keyboard.press('Escape');
  await page.goto('/payroll/monthly');
  await expect(page.getByText('Martín Mba')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Nómina mensual' })).toBeInViewport();
  await shot('compact');
  const toggle = page.locator('#app-sidebar button[aria-expanded]:visible').first();
  await toggle.click();
  await page.getByRole('link', { name: 'Anticipos y préstamos' }).click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
});
