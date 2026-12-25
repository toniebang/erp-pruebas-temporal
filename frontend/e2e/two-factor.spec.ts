import { expect, type Page, test } from '@playwright/test';
import { ME_BODY, mockSession } from './fakeSession';

const SETUP = {
  secret: 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP',
  uri: 'otpauth://totp/x',
  qr: Array.from({ length: 41 }, (_, y) =>
    Array.from({ length: 41 }, (_unused, x) => ((x * y + x + y) % 3 === 0 ? '1' : '0')).join(''),
  ),
};
const CODES = Array.from({ length: 10 }, (_, i) => `ABCD-EFGH-JKLM-NP${String(i + 10)}`);

/** Foto para revisar el diseño, solo si se pide con E2E_SHOTS=<carpeta>. */
async function shot(page: Page, name: string) {
  const folder = process.env['E2E_SHOTS'];
  if (folder) await page.screenshot({ path: `${folder}/${name}.png`, fullPage: true });
}

async function fitsWidth(page: Page) {
  const overflow = await page.evaluate<number>(
    'document.documentElement.scrollWidth - document.documentElement.clientWidth',
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

// Lo que no se simula no llega al backend, aunque esté encendido en local: su 401 cerraría
// la sesión simulada.
test.beforeEach(async ({ page }) => {
  await page.route(/^https?:\/\/[^/]+\/api\//, (route) =>
    route.fulfill({ status: 503, json: { detail: 'x' } }),
  );
});

test('segundo paso del inicio de sesión', async ({ page }) => {
  await mockSession(page);
  await page.route('**/api/auth/refresh/', (route) =>
    route.fulfill({ status: 401, json: { detail: 'x', code: 'token_not_valid' } }),
  );
  await page.route('**/api/auth/login/', (route) =>
    route.fulfill({ status: 200, json: { two_factor: { challenge: 'reto' } } }),
  );
  await page.route('**/api/auth/login/verify/', (route) =>
    route.fulfill({ status: 200, json: { access: 'e2e-access' } }),
  );
  await page.goto('/login');
  await shot(page, 'acceso');
  await page.getByLabel('Correo electrónico').fill('e2e@example.com');
  await page.getByLabel('Contraseña', { exact: true }).fill('secreta');
  await page.getByRole('button', { name: 'Acceder' }).click();
  await expect(page.getByLabel('Código de 6 cifras')).toBeFocused();
  await shot(page, 'login');
  await page.setViewportSize({ width: 360, height: 740 });
  await fitsWidth(page);
  await shot(page, 'login-movil');
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.keyboard.type('123456');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('navigation', { name: 'Menú principal' })).toBeVisible();
});

test('plazo vencido: configurarla en un móvil y seguir', async ({ page }) => {
  let enabled = false;
  await mockSession(page);
  await page.route('**/api/me/', (route) =>
    route.fulfill({
      status: 200,
      json: {
        ...ME_BODY,
        two_factor: { enabled, required: true, deadline: null, setup_required: !enabled },
      },
    }),
  );
  await page.route('**/api/auth/2fa/setup/', (route) =>
    route.fulfill({ status: 200, json: SETUP }),
  );
  await page.route('**/api/auth/2fa/confirm/', (route) => {
    enabled = true;
    return route.fulfill({ status: 200, json: { recovery_codes: CODES } });
  });
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto('/');
  await page.getByLabel('Tu contraseña').fill('secreta');
  await fitsWidth(page);
  await shot(page, 'vencido');
  await page.getByRole('button', { name: 'Continuar' }).click();
  await expect(page.getByRole('img', { name: /Código QR/ })).toBeVisible();
  await fitsWidth(page);
  await shot(page, 'qr-movil');
  await page.getByLabel('Código de 6 cifras').fill('123456');
  await page.getByRole('button', { name: 'Activar' }).click();
  await expect(page.getByText('ABCD-EFGH-JKLM-NP10')).toBeVisible();
  await fitsWidth(page);
  await shot(page, 'codigos-movil');
  await page.getByRole('button', { name: 'Ya los he guardado' }).click();
  await expect(page.getByText('Tu rol la exige')).toBeHidden();
});

test('aviso del plazo y gestión desde Ajustes', async ({ page }) => {
  const summary = {
    enabled: false,
    required: true,
    deadline: '2026-12-31T09:00:00+01:00',
    setup_required: false,
  };
  await mockSession(page);
  await page.route('**/api/me/', (route) =>
    route.fulfill({ status: 200, json: { ...ME_BODY, two_factor: summary } }),
  );
  await page.route('**/api/auth/2fa/', (route) =>
    route.fulfill({
      status: 200,
      json: { ...summary, recovery_codes_left: 0, trusted_devices: 0 },
    }),
  );
  await page.route('**/api/auth/2fa/setup/', (route) =>
    route.fulfill({ status: 200, json: SETUP }),
  );
  await page.goto('/inicio');
  await expect(page.getByText(/Actívala antes del 31\/12\/2026/)).toBeVisible();
  await expect(page.getByRole('region', { name: 'Refuerza tu seguridad' })).toContainText(
    'aunque alguien averigüe tu contraseña',
  );
  await shot(page, 'aviso');
  await page.setViewportSize({ width: 360, height: 740 });
  await fitsWidth(page);
  await shot(page, 'aviso-movil');
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.getByRole('button', { name: /^Tu perfil/ }).click();
  await page.getByRole('button', { name: 'Activar la verificación en dos pasos' }).click();
  const dialog = page.getByRole('dialog', { name: 'Verificación en dos pasos' });
  await dialog.getByRole('button', { name: 'Empezar' }).click();
  for (const name of ['Google Authenticator', 'Microsoft Authenticator'])
    await expect(dialog.getByRole('img', { name })).toBeVisible();
  await shot(page, 'contrasena');
  await dialog.getByLabel('Tu contraseña').fill('secreta');
  await dialog.getByRole('button', { name: 'Continuar' }).click();
  await expect(dialog.getByRole('img', { name: /Código QR/ })).toBeVisible();
  await shot(page, 'dialogo');
  await page.setViewportSize({ width: 360, height: 740 });
  await fitsWidth(page);
  await shot(page, 'dialogo-movil');
});
