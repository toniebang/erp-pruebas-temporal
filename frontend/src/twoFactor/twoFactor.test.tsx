import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { json, meBody, type RecordedRequest } from '../test/fakeApi';
import { FakeUsers, sampleMembers } from '../test/fakeUsers';
import { renderApp } from '../test/renderApp';

const SECRET = 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP';
const SETUP = {
  secret: SECRET,
  uri: 'otpauth://totp/x',
  qr: Array.from({ length: 21 }, () => '10'.repeat(10) + '1'),
};
const CODES = Array.from(
  { length: 10 },
  (_, i) => `AAAA-BBBB-CCCC-DDD${String.fromCharCode(65 + i)}`,
);
const PENDING = { enabled: false, required: true, deadline: null, setup_required: false };
const noSession = () => json({ detail: 'x', code: 'token_not_valid' }, 401);
const invalidCode = (status: number) => json({ detail: 'x', code: 'invalid_code' }, status);
const sent = (requests: RecordedRequest[], path: string) =>
  requests
    .filter((r) => r.url === `/api${path}`)
    .map((r) => JSON.parse(r.body ?? 'null') as unknown);

type Routes = Parameters<typeof renderApp>[0];

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Segundo paso del inicio de sesión', () => {
  async function passwordStep(routes: Routes) {
    const view = renderApp({
      '/auth/refresh/': noSession,
      '/auth/login/': () => json({ two_factor: { challenge: 'reto-1' } }),
      '/me/': () => json(meBody()),
      ...routes,
    });
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText('Correo electrónico'), 'ana@example.com');
    await user.type(screen.getByLabelText('Contraseña'), 'secreta');
    await user.click(screen.getByRole('button', { name: 'Acceder' }));
    await screen.findByRole('heading', { name: 'Verificación en dos pasos' });
    return { ...view, user };
  }

  it('pide el código, no entra antes y envía si se confía en el dispositivo', async () => {
    const { user, requests } = await passwordStep({
      '/auth/login/verify/': () => json({ access: 'T1' }),
    });
    expect(requests.some((r) => r.url === '/api/me/')).toBe(false);
    expect(screen.getByLabelText('Código de 6 cifras')).toHaveFocus();
    await user.type(screen.getByLabelText('Código de 6 cifras'), ' 123456 ');
    await user.click(screen.getByLabelText('Confiar en este dispositivo'));
    await user.click(screen.getByRole('button', { name: 'Acceder' }));
    expect(await screen.findByRole('navigation', { name: 'Menú principal' })).toBeInTheDocument();
    expect(sent(requests, '/auth/login/verify/')).toEqual([
      { challenge: 'reto-1', code: '123456', remember: true },
    ]);
  });

  it('sin código no envía nada; un código rechazado se puede corregir', async () => {
    const { user, requests } = await passwordStep({
      '/auth/login/verify/': () => invalidCode(401),
    });
    await user.click(screen.getByRole('button', { name: 'Acceder' }));
    expect(screen.getByText('Escribe el código.')).toBeInTheDocument();
    expect(sent(requests, '/auth/login/verify/')).toEqual([]);
    await user.type(screen.getByLabelText('Código de 6 cifras'), '000000');
    await user.click(screen.getByRole('button', { name: 'Acceder' }));
    expect(await screen.findByText(/El código no es válido o ya se ha usado/)).toBeInTheDocument();
    expect(sent(requests, '/auth/login/verify/')).toEqual([
      { challenge: 'reto-1', code: '000000', remember: false },
    ]);
    expect(screen.getByLabelText('Código de 6 cifras')).toHaveAttribute('aria-invalid', 'true');
  });

  it('admite un código de recuperación', async () => {
    const { user, requests } = await passwordStep({
      '/auth/login/verify/': () => json({ access: 'T1' }),
    });
    await user.click(screen.getByRole('button', { name: 'Usar un código de recuperación' }));
    await user.type(screen.getByLabelText('Código de recuperación'), 'AAAA-BBBB-CCCC-DDDD');
    await user.click(screen.getByRole('button', { name: 'Acceder' }));
    await screen.findByRole('navigation', { name: 'Menú principal' });
    expect(sent(requests, '/auth/login/verify/')).toEqual([
      { challenge: 'reto-1', code: 'AAAA-BBBB-CCCC-DDDD', remember: false },
    ]);
  });

  it('si el desafío caduca, vuelve a la contraseña y lo explica', async () => {
    const { user } = await passwordStep({
      '/auth/login/verify/': () => json({ detail: 'x', code: 'challenge_expired' }, 401),
    });
    await user.type(screen.getByLabelText('Código de 6 cifras'), '123456');
    await user.click(screen.getByRole('button', { name: 'Acceder' }));
    expect(await screen.findByText(/Ha pasado demasiado tiempo/)).toBeInTheDocument();
    expect(screen.getByLabelText('Contraseña')).toHaveValue('');
  });

  it('tras demasiados fallos dice cuánto esperar', async () => {
    const { user } = await passwordStep({
      '/auth/login/verify/': () => json({ detail: 'x' }, 429, { 'Retry-After': '900' }),
    });
    await user.type(screen.getByLabelText('Código de 6 cifras'), '123456');
    await user.click(screen.getByRole('button', { name: 'Acceder' }));
    expect(
      await screen.findByText(/Espera 900 segundos.*código de recuperación/),
    ).toBeInTheDocument();
  });
});

describe('Plazo para activarla', () => {
  it('durante el plazo avisa de la fecha y deja trabajar', async () => {
    renderApp({
      '/auth/refresh/': () => json({ access: 'T' }),
      '/me/': () =>
        json({ ...meBody(), two_factor: { ...PENDING, deadline: '2026-12-31T09:00:00+00:00' } }),
    });
    expect(await screen.findByText(/Actívala antes del 31\/12\/2026/)).toBeInTheDocument();
    // Fuera de Inicio, el aviso breve: sin la explicación.
    expect(screen.getByRole('region', { name: 'Refuerza tu seguridad' })).toBeInTheDocument();
    expect(screen.queryByText(/aunque alguien averigüe tu contraseña/)).not.toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: 'Menú principal' })).toBeInTheDocument();
  });

  it('el candado del aviso abre la configuración y se cierra al activarla', async () => {
    let enabled = false;
    const status = () => ({
      ...PENDING,
      enabled,
      setup_required: false,
      deadline: enabled ? null : '2026-12-31T09:00:00+00:00',
    });
    renderApp({
      '/auth/refresh/': () => json({ access: 'T' }),
      '/me/': () => json({ ...meBody(), two_factor: status() }),
      '/auth/2fa/': () => json({ ...status(), recovery_codes_left: 10, trusted_devices: 0 }),
      '/auth/2fa/setup/': () => json(SETUP),
      '/auth/2fa/confirm/': () => {
        enabled = true;
        return json({ recovery_codes: CODES });
      },
    });
    const user = userEvent.setup();
    const card = await screen.findByRole('region', { name: 'Refuerza tu seguridad' });
    const lock = within(card).getByRole('switch', { name: 'Verificación en dos pasos' });
    expect(lock).not.toBeChecked();
    await user.click(lock);
    const dialog = screen.getByRole('dialog');
    // Pulsarlo no lo cierra: solo lo hace la activación confirmada por el servidor.
    expect(lock).not.toBeChecked();
    await user.click(await within(dialog).findByRole('button', { name: 'Empezar' }));
    await user.type(within(dialog).getByLabelText('Tu contraseña'), 'secreta');
    await user.click(within(dialog).getByRole('button', { name: 'Continuar' }));
    await user.type(await within(dialog).findByLabelText('Código de 6 cifras'), '123456');
    await user.click(within(dialog).getByRole('button', { name: 'Activar' }));
    await user.click(await within(dialog).findByRole('button', { name: 'Ya los he guardado' }));
    const done = await screen.findByRole('region', { name: 'Tu cuenta está protegida' });
    expect(within(done).getByRole('switch')).toBeChecked();
    await user.click(within(dialog).getByRole('button', { name: 'Cerrar' }));
    await user.click(screen.getByRole('link', { name: 'Inicio' }));
    expect(screen.queryByText('Tu cuenta está protegida')).not.toBeInTheDocument();
  });

  it('vencido, solo deja configurarla y entra después de guardar los códigos', async () => {
    let enabled = false;
    const { requests } = renderApp({
      '/auth/refresh/': () => json({ access: 'T' }),
      '/me/': () =>
        json({
          ...meBody(),
          two_factor: { ...PENDING, enabled, setup_required: !enabled },
        }),
      '/auth/2fa/setup/': () => json(SETUP),
      '/auth/2fa/confirm/': () => {
        enabled = true;
        return json({ recovery_codes: CODES });
      },
    });
    const user = userEvent.setup();
    expect(await screen.findByText(/el plazo para activarla ha terminado/)).toBeInTheDocument();
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
    await user.type(screen.getByLabelText('Tu contraseña'), 'secreta');
    await user.click(screen.getByRole('button', { name: 'Continuar' }));
    expect(
      await screen.findByRole('img', { name: 'Código QR para la aplicación de códigos' }),
    ).toBeInTheDocument();
    await user.type(screen.getByLabelText('Código de 6 cifras'), '123456');
    await user.click(screen.getByRole('button', { name: 'Activar' }));
    const list = await screen.findByRole('list', { name: 'Códigos de recuperación' });
    expect(
      within(list)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual(CODES);
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Ya los he guardado' }));
    expect(await screen.findByRole('navigation', { name: 'Menú principal' })).toBeInTheDocument();
    expect(sent(requests, '/auth/2fa/setup/')).toEqual([{ password: 'secreta' }]);
    expect(sent(requests, '/auth/2fa/confirm/')).toEqual([{ code: '123456' }]);
  });

  it('si vence con la aplicación abierta, el 403 lleva a configurarla', async () => {
    let expired = false;
    renderApp(
      {
        '/auth/refresh/': () => json({ access: 'T' }),
        '/me/': () => json({ ...meBody(), two_factor: { ...PENDING, setup_required: expired } }),
        '/memberships/': () => {
          expired = true;
          return json({ detail: 'x', code: 'two_factor_setup_required' }, 403);
        },
      },
      '/users',
    );
    expect(await screen.findByText(/el plazo para activarla ha terminado/)).toBeInTheDocument();
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  });
});

describe('Gestión desde Ajustes', () => {
  const details = {
    enabled: true,
    required: false,
    deadline: null,
    setup_required: false,
    recovery_codes_left: 2,
    trusted_devices: 1,
  };

  async function openDialog(routes: Routes) {
    const view = renderApp({
      '/auth/refresh/': () => json({ access: 'T' }),
      '/me/': () => json(meBody()),
      ...routes,
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /^Tu perfil/ }));
    await user.click(screen.getByRole('button', { name: /la verificación en dos pasos$/ }));
    const dialog = screen.getByRole('dialog', { name: 'Verificación en dos pasos' });
    return { ...view, user, dialog };
  }

  it('avisa si quedan pocos códigos; los nuevos no se cierran con Esc', async () => {
    const { user, dialog, requests } = await openDialog({
      '/auth/2fa/': () => json(details),
      '/auth/2fa/recovery-codes/': () => json({ recovery_codes: CODES }),
    });
    expect(await within(dialog).findByText(/Te quedan pocos códigos/)).toBeInTheDocument();
    await user.click(
      within(dialog).getByRole('button', { name: 'Nuevos códigos de recuperación' }),
    );
    await user.type(within(dialog).getByLabelText('Código de 6 cifras'), '123456');
    await user.click(within(dialog).getByRole('button', { name: 'Generar códigos' }));
    expect(await within(dialog).findByText('AAAA-BBBB-CCCC-DDDA')).toBeInTheDocument();
    dialog.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(within(dialog).getByText('AAAA-BBBB-CCCC-DDDA')).toBeInTheDocument();
    expect(sent(requests, '/auth/2fa/recovery-codes/')).toEqual([{ code: '123456' }]);
  });

  it('cambiar de móvil exige contraseña y código, y marca el campo que falla', async () => {
    const { user, dialog, requests } = await openDialog({
      '/auth/2fa/': () => json(details),
      '/auth/2fa/setup/': () => json({ detail: 'x', code: 'invalid_password' }, 400),
    });
    await user.click(await within(dialog).findByRole('button', { name: 'Cambiar de móvil' }));
    const password = within(dialog).getByPlaceholderText('Confirma que eres tú');
    await user.type(password, 'mala');
    expect(password).toHaveAttribute('type', 'password');
    await user.click(within(dialog).getByRole('button', { name: 'Mostrar la contraseña' }));
    expect(password).toHaveAttribute('type', 'text');
    await user.click(within(dialog).getByRole('button', { name: 'Mostrar la contraseña' }));
    expect(password).toHaveAttribute('type', 'password');
    await user.click(within(dialog).getByRole('button', { name: 'Continuar' }));
    expect(within(dialog).getByText('Escribe el código.')).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText('Código de 6 cifras'), '123456');
    await user.click(within(dialog).getByRole('button', { name: 'Continuar' }));
    expect(await within(dialog).findByText('La contraseña no es correcta.')).toBeInTheDocument();
    expect(sent(requests, '/auth/2fa/setup/')).toEqual([{ password: 'mala', code: '123456' }]);
  });

  it('olvida los dispositivos y desactiva si es voluntaria', async () => {
    let state = details;
    const { user, dialog } = await openDialog({
      '/auth/2fa/': () => json(state),
      '/auth/2fa/forget-devices/': () => {
        state = { ...state, trusted_devices: 0 };
        return new Response(null, { status: 204 });
      },
      '/auth/2fa/disable/': () => {
        state = { ...state, enabled: false };
        return new Response(null, { status: 204 });
      },
    });
    await user.click(
      await within(dialog).findByRole('button', { name: 'Olvidar los dispositivos' }),
    );
    expect(await within(dialog).findByText(/Dispositivos olvidados/)).toBeInTheDocument();
    await waitFor(() =>
      expect(
        within(dialog).queryByRole('button', { name: 'Olvidar los dispositivos' }),
      ).not.toBeInTheDocument(),
    );
    const lock = within(dialog).getByRole('switch', { name: 'Verificación en dos pasos' });
    expect(lock).toBeChecked();
    await user.click(lock);
    await user.type(within(dialog).getByLabelText('Código de 6 cifras'), '123456');
    await user.click(within(dialog).getByRole('button', { name: 'Desactivar' }));
    expect(await within(dialog).findByRole('button', { name: 'Empezar' })).toBeInTheDocument();
  });

  it('si el rol la exige, no ofrece desactivarla', async () => {
    const { dialog } = await openDialog({
      '/auth/2fa/': () => json({ ...details, required: true }),
    });
    expect(await within(dialog).findByText(/no se puede desactivar/)).toBeInTheDocument();
    const lock = within(dialog).getByRole('switch', { name: 'Verificación en dos pasos' });
    expect(lock).toBeChecked();
    expect(lock).toBeDisabled();
  });
});

describe('Reinicio por otro administrador', () => {
  it('solo se ofrece a otras personas que la tienen, con confirmación', async () => {
    const fake = new FakeUsers({ members: { '1': sampleMembers() }, invitations: {} });
    const routes = fake.routes();
    const list = routes['/memberships/'];
    const { requests } = renderApp(
      {
        '/auth/refresh/': () => json({ access: 'R1' }),
        ...routes,
        '/memberships/': async (request) => {
          const body = (await list?.(request).json()) as { results: { id: number }[] };
          return json({
            ...body,
            results: body.results.map((m) => ({ ...m, two_factor_enabled: m.id !== 3 })),
          });
        },
        '/memberships/2/reset-two-factor/': () => new Response(null, { status: 204 }),
      },
      '/users',
    );
    const user = userEvent.setup();
    expect(await screen.findByRole('columnheader', { name: '2FA' })).toBeInTheDocument();
    const cell = (name: string, text: string) =>
      within(screen.getByRole('row', { name: new RegExp(name) })).getByRole('img', { name: text });
    expect(cell('Bea Obiang', 'Con verificación en dos pasos')).toBeInTheDocument();
    expect(cell('Carlos Mba', 'Sin verificación en dos pasos')).toBeInTheDocument();
    const reset = (name: string) =>
      screen.queryByRole('button', { name: `Reiniciar la verificación en dos pasos de ${name}` });
    for (const name of ['Ana Nguema', 'Carlos Mba']) {
      await user.click(await screen.findByRole('button', { name: `Acciones de ${name}` }));
      expect(reset(name)).not.toBeInTheDocument();
      await user.keyboard('{Escape}');
    }
    await user.click(screen.getByRole('button', { name: 'Acciones de Bea Obiang' }));
    await user.click(reset('Bea Obiang') as HTMLElement);
    const dialog = screen.getByRole('dialog');
    expect(sent(requests, '/memberships/2/reset-two-factor/')).toEqual([]);
    await user.click(within(dialog).getByRole('button', { name: 'Reiniciar' }));
    expect(
      await screen.findByText('Verificación en dos pasos de Bea Obiang reiniciada.'),
    ).toBeInTheDocument();
    expect(sent(requests, '/memberships/2/reset-two-factor/')).toEqual([{}]);
  });
});
