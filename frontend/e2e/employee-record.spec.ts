import { expect, test } from '@playwright/test';
import { mockSession } from './fakeSession';

const list = (results: unknown[]) => ({
  results,
  count: results.length,
  next: null,
  previous: null,
});
const employee = {
  employee_id: 3,
  version: 8,
  code: 'EMP-003',
  name: 'Gabriela Ficticia Ejemplo',
  department: 'Administración',
  position: 'Analista contable',
  position_labels: null,
  schedule: 'day',
  base_salary: '850000',
  effective_from: '2026-03-01',
  contract_status: 'active',
  event: 'conditions',
  contract_start: '2024-01-01',
  contract_end: null,
  inactive_from: null,
  exit_reason: '',
  voidable: false,
};
const blank = {
  version: 0,
  payment_method: '',
  bank: '',
  account_holder: '',
  account_number: '',
  id_document: '',
  tax_id: '',
  inseso_number: '',
  updated_by: null as string | null,
  updated_at: null as string | null,
};
const pdf = '%PDF-1.4 ficticio %%EOF';

test('la ficha del empleado se abre desde la lista y guarda pago y documentos', async ({
  page,
}, info) => {
  let profile = { ...blank };
  const documents: unknown[] = [];
  await page.setViewportSize({ width: 1366, height: 900 });
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    (r) => r.fulfill({ json: list([]) }),
  );
  await mockSession(page);
  await page.route('**/api/payroll/employees/**', async (r) => {
    const path = new URL(r.request().url()).pathname;
    if (path.endsWith('/employees/'))
      return r.fulfill({
        json: { ...list([employee]), total_base_salary: '850000', departments: ['Administración'] },
      });
    if (path.endsWith('/history/'))
      return r.fulfill({
        json: list([
          employee,
          { ...employee, version: 7, base_salary: '800000', effective_from: '2024-01-01' },
        ]),
      });
    if (path.endsWith('/vacations/'))
      return r.fulfill({ json: { ...list([]), balance: 12, version: 1 } });
    if (path.endsWith('/profile/')) {
      const { version, ...fields } = r.request().postDataJSON() as typeof blank;
      profile = {
        ...profile,
        ...fields,
        version: version + 1,
        updated_by: 'rrhh@example.com',
        updated_at: '2026-12-25T09:00:00Z',
      };
      return r.fulfill({ json: profile });
    }
    if (path.endsWith('/documents/')) {
      const kind = r.request().postData()?.includes('contract') ? 'contract' : 'cv';
      documents.push({
        id: String(documents.length + 1),
        kind,
        filename: kind === 'cv' ? 'cv.pdf' : 'contrato-firmado.pdf',
        size: pdf.length,
        content_type: 'application/pdf',
        created_at: '2026-12-25T09:00:00Z',
      });
      return r.fulfill({ status: 201, json: documents.at(-1) });
    }
    return r.fulfill({ json: { ...employee, profile, documents } });
  });
  const shot = (name: string) =>
    page.screenshot({
      path: `${process.env['E2E_SHOTS'] ?? info.outputDir}/${name}.png`,
      animations: 'disabled',
      fullPage: true,
    });

  await page.goto('/payroll/employees');
  await page.getByRole('link', { name: employee.name }).click();
  await expect(page.getByRole('heading', { level: 1, name: employee.name })).toBeVisible();
  await expect(page.getByText('12 días disponibles')).toBeVisible();
  await shot('empty');

  await page.getByRole('button', { name: 'Editar los datos de pago' }).click();
  await page.getByLabel('Forma de pago habitual').selectOption('transfer');
  await page.getByLabel('Banco').fill('Banco Ficticio de Malabo');
  await page.getByLabel('Titular de la cuenta').fill(employee.name);
  await page.getByLabel('Número de cuenta').fill('50001 00001 00012345678 90');
  await shot('payment');
  await page.getByRole('button', { name: 'Guardar cambios' }).click();
  await expect(page.getByText('Datos guardados.')).toBeVisible();
  await expect(page.getByText('Banco Ficticio de Malabo')).toBeVisible();

  for (const label of ['Adjuntar CV', 'Adjuntar contrato firmado']) {
    await page.locator(`input[aria-label="${label}"]`).setInputFiles({
      name: label === 'Adjuntar CV' ? 'cv.pdf' : 'contrato-firmado.pdf',
      mimeType: 'application/pdf',
      buffer: Buffer.from(pdf),
    });
    await expect(page.getByText('Archivo adjuntado.')).toBeVisible();
  }
  await expect(page.getByRole('button', { name: 'Descargar contrato-firmado.pdf' })).toBeVisible();
  await shot('full');

  // Un número de cuenta largo no se sale de su recuadro.
  const account = await page.getByText('50001 00001').boundingBox();
  const card = await page.getByRole('region', { name: 'Datos de pago' }).boundingBox();
  expect((account?.x ?? 0) + (account?.width ?? 0)).toBeLessThan(
    (card?.x ?? 0) + (card?.width ?? 0),
  );

  await page.setViewportSize({ width: 390, height: 844 });
  await shot('mobile');
  const overflow = await page.evaluate(
    'document.documentElement.scrollWidth - document.documentElement.clientWidth',
  );
  expect(overflow).toBeLessThanOrEqual(0);
  await page.getByRole('link', { name: 'Volver a empleados' }).click();
  await expect(page).toHaveURL(/\/payroll\/employees$/);
});
