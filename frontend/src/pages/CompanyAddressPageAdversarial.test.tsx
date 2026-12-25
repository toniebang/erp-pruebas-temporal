/**
 * «Tu empresa» (D-115) con entradas hostiles pegadas por el usuario, envíos repetidos y
 * el dominio raíz sin peticiones a la API, sea cual sea la dirección que no es de una
 * empresa.
 */
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { Entry } from '../app/Entry';
import { createServices, servicesForHostname } from '../app/servicesContext';
import { CompanyAddressPage } from './CompanyAddressPage';

function fakeLocation(protocol = 'https:', port = '') {
  return { protocol, port, assign: vi.fn<(url: string) => void>() };
}

function renderPage(baseDomain = 'ohadaerp.com', location = fakeLocation()) {
  render(<CompanyAddressPage baseDomain={baseDomain} location={location} />);
  return { location, user: userEvent.setup() };
}

const field = () => screen.getByLabelText('Dirección de tu empresa');
const submit = () => screen.getByRole('button', { name: 'Ir a mi empresa' });

describe('«Tu empresa»: pegar entradas hostiles nunca redirige fuera de <sub>.<base>', () => {
  it.each([
    'javascript:alert(1)',
    'JaVaScRiPt:alert(document.cookie)',
    'data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==',
    '//evil.com',
    '\\\\evil.com',
    '/\\evil.com',
    'https://evil.com',
    'https://acme.ohadaerp.com@evil.com',
    'https://evil.com\\@acme.ohadaerp.com',
    'acme.ohadaerp.com.evil.com',
    'acme.ohadaerp.com.',
    'acme.ohadaerp.com.ohadaerp.com',
    '\u0430cme', // a cirílica
    'xn--acme-9za',
    'acme\u202E',
    'acme\u200B',
    'a b',
    '<script>alert(1)</script>',
    "acme' onmouseover='alert(1)",
  ])('%j: error de formato o vacío, sin redirección', async (value) => {
    const { location, user } = renderPage();
    await user.click(field());
    await user.paste(value);
    await user.click(submit());
    expect(location.assign).not.toHaveBeenCalled();
    expect(field()).toHaveAttribute('aria-invalid', 'true');
    // El mensaje repite lo escrito como texto, nunca como HTML.
    expect(document.querySelector('script, img')).toBeNull();
  });

  it('Enter y clic seguidos: una sola redirección', async () => {
    const { location, user } = renderPage();
    await user.type(field(), 'acme');
    await user.keyboard('{Enter}');
    await user.keyboard('{Enter}');
    const busy = screen.getByRole('button', { name: 'Abriendo la dirección…' });
    expect(busy).toBeDisabled();
    await user.click(busy);
    expect(location.assign).toHaveBeenCalledExactlyOnceWith('https://acme.ohadaerp.com/');
  });

  it.each([
    ['http:', '5173', 'http://acme.ohadaerp.com:5173/'],
    ['https:', '8443', 'https://acme.ohadaerp.com:8443/'],
    ['https:', '', 'https://acme.ohadaerp.com/'],
  ])('esquema %s y puerto %j de la página: se conservan', async (protocol, port, expected) => {
    const { location, user } = renderPage('ohadaerp.com', fakeLocation(protocol, port));
    await user.click(field());
    // El puerto pegado en la dirección no cuenta: manda el de la página.
    await user.paste('http://acme.ohadaerp.com:9999/');
    await user.click(submit());
    expect(location.assign).toHaveBeenCalledExactlyOnceWith(expected);
  });

  // Corregido (antes DEFECTO BAJA, `it.fails`): el maxLength del campo cortaba lo pegado
  // antes de quitar los espacios («85 espacios + acmecorp» → acme). Ya no hay maxLength.
  it('el límite de longitud del campo no convierte lo pegado en otra empresa', async () => {
    const { location, user } = renderPage('localhost', fakeLocation('http:', '5173'));
    await user.click(field());
    // Espacios delante (copiado de un documento) y una dirección válida que queda cortada.
    await user.paste(`${' '.repeat(85)}acmecorp`);
    await user.click(submit());
    const calls = location.assign.mock.calls.map(([url]) => url);
    expect(calls).not.toContain('http://acme.localhost:5173/');
  });
});

describe('Dominio raíz y direcciones que no son de una empresa: cero peticiones a /api/', () => {
  it.each([
    'localhost',
    'LOCALHOST',
    'www.localhost',
    'a.b.localhost',
    'acme.localhost.',
    '127.0.0.1',
    '[::1]',
    'xn--80ak6aa92e.localhost',
    'evil.com',
    'acme.localhost.evil.com',
  ])('%s: solo «Tu empresa», sin cliente de la API ni fetch', async (hostname) => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    const create = vi.fn(createServices);
    const services = servicesForHostname(hostname, 'localhost', create);
    expect(services).toBeNull();
    expect(create).not.toHaveBeenCalled();
    const location = fakeLocation('http:', '5173');
    render(<Entry services={services} baseDomain="localhost" location={location} />);
    expect(screen.getByRole('heading', { level: 1, name: 'Tu empresa' })).toBeInTheDocument();
    const user = userEvent.setup();
    await user.type(field(), 'www');
    await user.click(submit());
    await user.clear(field());
    await user.type(field(), 'acme');
    await user.click(submit());
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(location.assign).toHaveBeenCalledExactlyOnceWith('http://acme.localhost:5173/');
  });
});
