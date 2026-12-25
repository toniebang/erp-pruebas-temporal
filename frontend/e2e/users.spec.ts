import { expect, test, type Request } from '@playwright/test';

import { isTenantRequest, mockSession } from './fakeSession';

/**
 * Gestión de usuarios (D-152) con la API simulada (page.route): sin backend ni
 * credenciales y sin escribir en ninguna base. El administrador ve «Usuarios» en el menú,
 * la lista y las invitaciones, e invita a alguien. La página pública de invitación quita
 * el token de la dirección, lo envía solo en el cuerpo y lleva al login con el email.
 */
const TOKEN = 'e2eToken_0123456789abcdefghijklmnopqrstuvw';

// Hora del servidor de la lista (D-195): los estados se calculan con ella, no con el reloj
// del navegador (que en la prueba es el real).
const MEMBERS = {
  count: 5,
  next: null,
  previous: null,
  server_time: '2026-12-19T10:15:00+01:00',
  results: [
    {
      id: 1,
      email: 'e2e@example.com',
      full_name: 'Prueba E2E',
      role: 'admin',
      last_login_at: '2026-12-15T09:30:00+00:00',
      user_is_active: true,
      last_seen_at: '2026-12-18T17:00:00+01:00',
      has_open_session: true,
    },
    {
      id: 2,
      email: 'bea@example.com',
      full_name: 'Bea Obiang',
      role: 'accountant',
      last_login_at: null,
      user_is_active: false,
      last_seen_at: '2026-12-19T10:14:00+01:00',
      has_open_session: true,
    },
    {
      id: 3,
      email: 'carla@example.com',
      full_name: 'Carla Esono',
      role: 'accountant',
      last_login_at: '2026-12-19T08:00:00+00:00',
      user_is_active: true,
      last_seen_at: '2026-12-19T10:12:00+01:00',
      has_open_session: true,
    },
    {
      id: 4,
      email: 'dani@example.com',
      full_name: 'Dani Ndong',
      role: 'viewer',
      last_login_at: '2026-12-19T07:00:00+00:00',
      user_is_active: true,
      last_seen_at: '2026-12-19T09:40:00+01:00',
      has_open_session: true,
    },
    {
      id: 5,
      email: 'eli@example.com',
      full_name: 'Eli Mangue',
      role: 'viewer',
      last_login_at: '2026-12-17T08:00:00+00:00',
      user_is_active: true,
      last_seen_at: '2026-12-17T10:00:00+01:00',
      has_open_session: false,
    },
  ],
};

function invitationBody(email: string, role: string, language: string) {
  return {
    id: 7,
    email,
    role,
    language,
    created_at: '2026-12-16T08:00:00+00:00',
    expires_at: '2026-12-19T08:00:00+00:00',
    last_sent_at: null,
    invited_by: 'e2e@example.com',
  };
}

test('el administrador ve los usuarios e invita a alguien (API simulada)', async ({ page }) => {
  // Lo que no se simula abajo (p. ej. las cuentas del inicio) responde con una lista
  // vacía: nunca llega a un backend real. Las rutas registradas después tienen prioridad.
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    (route) =>
      route.fulfill({ status: 200, json: { count: 0, next: null, previous: null, results: [] } }),
  );
  await mockSession(page);
  const invitations: unknown[] = [];
  const posts: unknown[] = [];
  await page.route('**/api/memberships/**', (route) =>
    isTenantRequest(route.request().headers(), route.request().url())
      ? route.fulfill({ status: 200, json: MEMBERS })
      : route.fulfill({ status: 400, json: { detail: 'Fuera del subdominio.' } }),
  );
  await page.route('**/api/invitations/**', async (route) => {
    const request = route.request();
    if (!isTenantRequest(request.headers(), request.url())) {
      return route.fulfill({ status: 400, json: { detail: 'Fuera del subdominio.' } });
    }
    if (request.method() === 'POST') {
      const body = request.postDataJSON() as { email: string; role: string; language: string };
      posts.push(body);
      const created = invitationBody(body.email, body.role, body.language);
      invitations.push(created);
      return route.fulfill({ status: 201, json: created });
    }
    return route.fulfill({
      status: 200,
      json: { count: invitations.length, next: null, previous: null, results: invitations },
    });
  });

  await page.goto('/');
  const nav = page.getByRole('navigation', { name: 'Menú principal' });
  await expect(nav).toBeVisible();
  // Ctrl K encuentra la pantalla (sin distinguir tildes ni mayúsculas).
  await page.keyboard.press('Control+k');
  const search = page.getByRole('dialog', { name: 'Buscar' });
  await search.getByRole('searchbox').fill('usuar');
  await expect(search.getByRole('link', { name: 'Usuarios' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(search).toBeHidden();

  await nav.getByRole('link', { name: 'Usuarios' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Usuarios' })).toBeVisible();
  const members = page.getByRole('table', { name: 'Usuarios con acceso a la empresa' });
  await expect(members.getByRole('row', { name: /e2e@example\.com/ })).toContainText('Tú');
  await expect(members.getByRole('row', { name: /bea@example\.com/ })).toContainText(
    'Usuario desactivado',
  );
  await expect(members.getByRole('row', { name: /bea@example\.com/ })).toContainText('Nunca');
  const actions = members.getByRole('button', { name: /Acciones de Carla Esono/ });
  for (const name of [/Cambiar el rol de Carla Esono/, /Retirar el acceso de Carla Esono/]) {
    await actions.click();
    await expect(actions).toHaveAttribute('aria-expanded', 'true');
    await page.getByRole('button', { name }).click();
    await expect(page.getByRole('dialog')).toContainText('Carla Esono');
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toBeHidden();
  }
  // Estado de conexión (D-195): el punto siempre acompaña a un texto.
  const status = (email: string) =>
    members
      .getByRole('row', { name: new RegExp(email.replace('.', '\\.')) })
      .getByRole('cell')
      .nth(4);
  await expect(status('e2e@example.com')).toHaveText('En línea');
  await expect(status('carla@example.com')).toContainText('En línea');
  await expect(status('carla@example.com').locator('[title]')).toHaveAttribute(
    'title',
    'Última actividad: 19/12/2026, 10:12',
  );
  await expect(status('dani@example.com')).toContainText('Sesión abierta');
  await expect(status('eli@example.com')).toContainText('Visto hace 2 días');
  await expect(status('bea@example.com')).toHaveText('Usuario desactivado');
  await expect(page.getByText('No hay invitaciones pendientes.')).toBeVisible();

  // Ayuda de roles (D-194): se abre con el teclado y Esc la cierra devolviendo el foco.
  const help = page.getByRole('button', { name: 'Ayuda sobre los roles' });
  await help.focus();
  await page.keyboard.press('Enter');
  const roles = page.getByRole('dialog', { name: 'Qué puede hacer cada rol' });
  await expect(roles.getByRole('heading', { level: 3 })).toHaveText([
    'Consulta',
    'Contador',
    'Administrador',
    'Recursos Humanos',
  ]);
  await page.keyboard.press('Escape');
  await expect(roles).toBeHidden();
  await expect(help).toBeFocused();

  await page.getByRole('button', { name: 'Invitar usuario' }).click();
  const dialog = page.getByRole('dialog', { name: 'Invitar usuario' });
  await dialog.getByLabel('Email').fill('eva@example.com');
  await dialog.getByLabel('Rol').selectOption('accountant');
  await dialog.getByRole('button', { name: 'Enviar invitación' }).click();
  await expect(page.getByText(/Invitación creada para eva@example\.com/)).toBeVisible();
  await expect(
    page.getByRole('table', { name: 'Invitaciones pendientes' }).getByRole('row', {
      name: /eva@example\.com/,
    }),
  ).toContainText('Contador');
  for (const name of [/Reenviar la invitación a eva/, /Cancelar la invitación a eva/]) {
    await page.getByRole('button', { name: 'Acciones de eva@example.com' }).click();
    await page.getByRole('button', { name }).click();
    await expect(page.getByRole('dialog')).toContainText('eva@example.com');
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toBeHidden();
  }
  expect(posts).toEqual([{ email: 'eva@example.com', role: 'accountant', language: 'es' }]);
});

test('aceptar una invitación: el token sale de la dirección y no se guarda (API simulada)', async ({
  page,
}) => {
  const publicRequests: Request[] = [];
  // Sin sesión: el refresh responde 401.
  await page.route('**/api/auth/refresh/', (route) =>
    route.fulfill({ status: 401, json: { detail: 'Sin sesión.' } }),
  );
  await page.route('**/api/invitations/lookup/', (route) => {
    publicRequests.push(route.request());
    return route.fulfill({
      status: 200,
      json: {
        company_name: 'Empresa Demo SA',
        email: 'dora@example.com',
        role: 'viewer',
        expires_at: '2026-12-19T08:00:00+00:00',
        account_exists: false,
      },
    });
  });
  await page.route('**/api/invitations/accept/', (route) => {
    publicRequests.push(route.request());
    return route.fulfill({
      status: 200,
      json: { company_name: 'Empresa Demo SA', email: 'dora@example.com', role: 'viewer' },
    });
  });

  await page.goto(`/invitacion#token=${TOKEN}`);
  await expect(
    page.getByText(/Te han invitado a Empresa Demo SA con el rol Consulta/),
  ).toBeVisible();
  expect(page.url()).not.toContain(TOKEN);
  expect(new URL(page.url()).hash).toBe('');

  await page.getByLabel('Nombre completo').fill('Dora Ela');
  await expect(page.getByLabel('Email')).toHaveValue('dora@example.com');
  await page.getByLabel('Contraseña', { exact: true }).fill('una contraseña larga');
  await page.getByLabel('Repite la contraseña').fill('una contraseña larga');
  await page.getByRole('button', { name: 'Crear cuenta y aceptar invitación' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Invitación aceptada' })).toBeVisible();

  // En desarrollo, StrictMode repite el efecto y la consulta puede salir dos veces.
  const accepts = publicRequests.filter((request) => request.url().endsWith('/accept/'));
  expect(accepts).toHaveLength(1);
  expect(publicRequests.length).toBeGreaterThanOrEqual(2);
  for (const request of publicRequests) {
    expect(request.method()).toBe('POST');
    expect(request.url()).not.toContain(TOKEN);
    expect(request.headers()['authorization']).toBeUndefined();
    expect((request.postDataJSON() as { token: string }).token).toBe(TOKEN);
  }
  // Ni en el almacenamiento, ni en las cookies, ni en el estado del historial.
  const stored = await page.evaluate<string>(
    'JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage), document.cookie, history.state])',
  );
  expect(stored).not.toContain(TOKEN);
  expect(JSON.stringify(await page.context().storageState())).not.toContain(TOKEN);

  await page.getByRole('button', { name: 'Ir al inicio de sesión' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Acceder' })).toBeVisible();
  await expect(page.getByLabel('Correo electrónico')).toHaveValue('dora@example.com');
});

test('aceptar una invitación: se abre en el idioma del correo (&lang=fr, API simulada)', async ({
  page,
}) => {
  await page.route('**/api/auth/refresh/', (route) =>
    route.fulfill({ status: 401, json: { detail: 'Sin sesión.' } }),
  );
  await page.route('**/api/invitations/lookup/', (route) =>
    route.fulfill({
      status: 200,
      json: {
        company_name: 'Empresa Demo SA',
        email: 'dora@example.com',
        role: 'viewer',
        expires_at: '2026-12-19T08:00:00+00:00',
        account_exists: false,
      },
    }),
  );

  await page.goto(`/invitacion#token=${TOKEN}&lang=fr`);
  await expect(
    page.getByRole('heading', { level: 1, name: 'Accepter l’invitation' }),
  ).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Créer le compte et accepter l’invitation' }),
  ).toBeVisible();
  expect(new URL(page.url()).hash).toBe('');
  await expect(page.locator('html')).toHaveAttribute('lang', 'fr');

  // El selector se mantiene y manda sobre el idioma del enlace.
  await page.getByRole('button', { name: 'Español' }).click();
  await expect(
    page.getByRole('button', { name: 'Crear cuenta y aceptar invitación' }),
  ).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'es');
});

test('fragmento de invitación hostil: primer token, sin rastro en historial ni almacenamiento (API simulada)', async ({
  page,
}) => {
  const OTHER = 'ZzZ_999-otroTokenDistinto0123456789abcd';
  const sent: string[] = [];
  await page.route('**/api/auth/refresh/', (route) =>
    route.fulfill({ status: 401, json: { detail: 'Sin sesión.' } }),
  );
  await page.route('**/api/invitations/lookup/', (route) => {
    sent.push((route.request().postDataJSON() as { token: string }).token);
    return route.fulfill({
      status: 200,
      json: {
        company_name: 'Empresa Demo SA',
        email: 'dora@example.com',
        role: 'viewer',
        expires_at: '2026-12-19T08:00:00+00:00',
        account_exists: false,
      },
    });
  });

  await page.goto('/');
  const before = await page.evaluate<number>('history.length');
  await page.goto(`/invitacion#token=${TOKEN}&token=${OTHER}&lang=__proto__&lang=fr`);
  await expect(
    page.getByRole('button', { name: 'Crear cuenta y aceptar invitación' }),
  ).toBeVisible();
  expect(new URL(page.url()).hash).toBe('');
  expect(sent.length).toBeGreaterThanOrEqual(1);
  expect(new Set(sent)).toEqual(new Set([TOKEN]));
  // goto añade una sola entrada; replaceState no añade otra con el token.
  expect(await page.evaluate<number>('history.length')).toBe(before + 1);
  const stored = await page.evaluate<string>(
    'JSON.stringify([location.href, Object.entries(localStorage), Object.entries(sessionStorage), document.cookie, history.state])',
  );
  expect(stored).not.toContain(TOKEN);
  expect(stored).not.toContain(OTHER);
  // Atrás vuelve a la página anterior, no a una dirección con el token.
  await page.goBack();
  expect(page.url()).not.toContain(TOKEN);
});
