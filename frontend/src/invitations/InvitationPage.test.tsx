import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { assertFrench } from '../test/assertFrench';
import { defined, json, type RecordedRequest } from '../test/fakeApi';
import { FakeUsers, invitation, sampleMembers } from '../test/fakeUsers';
import { renderApp } from '../test/renderApp';
import { forgetInvitationToken } from './invitationToken';

type Extra = Record<string, (r: RecordedRequest) => Response | Promise<Response>>;

function fakeWithInvitation(options: { accountPassword?: string } = {}) {
  const fake = new FakeUsers({
    members: { '1': sampleMembers() },
    invitations: { '1': [invitation(50, 'dora@example.com', { role: 'accountant' })] },
  });
  if (options.accountPassword) fake.accounts.set('dora@example.com', options.accountPassword);
  return { fake, token: defined(defined(fake.invitations.get('1'))[0]).token };
}

/** Abre `/invitacion` con el fragmento en la dirección real de la página (jsdom). */
function open(fake: FakeUsers, hash: string, extra: Extra = {}) {
  window.history.replaceState(null, '', `/invitacion${hash}`);
  return renderApp(
    // Sin sesión: el refresh responde 401, como un visitante.
    { '/auth/refresh/': () => json({ detail: 'Sin sesión.' }, 401), ...fake.routes(), ...extra },
    '/invitacion',
  );
}

const publicCalls = (requests: RecordedRequest[]) =>
  requests.filter((r) => r.url.startsWith('/api/invitations/'));

let consoleCalls: unknown[][] = [];
beforeEach(() => {
  consoleCalls = [];
  for (const method of ['log', 'info', 'warn', 'error', 'debug'] as const) {
    vi.spyOn(console, method).mockImplementation((...args: unknown[]) => {
      consoleCalls.push(args);
    });
  }
});

afterEach(async () => {
  vi.restoreAllMocks();
  forgetInvitationToken();
  window.history.replaceState(null, '', '/');
  sessionStorage.clear();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

/** El token no aparece en la dirección, el almacenamiento, la caché, el DOM ni la consola. */
function expectTokenNowhere(token: string, services: ReturnType<typeof renderApp>['services']) {
  expect(window.location.href).not.toContain(token);
  expect(window.location.hash).toBe('');
  const stored = [
    ...Object.keys(localStorage).map((key) => `${key}=${localStorage.getItem(key) ?? ''}`),
    ...Object.keys(sessionStorage).map((key) => `${key}=${sessionStorage.getItem(key) ?? ''}`),
    document.cookie,
  ].join('\n');
  expect(stored).not.toContain(token);
  const cache = JSON.stringify([
    services.queryClient
      .getQueryCache()
      .getAll()
      .map((q) => [q.queryKey, q.state.data]),
    services.queryClient
      .getMutationCache()
      .getAll()
      .map((m) => m.state.variables),
  ]);
  expect(cache).not.toContain(token);
  expect(document.body.innerHTML).not.toContain(token);
  expect(JSON.stringify(consoleCalls)).not.toContain(token);
}

describe('Aceptar la invitación: el token', () => {
  it('sale de la dirección en el primer render y solo viaja en el cuerpo de la consulta', async () => {
    const { fake, token } = fakeWithInvitation();
    const { requests, services } = open(fake, `#token=${token}`);
    // Antes de esperar nada: la dirección ya no lo lleva.
    expect(window.location.hash).toBe('');
    expect(window.location.pathname).toBe('/invitacion');
    expect(await screen.findByText(/Te han invitado a Alfa SA con el rol Contador/)).toBeVisible();
    const lookup = defined(publicCalls(requests)[0]);
    expect(lookup.url).toBe('/api/invitations/lookup/');
    expect(lookup.method).toBe('POST');
    expect(JSON.parse(defined(lookup.body))).toEqual({ token });
    expect(lookup.headers).not.toHaveProperty('authorization');
    expect(requests.every((r) => !r.url.includes(token))).toBe(true);
    expectTokenNowhere(token, services);
  });

  it('se muestra aunque la sesión aún se esté comprobando (refresh sin responder)', async () => {
    const { fake, token } = fakeWithInvitation();
    open(fake, `#token=${token}`, {
      '/auth/refresh/': () => new Promise<Response>(() => undefined),
    });
    expect(window.location.hash).toBe('');
    // Ya en el primer render: la página, no la pantalla de carga de la sesión.
    expect(screen.getByRole('heading', { level: 1, name: 'Aceptar la invitación' })).toBeVisible();
    expect(await screen.findByLabelText('Nombre completo')).toBeInTheDocument();
  });

  it('se muestra también con una sesión abierta, sin el menú de la aplicación', async () => {
    const { fake, token } = fakeWithInvitation();
    open(fake, `#token=${token}`, { '/auth/refresh/': () => json({ access: 'R1' }) });
    expect(await screen.findByText(/Te han invitado a Alfa SA/)).toBeVisible();
    expect(screen.queryByRole('navigation', { name: 'Menú principal' })).not.toBeInTheDocument();
  });

  it('sin token en el enlace lo explica y no consulta nada', async () => {
    const { fake } = fakeWithInvitation();
    const { requests } = open(fake, '');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Falta la invitación' }),
    ).toBeVisible();
    expect(
      screen.getByText(/pide al administrador de la empresa una invitación nueva/),
    ).toBeVisible();
    expect(publicCalls(requests)).toHaveLength(0);
  });

  it('un token mal formado tampoco se consulta y sale de la dirección', async () => {
    const { fake } = fakeWithInvitation();
    const { requests } = open(fake, '#token=<script>');
    expect(window.location.hash).toBe('');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Falta la invitación' }),
    ).toBeVisible();
    expect(publicCalls(requests)).toHaveLength(0);
  });

  it('caducada, usada o desconocida: invitación no válida, pedir otra al administrador', async () => {
    const { fake, token } = fakeWithInvitation();
    defined(defined(fake.invitations.get('1'))[0]).expires_at = new Date(
      Date.now() - 1,
    ).toISOString();
    open(fake, `#token=${token}`);
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Invitación no válida' }),
    ).toBeVisible();
    expect(
      screen.getByText(/Pide al administrador de la empresa que te envíe una invitación nueva/),
    ).toBeVisible();
  });

  it('sin conexión al consultar: lo dice y «Reintentar» vuelve a consultar', async () => {
    const { fake, token } = fakeWithInvitation();
    let fail = true;
    const routes = fake.routes();
    const { requests } = open(fake, `#token=${token}`, {
      '/invitations/lookup/': (request) => {
        if (fail) return Promise.reject(new TypeError('Failed to fetch'));
        return defined(routes['/invitations/lookup/'])(request);
      },
    });
    expect(await screen.findByText(/No hay conexión con el servidor/)).toBeVisible();
    fail = false;
    await userEvent.setup().click(screen.getByRole('button', { name: 'Reintentar' }));
    expect(await screen.findByText(/Te han invitado a Alfa SA/)).toBeVisible();
    expect(publicCalls(requests)).toHaveLength(2);
  });
});

describe('Aceptar la invitación: sin cuenta previa', () => {
  it('pide nombre, contraseña y confirmación; al aceptar lleva al login con el email puesto', async () => {
    const { fake, token } = fakeWithInvitation();
    const { requests, services } = open(fake, `#token=${token}`);
    const user = userEvent.setup();
    expect(await screen.findByText(/Todavía no tienes cuenta en OhadaERP/)).toBeVisible();
    expect(screen.getByLabelText('Email')).toHaveValue('dora@example.com');
    expect(screen.getByLabelText('Email')).toHaveAttribute('readonly');
    // Validación en el navegador: sin petición.
    await user.click(screen.getByRole('button', { name: 'Crear cuenta y aceptar invitación' }));
    expect(screen.getByLabelText('Nombre completo')).toHaveAccessibleDescription(
      'Escribe tu nombre completo.',
    );
    expect(screen.getByLabelText('Nombre completo')).toHaveFocus();
    await user.type(screen.getByLabelText('Nombre completo'), 'Dora Ela');
    await user.type(screen.getByLabelText('Contraseña'), 'corta');
    await user.click(screen.getByRole('button', { name: 'Crear cuenta y aceptar invitación' }));
    expect(screen.getByLabelText('Contraseña')).toHaveAccessibleDescription(
      /usa al menos 12 caracteres/,
    );
    await user.clear(screen.getByLabelText('Contraseña'));
    await user.type(screen.getByLabelText('Contraseña'), 'una contraseña larga');
    await user.type(screen.getByLabelText('Repite la contraseña'), 'otra contraseña larga');
    // Cada campo tiene su ojito: ver uno no descubre el otro.
    const [showPassword] = screen.getAllByRole('button', { name: 'Mostrar la contraseña' });
    await user.click(defined(showPassword));
    expect(screen.getByLabelText('Contraseña')).toHaveAttribute('type', 'text');
    expect(screen.getByLabelText('Repite la contraseña')).toHaveAttribute('type', 'password');
    await user.click(screen.getByRole('button', { name: 'Crear cuenta y aceptar invitación' }));
    expect(screen.getByLabelText('Repite la contraseña')).toHaveAccessibleDescription(
      'Las contraseñas no coinciden. Escribe la misma en los dos campos.',
    );
    expect(publicCalls(requests)).toHaveLength(1);

    await user.clear(screen.getByLabelText('Repite la contraseña'));
    await user.type(screen.getByLabelText('Repite la contraseña'), 'una contraseña larga');
    await user.click(screen.getByRole('button', { name: 'Crear cuenta y aceptar invitación' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Invitación aceptada' }),
    ).toBeVisible();
    expect(screen.getByText(/Ya tienes acceso a Alfa SA con el rol Contador/)).toBeVisible();
    const accept = defined(publicCalls(requests)[1]);
    expect(accept.url).toBe('/api/invitations/accept/');
    expect(JSON.parse(defined(accept.body))).toEqual({
      token,
      password: 'una contraseña larga',
      full_name: 'Dora Ela',
    });
    expect(accept.headers).not.toHaveProperty('authorization');
    expectTokenNowhere(token, services);

    await user.click(screen.getByRole('button', { name: 'Ir al inicio de sesión' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Acceder' })).toBeVisible();
    expect(screen.getByLabelText('Correo electrónico')).toHaveValue('dora@example.com');
  });

  it('una contraseña rechazada por el servidor se explica bajo el campo', async () => {
    const { fake, token } = fakeWithInvitation();
    open(fake, `#token=${token}`);
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Nombre completo'), 'Dora Ela');
    await user.type(screen.getByLabelText('Contraseña'), '123456789012');
    await user.type(screen.getByLabelText('Repite la contraseña'), '123456789012');
    await user.click(screen.getByRole('button', { name: 'Crear cuenta y aceptar invitación' }));
    await waitFor(() =>
      expect(screen.getByLabelText('Contraseña')).toHaveAccessibleDescription(
        /no cumple los requisitos de seguridad/,
      ),
    );
    expect(screen.getByLabelText('Contraseña')).toHaveAccessibleDescription(
      /completamente numérica/,
    );
  });

  it('el límite de intentos (429) se dice con la espera', async () => {
    const { fake, token } = fakeWithInvitation();
    open(fake, `#token=${token}`, {
      '/invitations/accept/': () => json({ detail: 'Demasiadas.' }, 429, { 'Retry-After': '30' }),
    });
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Nombre completo'), 'Dora Ela');
    await user.type(screen.getByLabelText('Contraseña'), 'una contraseña larga');
    await user.type(screen.getByLabelText('Repite la contraseña'), 'una contraseña larga');
    await user.click(screen.getByRole('button', { name: 'Crear cuenta y aceptar invitación' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Espera 30 segundos');
  });

  it('invitation_retry: vuelve a consultar y avisa', async () => {
    const { fake, token } = fakeWithInvitation();
    const { requests } = open(fake, `#token=${token}`, {
      '/invitations/accept/': () =>
        json({ detail: 'La invitación ha cambiado…', code: 'invitation_retry' }, 400),
    });
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Nombre completo'), 'Dora Ela');
    await user.type(screen.getByLabelText('Contraseña'), 'una contraseña larga');
    await user.type(screen.getByLabelText('Repite la contraseña'), 'una contraseña larga');
    await user.click(screen.getByRole('button', { name: 'Crear cuenta y aceptar invitación' }));
    expect(
      await screen.findByText(/La invitación ha cambiado mientras se procesaba/),
    ).toBeVisible();
    await waitFor(() =>
      expect(publicCalls(requests).filter((r) => r.url.endsWith('/lookup/'))).toHaveLength(2),
    );
  });

  it('si caduca mientras se rellena, pasa a «Invitación no válida»', async () => {
    const { fake, token } = fakeWithInvitation();
    open(fake, `#token=${token}`);
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Nombre completo'), 'Dora Ela');
    defined(defined(fake.invitations.get('1'))[0]).revoked = true;
    await user.type(screen.getByLabelText('Contraseña'), 'una contraseña larga');
    await user.type(screen.getByLabelText('Repite la contraseña'), 'una contraseña larga');
    await user.click(screen.getByRole('button', { name: 'Crear cuenta y aceptar invitación' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Invitación no válida' }),
    ).toBeVisible();
  });
});

describe('Aceptar la invitación: con cuenta previa', () => {
  it('pide solo la contraseña; una errónea se explica bajo el campo', async () => {
    const { fake, token } = fakeWithInvitation({ accountPassword: 'la buena contraseña' });
    const { requests } = open(fake, `#token=${token}`);
    const user = userEvent.setup();
    expect(
      await screen.findByText('Ya tienes cuenta en OhadaERP: confirma con tu contraseña.'),
    ).toBeVisible();
    expect(screen.queryByLabelText('Nombre completo')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Repite la contraseña')).not.toBeInTheDocument();
    const password = screen.getByLabelText('Tu contraseña de OhadaERP');
    expect(password).toHaveAttribute('autocomplete', 'current-password');
    await user.type(password, 'mala');
    await user.click(screen.getByRole('button', { name: 'Aceptar invitación' }));
    await waitFor(() =>
      expect(password).toHaveAccessibleDescription(
        /La contraseña no es correcta o tu cuenta no está activa/,
      ),
    );
    await user.clear(password);
    await user.type(password, 'la buena contraseña');
    await user.click(screen.getByRole('button', { name: 'Aceptar invitación' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Invitación aceptada' }),
    ).toBeVisible();
    const last = defined(publicCalls(requests).at(-1));
    expect(JSON.parse(defined(last.body))).toEqual({ token, password: 'la buena contraseña' });
  });

  it('en francés', async () => {
    await i18n.changeLanguage('fr');
    const { fake, token } = fakeWithInvitation({ accountPassword: 'x' });
    open(fake, `#token=${token}`);
    expect(
      await screen.findByText(
        'Vous avez déjà un compte OhadaERP : confirmez avec votre mot de passe.',
      ),
    ).toBeVisible();
    expect(screen.getByText(/avec le rôle Comptable/)).toBeVisible();
    assertFrench('aceptación de la invitación');
  });
});
