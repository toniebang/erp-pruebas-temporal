import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  captureInvitationToken,
  capturedInvitationLanguage,
  forgetInvitationToken,
  languageFromHash,
  tokenFromHash,
  type UrlWindow,
} from './invitationToken';

const TOKEN = 'AbC_123-def456ghi789jkl012mno345pqr678stu9';

function fakeWindow(hash: string, state: unknown = { idx: 3, key: 'k' }) {
  const replaceState = vi.fn();
  const win: UrlWindow = {
    location: { hash, pathname: '/invitacion', search: '?x=1' },
    history: { replaceState, state },
  };
  return { win, replaceState };
}

afterEach(() => forgetInvitationToken());

describe('token de la invitación en el fragmento', () => {
  it('lee #token=… con el formato del backend', () => {
    expect(tokenFromHash(`#token=${TOKEN}`)).toBe(TOKEN);
    expect(tokenFromHash(`token=${TOKEN}`)).toBe(TOKEN);
  });

  it.each(['', '#', '#token=', '#token=corto', `#token=${TOKEN}!`, `#otro=${TOKEN}`])(
    'rechaza «%s»',
    (hash) => {
      expect(tokenFromHash(hash)).toBeNull();
    },
  );

  it('lo quita de la dirección en el acto, conservando ruta, consulta y estado del historial', () => {
    const { win, replaceState } = fakeWindow(`#token=${TOKEN}`);
    expect(captureInvitationToken(win)).toBe(TOKEN);
    expect(replaceState).toHaveBeenCalledTimes(1);
    expect(replaceState).toHaveBeenCalledWith({ idx: 3, key: 'k' }, '', '/invitacion?x=1');
  });

  it('una segunda lectura (modo estricto) devuelve el mismo sin tocar la dirección', () => {
    captureInvitationToken(fakeWindow(`#token=${TOKEN}`).win);
    const again = fakeWindow('');
    expect(captureInvitationToken(again.win)).toBe(TOKEN);
    expect(again.replaceState).not.toHaveBeenCalled();
  });

  it('un fragmento mal formado también se quita y no deja el token anterior', () => {
    captureInvitationToken(fakeWindow(`#token=${TOKEN}`).win);
    const bad = fakeWindow('#token=corto');
    expect(captureInvitationToken(bad.win)).toBeNull();
    expect(bad.replaceState).toHaveBeenCalledWith(expect.anything(), '', '/invitacion?x=1');
  });

  it('se olvida al terminar', () => {
    captureInvitationToken(fakeWindow(`#token=${TOKEN}`).win);
    forgetInvitationToken();
    expect(captureInvitationToken(fakeWindow('').win)).toBeNull();
  });
});

describe('idioma del enlace de invitación (D-193)', () => {
  it('lee el token aunque lleve &lang= detrás o delante', () => {
    expect(tokenFromHash(`#token=${TOKEN}&lang=fr`)).toBe(TOKEN);
    expect(tokenFromHash(`#lang=fr&token=${TOKEN}`)).toBe(TOKEN);
  });

  it.each([
    ['#token=x&lang=es', 'es'],
    ['#token=x&lang=fr', 'fr'],
    ['lang=en', 'en'],
  ] as const)('acepta «%s»', (hash, expected) => {
    expect(languageFromHash(hash)).toBe(expected);
  });

  it.each([
    '',
    '#token=x',
    '#lang=',
    '#lang=xx',
    '#lang=FR',
    '#lang=fr-FR',
    '#lang=es%3Cscript%3E',
  ])('ignora «%s»', (hash) => {
    expect(languageFromHash(hash)).toBeNull();
  });

  it('se guarda con el token, se quita de la dirección y se olvida con él', () => {
    const { win, replaceState } = fakeWindow(`#token=${TOKEN}&lang=fr`);
    expect(captureInvitationToken(win)).toBe(TOKEN);
    expect(capturedInvitationLanguage()).toBe('fr');
    expect(replaceState).toHaveBeenCalledWith(expect.anything(), '', '/invitacion?x=1');
    // Una segunda lectura (modo estricto) conserva el idioma.
    captureInvitationToken(fakeWindow('').win);
    expect(capturedInvitationLanguage()).toBe('fr');
    forgetInvitationToken();
    expect(capturedInvitationLanguage()).toBeNull();
  });

  it('un enlace nuevo sin idioma no hereda el del anterior', () => {
    captureInvitationToken(fakeWindow(`#token=${TOKEN}&lang=fr`).win);
    captureInvitationToken(fakeWindow(`#token=${TOKEN}`).win);
    expect(capturedInvitationLanguage()).toBeNull();
  });
});

describe('fragmento de invitación hostil', () => {
  const OTHER = 'ZzZ_999-otroTokenDistinto0123456789abcd';

  it('parámetros repetidos: manda el primero, de forma determinista', () => {
    expect(languageFromHash(`#token=${TOKEN}&lang=fr&lang=en`)).toBe('fr');
    expect(languageFromHash(`#token=${TOKEN}&lang=xx&lang=fr`)).toBeNull();
    expect(tokenFromHash(`#token=${TOKEN}&token=${OTHER}&lang=fr`)).toBe(TOKEN);
    // Un primer token mal formado no se «arregla» con el segundo.
    expect(tokenFromHash(`#token=corto&token=${TOKEN}`)).toBeNull();
  });

  it('#?token=… vale como #token=… (URLSearchParams quita el «?» inicial): inocuo, mismo formato exigido', () => {
    expect(tokenFromHash(`#?token=${TOKEN}`)).toBe(TOKEN);
    expect(tokenFromHash('#?token=corto')).toBeNull();
  });

  it('una clave codificada en porcentaje (%6Cang) es la misma clave y solo admite idiomas válidos', () => {
    expect(languageFromHash(`#token=${TOKEN}&%6Cang=fr`)).toBe('fr');
    expect(languageFromHash(`#token=${TOKEN}&%6Cang=%66%72%00`)).toBeNull();
  });

  it.each([
    'fr%00',
    'fr%0A',
    'fr+',
    '+fr',
    'fr%20',
    '__proto__',
    'constructor',
    'toString',
    'hasOwnProperty',
    'es,fr',
    '%E0%A4%A',
  ])('lang=%s se ignora', (lang) => {
    expect(languageFromHash(`#token=${TOKEN}&lang=${lang}`)).toBeNull();
  });

  it.each([
    `#token=${TOKEN}%00`,
    `#token=%20${TOKEN}`,
    `#token=${TOKEN}+`,
    `#token=${TOKEN}%0A`,
    `##token=${TOKEN}`,
    `#token[]=${TOKEN}`,
    `#__proto__=${TOKEN}`,
    `#token=${'A'.repeat(129)}`,
    '#token=%E0%A4%A',
  ])('token hostil «%s» se rechaza', (hash) => {
    expect(tokenFromHash(hash)).toBeNull();
  });

  it('un fragmento enorme no rompe ni tarda: sin token válido y sin idioma', () => {
    const huge = `#token=${'A'.repeat(500_000)}&lang=${'f'.repeat(500_000)}`;
    const started = performance.now();
    expect(tokenFromHash(huge)).toBeNull();
    expect(languageFromHash(huge)).toBeNull();
    const { win, replaceState } = fakeWindow(huge);
    expect(captureInvitationToken(win)).toBeNull();
    expect(capturedInvitationLanguage()).toBeNull();
    expect(replaceState).toHaveBeenCalledWith(expect.anything(), '', '/invitacion?x=1');
    expect(performance.now() - started).toBeLessThan(2000);
  });

  it('sin token pero con lang: no hay token, el idioma se lee y el fragmento se quita igual', () => {
    const { win, replaceState } = fakeWindow('#lang=fr');
    expect(captureInvitationToken(win)).toBeNull();
    expect(capturedInvitationLanguage()).toBe('fr');
    expect(replaceState).toHaveBeenCalledTimes(1);
  });

  it('la dirección que queda nunca lleva el token ni el idioma, sea cual sea el fragmento', () => {
    for (const hash of [
      `#token=${TOKEN}&token=${OTHER}&lang=fr`,
      `#lang=fr&token=${TOKEN}`,
      `#%74oken=${TOKEN}`,
    ]) {
      const { win, replaceState } = fakeWindow(hash, { usr: null });
      captureInvitationToken(win);
      const [state, , url] = replaceState.mock.calls[0] as [unknown, string, string];
      expect(url).toBe('/invitacion?x=1');
      expect(JSON.stringify(state)).not.toContain(TOKEN);
    }
  });
});
