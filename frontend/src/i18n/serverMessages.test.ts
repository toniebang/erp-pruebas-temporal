import { afterEach, describe, expect, it } from 'vitest';
import { parseEntryErrors } from '../api/entryContract';
import { initI18n } from './index';
import english from './server.en.json';
import { serverForm, serverMessage } from './serverMessages';

afterEach(() => {
  initI18n('es');
});

it('avisa del saldo desactualizado en el idioma de la pantalla', () => {
  const message = 'El saldo ha cambiado. Recarga el asiento antes de corregirlo.';
  initI18n('fr');
  expect(serverMessage(message)).toContain('Le solde a changé');
  initI18n('en');
  expect(serverMessage(message)).toContain('The balance has changed');
});

describe('mensajes de la API en inglés', () => {
  it('conserva los valores dinámicos de cada plantilla', () => {
    initI18n('en');
    for (const [source, translation] of Object.entries(english)) {
      const fill = (text: string) => {
        let index = 0;
        return text.replaceAll('{}', () => String(++index));
      };
      expect(serverMessage(fill(source)), source).toBe(fill(translation));
    }
  });

  it('asigna el campo antes de traducir la línea del asiento', () => {
    initI18n('en');
    const parsed = parseEntryErrors({ detail: 'Línea 2: la cuenta 411 está desactivada.' });
    expect(serverForm(parsed).lines[1]?.account).toBe('Account 411 is inactive.');
  });

  it('respeta los datos del proveedor y conserva mensajes desconocidos', () => {
    const message = 'Hay otro borrador (id 8) del mismo proveedor con el número «$&-23».';
    initI18n('en');
    expect(serverMessage(message)).toBe(
      'Another draft (ID 8) for this supplier has number “$&-23”.',
    );
    expect(serverMessage('Otro motivo.')).toBe('Otro motivo.');
    initI18n('es');
    expect(serverMessage(message)).toBe(message);
  });
});
