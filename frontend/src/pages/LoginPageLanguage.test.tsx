import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';
import i18n from '../i18n';
import { LANGUAGE_STORAGE_KEY } from '../i18n/languages';
import { json } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

const noSession = () => json({ detail: 'x', code: 'token_not_valid' }, 401);

afterEach(async () => {
  await i18n.changeLanguage('es');
});

describe('LoginPage: idioma', () => {
  it('cambia a inglés y guarda la elección antes de iniciar sesión', async () => {
    renderApp({ '/auth/refresh/': noSession });
    await screen.findByRole('heading', { name: 'Acceder' });
    await userEvent.setup().click(screen.getByRole('button', { name: 'English' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(screen.getByLabelText('Email address')).toBeInTheDocument();
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe('en');
    expect(document.documentElement.lang).toBe('en');
  });

  it('tiene selector de idioma y cambia a francés antes de iniciar sesión', async () => {
    renderApp({ '/auth/refresh/': noSession });
    await screen.findByRole('heading', { name: 'Acceder' });
    const group = screen.getByRole('group', { name: 'Idioma' });
    expect(group).toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole('button', { name: 'Français' }));
    expect(await screen.findByRole('heading', { name: 'Se connecter' })).toBeInTheDocument();
    expect(screen.getByLabelText('Adresse e-mail')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Français' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe('fr');
    expect(document.documentElement.lang).toBe('fr');
  });
});
