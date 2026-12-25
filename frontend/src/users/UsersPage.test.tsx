import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { assertFrench } from '../test/assertFrench';
import { defined, json, type RecordedRequest, type TestCompanyId } from '../test/fakeApi';
import { FakeUsers, invitation, member, sampleMembers } from '../test/fakeUsers';
import { renderApp } from '../test/renderApp';

type Extra = Record<string, (r: RecordedRequest) => Response | Promise<Response>>;

function fakeFor(options: { anaRole?: 'admin' | 'accountant' | 'viewer' } = {}) {
  const members = sampleMembers();
  if (options.anaRole) defined(members[0]).role = options.anaRole;
  return new FakeUsers({
    members: { '1': members, '3': [member(30, 'ana@example.com', 'accountant')] },
    invitations: {
      '1': [
        invitation(50, 'dora@example.com', { role: 'accountant', invited_by: 'ana@example.com' }),
      ],
    },
  });
}

function setup(fake: FakeUsers, path = '/users', extra: Extra = {}, company: TestCompanyId = '1') {
  return renderApp(
    { '/auth/refresh/': () => json({ access: 'R1' }), ...fake.routes(), ...extra },
    path,
    { company },
  );
}

const membersTable = () => screen.findByRole('table', { name: 'Usuarios con acceso a la empresa' });
const invitationsTable = () => screen.findByRole('table', { name: 'Invitaciones pendientes' });

async function openActions(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.click(screen.getByRole('button', { name: 'Acciones de ' + name }));
}

it('ofrece un solo botón por fila y permite cerrar las acciones sin cambios', async () => {
  const { requests } = setup(fakeFor());
  const user = userEvent.setup();
  const row = rowOf(await membersTable(), 'Bea Obiang');
  const button = within(row).getByRole('button');
  expect(button).toHaveAccessibleName('Acciones de Bea Obiang');
  await user.click(button);
  expect(screen.getByRole('button', { name: 'Cambiar el rol de Bea Obiang' })).toHaveFocus();
  await user.keyboard('{ArrowDown}');
  expect(screen.getByRole('button', { name: 'Retirar el acceso de Bea Obiang' })).toHaveFocus();
  await user.keyboard('{Escape}');
  expect(button).toHaveFocus();
  expect(button).toHaveAttribute('aria-expanded', 'false');
  await user.click(button);
  await user.click(document.body);
  expect(button).toHaveAttribute('aria-expanded', 'false');
  expect(writes(requests)).toHaveLength(0);
});

function rowOf(table: HTMLElement, text: string): HTMLElement {
  return defined(
    within(table)
      .getAllByRole('row')
      .find((row) => row.textContent.includes(text)),
  );
}

const writes = (requests: RecordedRequest[]) =>
  requests.filter((r) => r.method !== 'GET' && !r.url.includes('/auth/'));

afterEach(async () => {
  if (i18n.language !== 'es') {
    await act(async () => {
      await i18n.changeLanguage('es');
    });
  }
});

describe('Usuarios: acceso a la pantalla', () => {
  it('el administrador la ve en el menú y en el buscador Ctrl K', async () => {
    setup(fakeFor(), '/ledger');
    const user = userEvent.setup();
    const link = await screen.findByRole('link', { name: 'Usuarios' });
    await user.click(screen.getByRole('button', { name: /Buscar/ }));
    const dialog = screen.getByRole('dialog', { name: 'Buscar' });
    await user.type(within(dialog).getByRole('searchbox'), 'usu');
    const results = within(dialog).getByRole('list', { name: 'Pantallas' });
    expect(
      within(results)
        .getAllByRole('link')
        .map((a) => a.textContent),
    ).toEqual(['Usuarios']);
    await user.click(within(results).getByRole('link', { name: 'Usuarios' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Usuarios' })).toBeInTheDocument();
    expect(link).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('el buscador encuentra pantallas sin tener en cuenta acentos ni mayúsculas', async () => {
    setup(fakeFor(), '/ledger');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /Buscar/ }));
    const dialog = screen.getByRole('dialog', { name: 'Buscar' });
    await user.type(within(dialog).getByRole('searchbox'), 'PERIODOS');
    expect(within(dialog).getByRole('link', { name: 'Periodos y cierres' })).toBeInTheDocument();
    await user.clear(within(dialog).getByRole('searchbox'));
    await user.type(within(dialog).getByRole('searchbox'), 'zzz');
    expect(
      within(dialog).getByText('Ninguna pantalla coincide con lo escrito.'),
    ).toBeInTheDocument();
  });

  it('un contador no la ve en el menú ni en el buscador, y la dirección lleva al inicio', async () => {
    const fake = fakeFor();
    const { requests } = setup(fake, '/users', {}, '3');
    await screen.findByRole('navigation', { name: 'Menú principal' });
    expect(screen.queryByRole('link', { name: 'Usuarios' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { level: 1, name: 'Usuarios' })).not.toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /Buscar/ }));
    await user.type(screen.getByRole('searchbox'), 'usu');
    expect(screen.getByText('Ninguna pantalla coincide con lo escrito.')).toBeInTheDocument();
    expect(requests.some((r) => r.url.includes('/memberships/'))).toBe(false);
  });
});

describe('Usuarios: lista de miembros', () => {
  it('muestra nombre, email, rol, último acceso, estado y la marca «Tú»', async () => {
    setup(fakeFor());
    const table = await membersTable();
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((h) => h.textContent),
    ).toEqual(['Nombre', 'Email', 'Rol', 'Último acceso', 'Estado', '2FA', 'Acciones']);
    const ana = rowOf(table, 'ana@example.com');
    expect(ana).toHaveTextContent('Ana Nguema');
    expect(ana).toHaveTextContent('Tú');
    expect(ana).toHaveTextContent('Administrador');
    // 09:30 UTC = 10:30 en Malabo.
    expect(ana).toHaveTextContent('15/12/2026');
    expect(ana).toHaveTextContent('10:30');
    expect(rowOf(table, 'bea@example.com')).not.toHaveTextContent('Tú');
    expect(rowOf(table, 'bea@example.com')).toHaveTextContent('Contador');
    const carlos = rowOf(table, 'carlos@example.com');
    expect(carlos).toHaveTextContent('Consulta');
    expect(carlos).toHaveTextContent('Nunca');
    expect(carlos).toHaveTextContent('Usuario desactivado');
    expect(screen.getByText(/la cuenta está desactivada en OhadaERP/)).toBeInTheDocument();
    expect(screen.getByText('3 usuarios con acceso.')).toBeInTheDocument();
  });

  it('un nombre con controles bidi se muestra sin ellos', async () => {
    const fake = fakeFor();
    defined(defined(fake.members.get('1'))[1]).full_name = 'Bea‮ Obiang';
    setup(fake);
    const table = await membersTable();
    expect(rowOf(table, 'bea@example.com').textContent).not.toContain('‮');
  });
});

describe('Usuarios: cambiar el rol', () => {
  it('cambia el rol de otra persona tras confirmar', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await membersTable();
    await openActions(user, 'Bea Obiang');
    await user.click(screen.getByRole('button', { name: 'Cambiar el rol de Bea Obiang' }));
    const dialog = screen.getByRole('dialog', { name: 'Cambiar el rol de Bea Obiang' });
    expect(dialog).toHaveTextContent('Rol actual: Contador.');
    expect(within(dialog).queryByText(/Vas a dejar de ser administrador/)).not.toBeInTheDocument();
    // Mismo rol: no se envía nada.
    await user.click(within(dialog).getByRole('button', { name: 'Cambiar rol' }));
    expect(within(dialog).getByText('Elige un rol distinto del actual.')).toBeInTheDocument();
    expect(writes(requests)).toHaveLength(0);
    await user.selectOptions(within(dialog).getByLabelText('Nuevo rol'), 'viewer');
    await user.click(within(dialog).getByRole('button', { name: 'Cambiar rol' }));
    expect(await screen.findByText('Rol de Bea Obiang cambiado a Consulta.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    const patch = defined(writes(requests)[0]);
    expect(patch.method).toBe('PATCH');
    expect(patch.url).toBe('/api/memberships/2/');
    expect(JSON.parse(defined(patch.body))).toEqual({ role: 'viewer' });
    await waitFor(async () =>
      expect(rowOf(await membersTable(), 'bea@example.com')).toHaveTextContent('Consulta'),
    );
  });

  it('avisa al administrador que se quita su propio rol y traduce last_admin', async () => {
    setup(fakeFor());
    const user = userEvent.setup();
    await membersTable();
    await openActions(user, 'Ana Nguema');
    await user.click(screen.getByRole('button', { name: 'Cambiar el rol de Ana Nguema' }));
    const dialog = screen.getByRole('dialog', { name: 'Cambiar el rol de Ana Nguema' });
    await user.selectOptions(within(dialog).getByLabelText('Nuevo rol'), 'accountant');
    expect(within(dialog).getByRole('note')).toHaveTextContent(
      'perderás el acceso a esta pantalla',
    );
    await user.click(within(dialog).getByRole('button', { name: 'Cambiar rol' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'La empresa debe conservar al menos un administrador activo. Nombra antes administrador a otra persona',
    );
    expect(dialog).toBeInTheDocument();
  });

  it('tras quitarse el rol de administrador, concilia /me/ y la pantalla desaparece', async () => {
    const fake = fakeFor();
    defined(defined(fake.members.get('1'))[1]).role = 'admin';
    const { requests } = setup(fake);
    const user = userEvent.setup();
    await membersTable();
    const meCalls = () => requests.filter((r) => r.url === '/api/me/').length;
    const before = meCalls();
    await openActions(user, 'Ana Nguema');
    await user.click(screen.getByRole('button', { name: 'Cambiar el rol de Ana Nguema' }));
    const dialog = screen.getByRole('dialog', { name: 'Cambiar el rol de Ana Nguema' });
    await user.selectOptions(within(dialog).getByLabelText('Nuevo rol'), 'accountant');
    await user.click(within(dialog).getByRole('button', { name: 'Cambiar rol' }));
    await waitFor(() =>
      expect(screen.queryByRole('link', { name: 'Usuarios' })).not.toBeInTheDocument(),
    );
    expect(meCalls()).toBeGreaterThan(before);
    expect(screen.queryByRole('heading', { level: 1, name: 'Usuarios' })).not.toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Usuarios con acceso a la empresa' })).toBeNull();
  });
});

describe('Usuarios: retirar el acceso', () => {
  it('explica que el historial se conserva y retira el acceso tras confirmar', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await membersTable();
    await openActions(user, 'Bea Obiang');
    await user.click(screen.getByRole('button', { name: 'Retirar el acceso de Bea Obiang' }));
    const dialog = screen.getByRole('dialog', { name: 'Retirar el acceso de Bea Obiang' });
    expect(dialog).toHaveTextContent(
      'Bea Obiang (bea@example.com) dejará de poder entrar en Alfa SA',
    );
    expect(dialog).toHaveTextContent('Su historial se conserva');
    expect(within(dialog).queryByRole('note')).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Retirar acceso' }));
    expect(await screen.findByText('Acceso de Bea Obiang retirado.')).toBeInTheDocument();
    const del = defined(writes(requests)[0]);
    expect(del.method).toBe('DELETE');
    expect(del.url).toBe('/api/memberships/2/');
    await waitFor(async () =>
      expect((await membersTable()).textContent).not.toContain('bea@example.com'),
    );
  });

  it('«Cancelar» cierra sin escribir', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await membersTable();
    await openActions(user, 'Bea Obiang');
    await user.click(screen.getByRole('button', { name: 'Retirar el acceso de Bea Obiang' }));
    await user.click(screen.getByRole('button', { name: 'Cancelar' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(writes(requests)).toHaveLength(0);
  });

  it('el único administrador no puede irse (last_admin)', async () => {
    setup(fakeFor());
    const user = userEvent.setup();
    await membersTable();
    await openActions(user, 'Ana Nguema');
    await user.click(screen.getByRole('button', { name: 'Retirar el acceso de Ana Nguema' }));
    const dialog = screen.getByRole('dialog', { name: 'Retirar el acceso de Ana Nguema' });
    expect(within(dialog).getByRole('note')).toHaveTextContent(
      'Te vas a retirar el acceso a ti mismo',
    );
    await user.click(within(dialog).getByRole('button', { name: 'Retirar acceso' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'debe conservar al menos un administrador activo',
    );
  });

  it('al retirarse el propio acceso, la sesión pasa a «sin acceso a esta empresa»', async () => {
    const fake = fakeFor();
    defined(defined(fake.members.get('1'))[1]).role = 'admin';
    setup(fake);
    const user = userEvent.setup();
    await membersTable();
    await openActions(user, 'Ana Nguema');
    await user.click(screen.getByRole('button', { name: 'Retirar el acceso de Ana Nguema' }));
    await user.click(screen.getByRole('button', { name: 'Retirar acceso' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'No tienes acceso a esta empresa' }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'Menú principal' })).not.toBeInTheDocument();
  });
});

describe('Usuarios: invitaciones', () => {
  it('lista las pendientes con email, rol, quién la envió y caducidad', async () => {
    setup(fakeFor());
    const table = await invitationsTable();
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((h) => h.textContent),
    ).toEqual(['Email', 'Rol', 'Enviada por', 'Caduca', 'Acciones']);
    const row = rowOf(table, 'dora@example.com');
    expect(row).toHaveTextContent('Contador');
    expect(row).toHaveTextContent('ana@example.com');
  });

  it('sin pendientes lo dice', async () => {
    const fake = fakeFor();
    fake.invitations.set('1', []);
    setup(fake);
    expect(await screen.findByText('No hay invitaciones pendientes.')).toBeInTheDocument();
  });

  it('invita con email, rol e idioma (por defecto el de la interfaz) y la muestra', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await invitationsTable();
    await user.click(screen.getByRole('button', { name: 'Invitar usuario' }));
    const dialog = screen.getByRole('dialog', { name: 'Invitar usuario' });
    expect(within(dialog).getByLabelText('Idioma del correo')).toHaveValue('es');
    expect(within(dialog).getByLabelText('Rol')).toHaveValue('viewer');
    expect(
      within(within(dialog).getByLabelText('Rol'))
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Contador', 'Consulta', 'Recursos Humanos']);
    // Vacío: error bajo el campo, sin petición.
    await user.click(within(dialog).getByRole('button', { name: 'Enviar invitación' }));
    expect(within(dialog).getByText(/Escribe el email de la persona/)).toBeInTheDocument();
    expect(writes(requests)).toHaveLength(0);
    await user.type(within(dialog).getByLabelText('Email'), 'eva@example.com');
    await user.selectOptions(within(dialog).getByLabelText('Rol'), 'accountant');
    await user.selectOptions(within(dialog).getByLabelText('Idioma del correo'), 'fr');
    await user.click(within(dialog).getByRole('button', { name: 'Enviar invitación' }));
    expect(
      await screen.findByText(/Invitación creada para eva@example.com\. Caduca el/),
    ).toBeInTheDocument();
    const post = defined(writes(requests)[0]);
    expect(post.url).toBe('/api/invitations/');
    expect(JSON.parse(defined(post.body))).toEqual({
      email: 'eva@example.com',
      role: 'accountant',
      language: 'fr',
    });
    await waitFor(async () =>
      expect(rowOf(await invitationsTable(), 'eva@example.com')).toHaveTextContent('Contador'),
    );
  });

  it('en francés el idioma del correo por defecto es el francés', async () => {
    await i18n.changeLanguage('fr');
    setup(fakeFor());
    const user = userEvent.setup();
    await screen.findByRole('table', { name: 'Invitations en attente' });
    await user.click(screen.getByRole('button', { name: 'Inviter un utilisateur' }));
    expect(screen.getByLabelText('Langue de l’e-mail')).toHaveValue('fr');
    assertFrench('pantalla de usuarios con el diálogo de invitar');
  });

  it.each([
    ['bea@example.com', 'Esa persona ya tiene acceso a esta empresa.'],
    ['dora@example.com', 'Ya hay una invitación pendiente para ese email.'],
  ])('error con campo bajo el email: %s', async (email, message) => {
    setup(fakeFor());
    const user = userEvent.setup();
    await invitationsTable();
    await user.click(screen.getByRole('button', { name: 'Invitar usuario' }));
    const dialog = screen.getByRole('dialog', { name: 'Invitar usuario' });
    await user.type(within(dialog).getByLabelText('Email'), email);
    await user.click(within(dialog).getByRole('button', { name: 'Enviar invitación' }));
    const field = within(dialog).getByLabelText('Email');
    await waitFor(() => expect(field).toHaveAttribute('aria-invalid', 'true'));
    expect(field).toHaveAccessibleDescription(
      new RegExp(message.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')),
    );
    expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument();
    // Lo escrito se conserva al cerrar y volver a abrir.
    await user.click(within(dialog).getByRole('button', { name: 'Cancelar' }));
    await user.click(screen.getByRole('button', { name: 'Invitar usuario' }));
    expect(screen.getByLabelText('Email')).toHaveValue(email);
  });

  it('el tope de pendientes y el 429 se explican en el diálogo', async () => {
    const fake = fakeFor();
    fake.maxPending = 1;
    setup(fake);
    const user = userEvent.setup();
    await invitationsTable();
    await user.click(screen.getByRole('button', { name: 'Invitar usuario' }));
    const dialog = screen.getByRole('dialog', { name: 'Invitar usuario' });
    await user.type(within(dialog).getByLabelText('Email'), 'eva@example.com');
    await user.click(within(dialog).getByRole('button', { name: 'Enviar invitación' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'demasiadas invitaciones pendientes',
    );
  });

  it('429 al invitar: aviso de esperar', async () => {
    setup(fakeFor(), '/users', {
      '/invitations/': (request) =>
        request.method === 'POST'
          ? json({ detail: 'Demasiadas peticiones.' }, 429, { 'Retry-After': '60' })
          : json({ count: 0, next: null, previous: null, results: [] }),
    });
    const user = userEvent.setup();
    await screen.findByText('No hay invitaciones pendientes.');
    await user.click(screen.getByRole('button', { name: 'Invitar usuario' }));
    const dialog = screen.getByRole('dialog', { name: 'Invitar usuario' });
    await user.type(within(dialog).getByLabelText('Email'), 'eva@example.com');
    await user.click(within(dialog).getByRole('button', { name: 'Enviar invitación' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Demasiadas operaciones o invitaciones seguidas',
    );
  });

  it('avisa si el envío del enlace vigente no está confirmado', async () => {
    const fake = fakeFor();
    defined(fake.invitations.get('1')?.[0]).last_sent_at = null;
    setup(fake);
    const row = rowOf(await invitationsTable(), 'dora@example.com');
    expect(within(row).getByText(/Envío sin confirmar/)).toBeVisible();
  });

  it('reenvía tras confirmar y dice la nueva caducidad', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await invitationsTable();
    await openActions(user, 'dora@example.com');
    await user.click(
      screen.getByRole('button', { name: 'Reenviar la invitación a dora@example.com' }),
    );
    const dialog = screen.getByRole('dialog', {
      name: 'Reenviar la invitación a dora@example.com',
    });
    expect(dialog).toHaveTextContent('El enlace anterior dejará de valer.');
    await user.click(within(dialog).getByRole('button', { name: 'Reenviar invitación' }));
    expect(
      await screen.findByText(/Enlace renovado para dora@example\.com\. Caduca el/),
    ).toBeInTheDocument();
    const post = defined(writes(requests)[0]);
    expect(post.url).toBe('/api/invitations/50/resend/');
    expect(JSON.parse(defined(post.body))).toEqual({});
  });

  it('cancela tras confirmar («Mantener la invitación» no escribe)', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await invitationsTable();
    await openActions(user, 'dora@example.com');
    await user.click(
      screen.getByRole('button', { name: 'Cancelar la invitación a dora@example.com' }),
    );
    await user.click(screen.getByRole('button', { name: 'Mantener la invitación' }));
    expect(writes(requests)).toHaveLength(0);
    await openActions(user, 'dora@example.com');
    await user.click(
      screen.getByRole('button', { name: 'Cancelar la invitación a dora@example.com' }),
    );
    const dialog = screen.getByRole('dialog', {
      name: 'Cancelar la invitación a dora@example.com',
    });
    await user.click(within(dialog).getByRole('button', { name: 'Cancelar invitación' }));
    expect(await screen.findByText('Invitación a dora@example.com cancelada.')).toBeInTheDocument();
    expect(defined(writes(requests)[0]).method).toBe('DELETE');
    expect(await screen.findByText('No hay invitaciones pendientes.')).toBeInTheDocument();
  });

  it('un doble clic en «Enviar invitación» envía una sola petición', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await invitationsTable();
    await user.click(screen.getByRole('button', { name: 'Invitar usuario' }));
    const dialog = screen.getByRole('dialog', { name: 'Invitar usuario' });
    await user.type(within(dialog).getByLabelText('Email'), 'eva@example.com');
    const submit = within(dialog).getByRole('button', { name: 'Enviar invitación' });
    fireEvent.click(submit);
    fireEvent.click(submit);
    await screen.findByText(/Invitación creada para eva@example.com/);
    expect(writes(requests).filter((r) => r.url === '/api/invitations/')).toHaveLength(1);
  });
});

describe('Usuarios: topes de envío y avisos del backend', () => {
  it('reenviar demasiado pronto: el motivo traducido en el diálogo', async () => {
    const fake = fakeFor();
    const latest = defined(defined(fake.invitations.get('1'))[0]);
    fake.now = () => Date.parse(latest.created_at) + 1000;
    setup(fake, '/users');
    const user = userEvent.setup();
    await invitationsTable();
    await openActions(user, 'dora@example.com');
    await user.click(
      screen.getByRole('button', { name: 'Reenviar la invitación a dora@example.com' }),
    );
    await user.click(screen.getByRole('button', { name: 'Reenviar invitación' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Espera un minuto desde el último intento antes de reenviar la invitación.',
    );
  });

  it('invalid_email del servidor va bajo el campo email', async () => {
    setup(fakeFor(), '/users', {
      '/invitations/': (request) =>
        request.method === 'POST'
          ? json({ detail: 'El email no es válido.', code: 'invalid_email', field: 'email' }, 400)
          : json({ count: 0, next: null, previous: null, results: [] }),
    });
    const user = userEvent.setup();
    await screen.findByText('No hay invitaciones pendientes.');
    await user.click(screen.getByRole('button', { name: 'Invitar usuario' }));
    const dialog = screen.getByRole('dialog', { name: 'Invitar usuario' });
    await user.type(within(dialog).getByLabelText('Email'), 'eva@ejemplo');
    await user.click(within(dialog).getByRole('button', { name: 'Enviar invitación' }));
    await waitFor(() =>
      expect(within(dialog).getByLabelText('Email')).toHaveAccessibleDescription(
        /El email no es válido\. Revisa que tenga la forma/,
      ),
    );
  });

  it('al quitar el rol a otro administrador se avisa de que sus invitaciones se cancelan', async () => {
    const fake = fakeFor();
    defined(defined(fake.members.get('1'))[1]).role = 'admin';
    setup(fake);
    const user = userEvent.setup();
    await membersTable();
    await openActions(user, 'Bea Obiang');
    await user.click(screen.getByRole('button', { name: 'Cambiar el rol de Bea Obiang' }));
    const dialog = screen.getByRole('dialog', { name: 'Cambiar el rol de Bea Obiang' });
    expect(within(dialog).queryByText(/invitaciones pendientes que envió/)).toBeNull();
    await user.selectOptions(within(dialog).getByLabelText('Nuevo rol'), 'viewer');
    expect(
      within(dialog).getByText('Las invitaciones pendientes que envió esta persona se cancelarán.'),
    ).toBeInTheDocument();
    expect(within(dialog).queryByRole('note')).not.toBeInTheDocument();
  });
});

describe('Usuarios: errores de carga', () => {
  it('si la lista falla, lo dice con «Reintentar»', async () => {
    setup(fakeFor(), '/users', {
      '/memberships/': () => json({ detail: 'Error interno del servidor.' }, 500),
    });
    expect(await screen.findByText('No se han podido cargar los usuarios.')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Reintentar' }).length).toBeGreaterThan(0);
  });
});

describe('Usuarios: estado de conexión (D-195)', () => {
  const SERVER_NOW = '2026-12-19T10:15:00Z';

  /** Ana (la sesión) y una persona por estado, con la hora del servidor fijada. */
  function presenceFake() {
    const fake = new FakeUsers({
      members: {
        '1': [
          // Su actividad registrada es antigua: aun así figura en línea (es quien mira).
          member(1, 'ana@example.com', 'admin', {
            full_name: 'Ana Nguema',
            last_seen_at: '2026-12-18T08:00:00Z',
          }),
          member(2, 'bea@example.com', 'accountant', {
            last_seen_at: '2026-12-19T10:10:00Z',
            has_open_session: true,
          }),
          member(3, 'carlos@example.com', 'viewer', {
            user_is_active: false,
            last_seen_at: '2026-12-19T10:14:00Z',
            has_open_session: true,
          }),
          member(4, 'dora@example.com', 'viewer', {
            last_seen_at: '2026-12-19T10:09:59Z',
            has_open_session: true,
          }),
          member(5, 'eva@example.com', 'viewer', { last_seen_at: '2026-12-16T10:15:00Z' }),
          member(6, 'fede@example.com', 'viewer', { last_login_at: '2026-12-10T10:15:00Z' }),
          member(7, 'gus@example.com', 'viewer'),
        ],
      },
    });
    fake.now = () => Date.parse(SERVER_NOW);
    return fake;
  }

  /** Celda «Estado» de la fila de un email. */
  async function statusOf(email: string): Promise<HTMLElement> {
    const table = await screen.findByRole('table', { name: i18n.t('users.members.caption') });
    const headers = within(table)
      .getAllByRole('columnheader')
      .map((h) => h.textContent);
    const index = headers.indexOf(i18n.t('users.members.columns.status'));
    return defined(within(rowOf(table, email)).getAllByRole('cell')[index]);
  }

  afterEach(() => {
    vi.useRealTimers();
  });

  it('muestra en línea, sesión abierta, visto hace… y nunca, con la hora del servidor', async () => {
    // El reloj del navegador va dos años adelantado: no debe cambiar nada.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2028-06-01T12:00:00Z'));
    setup(presenceFake());

    const ana = await statusOf('ana@example.com');
    expect(ana).toHaveTextContent(/^En línea$/);
    expect(ana.querySelector('[title]')).toBeNull();

    // Exactamente 5 minutos: en línea, con la última actividad exacta (11:10 en Malabo).
    const bea = await statusOf('bea@example.com');
    expect(within(bea).getByText('En línea')).toBeInTheDocument();
    expect(bea.querySelector('[title]')).toHaveAttribute(
      'title',
      'Última actividad: 19/12/2026, 11:10',
    );
    expect(bea).toHaveTextContent('(Última actividad: 19/12/2026, 11:10)');

    // 5 minutos y 1 segundo con sesión abierta: punto gris y «Sesión abierta».
    const dora = await statusOf('dora@example.com');
    expect(within(dora).getByText('Sesión abierta')).toBeInTheDocument();
    expect(within(dora).queryByText('En línea')).not.toBeInTheDocument();

    expect(await statusOf('eva@example.com')).toHaveTextContent(/^Visto hace 3 días/);
    // Sin actividad registrada: el último acceso.
    const fede = await statusOf('fede@example.com');
    expect(fede).toHaveTextContent(/^Visto hace 9 días/);
    expect(fede.querySelector('[title]')).toHaveAttribute(
      'title',
      'Último acceso: 10/12/2026, 11:15',
    );
    expect(await statusOf('gus@example.com')).toHaveTextContent(/^Nunca$/);

    // Cuenta desactivada: la etiqueta de siempre, sin estado de conexión.
    const carlos = await statusOf('carlos@example.com');
    expect(carlos).toHaveTextContent(/^Usuario desactivado$/);

    // El punto es decorativo: el significado va en el texto.
    for (const cell of [ana, bea, dora]) {
      for (const dot of cell.querySelectorAll('[aria-hidden="true"]')) {
        expect(dot.textContent).toBe('');
      }
    }
    expect(screen.getByText(/«En línea»: tiene la sesión abierta/)).toBeInTheDocument();
  });

  it('quien cierra sesión pasa a «Visto hace…» al pulsar «Actualizar», sin recargar la página', async () => {
    const fake = presenceFake();
    setup(fake);
    expect(await statusOf('bea@example.com')).toHaveTextContent(/^En línea/);

    // Bea cierra sesión: su actividad sigue siendo reciente, pero ya no tiene sesión.
    const bea = defined(fake.members.get('1')?.find((raw) => raw.email === 'bea@example.com'));
    bea.has_open_session = false;
    const refresh = screen.getByRole('button', { name: 'Actualizar' });
    expect(refresh).toHaveAttribute('title', 'Actualizar');
    expect(refresh).toHaveTextContent(/^$/);
    await userEvent.click(refresh);

    await waitFor(async () => {
      expect(await statusOf('bea@example.com')).toHaveTextContent(/^Visto hace 5 minutos/);
    });
    expect(screen.getByRole('button', { name: 'Actualizar' })).toBeEnabled();
  });

  it('en francés', async () => {
    await i18n.changeLanguage('fr');
    setup(presenceFake());
    expect(await statusOf('bea@example.com')).toHaveTextContent(/^En ligne/);
    expect(await statusOf('dora@example.com')).toHaveTextContent(/^Session ouverte/);
    expect(await statusOf('eva@example.com')).toHaveTextContent(/^Vu il y a 3 jours/);
    expect(await statusOf('gus@example.com')).toHaveTextContent(/^Jamais$/);
    expect(await statusOf('carlos@example.com')).toHaveTextContent(/^Utilisateur désactivé$/);
  });
});
