/**
 * Página «Tu empresa» del dominio raíz (D-115) y elección de lo que se abre según la
 * dirección (D-111): en el dominio raíz solo existe esta página, sin inicio de sesión ni
 * llamadas a la API.
 */
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Entry } from '../app/Entry';
import { createServices, servicesForHostname } from '../app/servicesContext';
import i18n from '../i18n';
import { assertFrench } from '../test/assertFrench';
import { CompanyAddressPage } from './CompanyAddressPage';

function fakeLocation(protocol = 'http:', port = '5173') {
  return { protocol, port, assign: vi.fn<(url: string) => void>() };
}

function renderPage(baseDomain = 'localhost', location = fakeLocation()) {
  render(<CompanyAddressPage baseDomain={baseDomain} location={location} />);
  return { location, user: userEvent.setup() };
}

const field = () => screen.getByLabelText('Dirección de tu empresa');
const submit = () => screen.getByRole('button', { name: 'Ir a mi empresa' });

afterEach(async () => {
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('«Tu empresa»: formulario', () => {
  it('pide la dirección completa, con un ejemplo, y los derechos al pie', () => {
    renderPage('ohadaerp.com', fakeLocation('https:', ''));
    expect(screen.getByRole('heading', { level: 1, name: 'Tu empresa' })).toBeInTheDocument();
    expect(field()).toHaveAttribute('placeholder', 'https://mi-empresa.ohadaerp.com');
    expect(screen.getByRole('contentinfo')).toHaveTextContent(
      `© ${String(new Date().getFullYear())} OhadaERP. Todos los derechos reservados.`,
    );
    // Nada de inicio de sesión aquí.
    expect(screen.queryByLabelText('Contraseña')).not.toBeInTheDocument();
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  });

  it('va a <empresa>.<dominio base> conservando el esquema y el puerto', async () => {
    const { location, user } = renderPage();
    await user.type(field(), 'empresa-demo');
    await user.click(submit());
    expect(location.assign).toHaveBeenCalledExactlyOnceWith('http://empresa-demo.localhost:5173/');
    expect(screen.getByRole('button', { name: 'Abriendo la dirección…' })).toBeDisabled();
  });

  it('en producción (https, sin puerto)', async () => {
    const { location, user } = renderPage('ohadaerp.com', fakeLocation('https:', ''));
    await user.type(field(), 'acme');
    await user.keyboard('{Enter}');
    expect(location.assign).toHaveBeenCalledWith('https://acme.ohadaerp.com/');
  });

  it('las mayúsculas se pasan a minúsculas (el backend no distingue en el Host)', async () => {
    const { location, user } = renderPage();
    await user.type(field(), '  Empresa-DEMO ');
    await user.click(submit());
    expect(location.assign).toHaveBeenCalledWith('http://empresa-demo.localhost:5173/');
  });

  it('si se pega la dirección entera, se toma solo la empresa', async () => {
    const { location, user } = renderPage('ohadaerp.com', fakeLocation('https:', ''));
    await user.click(field());
    await user.paste('https://Acme.ohadaerp.com/login');
    await user.click(submit());
    expect(location.assign).toHaveBeenCalledWith('https://acme.ohadaerp.com/');
  });

  it('vacío: pide la dirección, con el foco en el campo, sin redirigir', async () => {
    const { location, user } = renderPage();
    await user.click(submit());
    expect(screen.getByText('Escribe la dirección de tu empresa.')).toBeInTheDocument();
    expect(field()).toHaveAttribute('aria-invalid', 'true');
    expect(field()).toHaveFocus();
    expect(location.assign).not.toHaveBeenCalled();
  });

  it.each(['ab', 'a--b', '-acme', 'acme-', 'empresá', 'acme.otro.com', 'mi empresa'])(
    'formato no válido (%j): explica la regla y no redirige',
    async (value) => {
      const { location, user } = renderPage();
      await user.click(field());
      await user.paste(value);
      await user.click(submit());
      expect(
        screen.getByText(/La dirección no es válida. Escríbela como te la dio tu empresa/),
      ).toBeInTheDocument();
      expect(location.assign).not.toHaveBeenCalled();
    },
  );

  it.each([
    ['41 caracteres', 'a'.repeat(41)],
    ['la dirección entera con 41', `https://${'a'.repeat(41)}.localhost/`],
    ['más de 300 caracteres pegados', 'acme '.repeat(70)],
  ])('demasiado larga (%s): lo dice y no redirige', async (_, value) => {
    const { location, user } = renderPage();
    await user.click(field());
    await user.paste(value);
    await user.click(submit());
    expect(
      screen.getByText(
        'La dirección es demasiado larga: delante de .localhost caben como máximo 40 caracteres.',
      ),
    ).toBeInTheDocument();
    expect(field()).toHaveFocus();
    expect(location.assign).not.toHaveBeenCalled();
  });

  it('sin límite en el campo: lo pegado no se corta (no cambia de empresa)', async () => {
    const { location, user } = renderPage();
    expect(field()).not.toHaveAttribute('maxlength');
    await user.click(field());
    await user.paste(`${' '.repeat(120)}acmecorp`);
    await user.click(submit());
    expect(location.assign).toHaveBeenCalledExactlyOnceWith('http://acmecorp.localhost:5173/');
  });

  it.each(['www', 'api', 'admin', 'login', 'demo', 'Soporte'])(
    'reservado (%j): no es la dirección de ninguna empresa',
    async (value) => {
      const { location, user } = renderPage();
      await user.type(field(), value);
      await user.click(submit());
      expect(
        screen.getByText(`«${value.toLowerCase()}» no es la dirección de ninguna empresa.`, {
          exact: false,
        }),
      ).toBeInTheDocument();
      expect(location.assign).not.toHaveBeenCalled();
    },
  );

  it('tras corregir un error, redirige y quita el mensaje', async () => {
    const { location, user } = renderPage();
    await user.type(field(), 'www');
    await user.click(submit());
    await user.clear(field());
    await user.type(field(), 'acme');
    await user.click(submit());
    expect(screen.queryByText(/no es la dirección de ninguna empresa/)).not.toBeInTheDocument();
    expect(location.assign).toHaveBeenCalledWith('http://acme.localhost:5173/');
  });

  it('en francés, sin textos en español', async () => {
    const { user } = renderPage();
    await user.click(screen.getByRole('button', { name: 'Français' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Votre entreprise' }),
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Aller à mon entreprise' }));
    expect(screen.getByText('Saisissez l’adresse de votre entreprise.')).toBeInTheDocument();
    assertFrench('Tu empresa');
  });
});

describe('Qué se abre según la dirección', () => {
  it.each(['localhost', 'www.localhost', 'api.localhost', 'a.b.localhost', '127.0.0.1'])(
    '%s: ninguna empresa, no se crean servicios (ni cliente de la API)',
    (hostname) => {
      const create = vi.fn(createServices);
      expect(servicesForHostname(hostname, 'localhost', create)).toBeNull();
      expect(create).not.toHaveBeenCalled();
    },
  );

  it('empresa-demo.localhost: servicios de la empresa empresa-demo', () => {
    const services = servicesForHostname('empresa-demo.localhost', 'localhost');
    expect(services?.tenant).toBe('empresa-demo');
    expect(services?.baseDomain).toBe('localhost');
  });

  it('dominio raíz: solo «Tu empresa», sin inicio de sesión y sin ninguna petición', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    render(<Entry services={null} baseDomain="localhost" location={fakeLocation()} />);
    expect(screen.getByRole('heading', { level: 1, name: 'Tu empresa' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Acceder' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Contraseña')).not.toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});
