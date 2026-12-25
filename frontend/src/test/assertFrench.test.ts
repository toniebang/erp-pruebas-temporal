import { expect, it } from 'vitest';
import { assertFrench } from './assertFrench';

it('detecta claves sin resolver de los módulos nuevos en atributos accesibles', () => {
  const button = document.createElement('button');
  document.body.append(button);
  try {
    for (const key of ['dashboard.unknown', 'sales.unknown', 'users.unknown']) {
      button.setAttribute('aria-label', key);
      expect(() => assertFrench('prueba')).toThrow(/clave sin traducir/);
    }
  } finally {
    button.remove();
  }
});
