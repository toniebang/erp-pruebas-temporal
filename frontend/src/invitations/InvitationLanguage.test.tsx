import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';
import i18n from '../i18n';
import { LANGUAGE_STORAGE_KEY } from '../i18n/languages';
import { defined, json } from '../test/fakeApi';
import { FakeUsers, invitation, sampleMembers } from '../test/fakeUsers';
import { renderApp } from '../test/renderApp';
import { forgetInvitationToken } from './invitationToken';

/** D-193: la página de la invitación se abre en el idioma del correo (`&lang=`). */

function fakeWithInvitation() {
  const fake = new FakeUsers({
    members: { '1': sampleMembers() },
    invitations: { '1': [invitation(50, 'dora@example.com', { role: 'accountant' })] },
  });
  return { fake, token: defined(defined(fake.invitations.get('1'))[0]).token };
}

function open(fake: FakeUsers, hash: string) {
  window.history.replaceState(null, '', `/invitacion${hash}`);
  return renderApp(
    { '/auth/refresh/': () => json({ detail: 'Sin sesión.' }, 401), ...fake.routes() },
    '/invitacion',
  );
}

afterEach(async () => {
  forgetInvitationToken();
  window.history.replaceState(null, '', '/');
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Aceptar la invitación: idioma del enlace', () => {
  it('con &lang=fr se abre en francés, lo recuerda y quita el fragmento de la dirección', async () => {
    const { fake, token } = fakeWithInvitation();
    open(fake, `#token=${token}&lang=fr`);
    expect(window.location.hash).toBe('');
    expect(window.location.href).not.toContain('lang=');
    // El token sigue leyéndose con `&lang=` detrás: la consulta llega y se ve el formulario.
    expect(
      await screen.findByRole('button', { name: 'Créer le compte et accepter l’invitation' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1, name: 'Accepter l’invitation' })).toBeVisible();
    expect(document.documentElement.lang).toBe('fr');
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe('fr');
    // El selector sigue y marca el idioma del enlace.
    expect(screen.getByRole('button', { name: 'Français' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('con el idioma delante del token también funciona (&lang=en)', async () => {
    const { fake, token } = fakeWithInvitation();
    open(fake, `#lang=en&token=${token}`);
    expect(
      await screen.findByRole('button', { name: 'Create account and accept invitation' }),
    ).toBeInTheDocument();
    expect(document.documentElement.lang).toBe('en');
  });

  it.each(['xx', 'FR', 'fr-FR', '', '<img src=x onerror=alert(1)>', 'es%22%3E'])(
    'un lang desconocido («%s») se ignora y la página sigue en el idioma de antes',
    async (lang) => {
      const { fake, token } = fakeWithInvitation();
      open(fake, `#token=${token}&lang=${encodeURIComponent(lang)}`);
      expect(
        await screen.findByRole('button', { name: 'Crear cuenta y aceptar invitación' }),
      ).toBeInTheDocument();
      expect(i18n.language).toBe('es');
      expect(document.documentElement.lang).toBe('es');
      expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBeNull();
      expect(window.location.hash).toBe('');
      expect(document.body.innerHTML).not.toContain('onerror');
    },
  );

  it('sin lang, el idioma elegido antes en este navegador no cambia', async () => {
    await i18n.changeLanguage('en');
    const { fake, token } = fakeWithInvitation();
    open(fake, `#token=${token}`);
    expect(
      await screen.findByRole('button', { name: 'Create account and accept invitation' }),
    ).toBeInTheDocument();
    expect(i18n.language).toBe('en');
  });

  it('un lang válido sin token tampoco rompe nada: la página dice que falta la invitación', async () => {
    const { fake } = fakeWithInvitation();
    open(fake, '#lang=fr');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Invitation introuvable' }),
    ).toBeVisible();
    expect(window.location.hash).toBe('');
  });

  it('si después se elige otro idioma en el selector, manda esa elección', async () => {
    const { fake, token } = fakeWithInvitation();
    open(fake, `#token=${token}&lang=fr`);
    await screen.findByRole('button', { name: 'Créer le compte et accepter l’invitation' });
    await userEvent.setup().click(screen.getByRole('button', { name: 'Español' }));
    expect(
      await screen.findByRole('button', { name: 'Crear cuenta y aceptar invitación' }),
    ).toBeInTheDocument();
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe('es');
    // Nada vuelve a poner el idioma del enlace (ni un nuevo render ni la consulta).
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(i18n.language).toBe('es');
  });

  it.each([
    [
      'token repetido',
      (t: string) => `#token=${t}&token=ZzZ_999-otroTokenDistinto0123456789abcd&lang=fr`,
    ],
    ['lang repetido', (t: string) => `#token=${t}&lang=fr&lang=en`],
    ['lang delante', (t: string) => `#lang=fr&token=${t}`],
    ['clave codificada', (t: string) => `#token=${t}&%6Cang=fr`],
  ])(
    'fragmento hostil (%s): se usa el primer token, en francés, y el token no queda en almacenamiento ni historial',
    async (_label, hashFor) => {
      const { fake, token } = fakeWithInvitation();
      const historyLength = window.history.length;
      open(fake, hashFor(token));
      expect(
        await screen.findByRole('button', { name: 'Créer le compte et accepter l’invitation' }),
      ).toBeInTheDocument();
      expect(window.location.href).not.toContain(token);
      expect(window.location.hash).toBe('');
      // replaceState: no añade entradas al historial ni deja el token en su estado.
      expect(window.history.length).toBe(historyLength);
      expect(JSON.stringify(window.history.state ?? null)).not.toContain(token);
      const stored = JSON.stringify([
        Object.entries(localStorage),
        Object.entries(sessionStorage),
        document.cookie,
      ]);
      expect(stored).not.toContain(token);
      expect(document.body.innerHTML).not.toContain(token);
    },
  );

  it.each(['__proto__', 'constructor', 'fr%00', 'toString'])(
    'lang=%s no cambia el idioma ni contamina nada',
    async (lang) => {
      const { fake, token } = fakeWithInvitation();
      open(fake, `#token=${token}&lang=${lang}`);
      expect(
        await screen.findByRole('button', { name: 'Crear cuenta y aceptar invitación' }),
      ).toBeInTheDocument();
      expect(i18n.language).toBe('es');
      expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBeNull();
      expect(document.documentElement.lang).toBe('es');
    },
  );

  it('un fragmento enorme no rompe la página: dice que falta la invitación y lo quita', async () => {
    const { fake } = fakeWithInvitation();
    open(fake, `#token=${'A'.repeat(200_000)}&lang=fr`);
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Invitation introuvable' }),
    ).toBeVisible();
    expect(window.location.hash).toBe('');
    expect(window.location.href.length).toBeLessThan(200);
  });

  it('el idioma del enlace se aplica en el acto, sin esperar a la consulta ni a un velo', async () => {
    const { fake, token } = fakeWithInvitation();
    open(fake, `#token=${token}&lang=fr`);
    await waitFor(() => expect(i18n.language).toBe('fr'));
    expect(screen.getByRole('heading', { level: 1, name: 'Accepter l’invitation' })).toBeVisible();
  });
});
