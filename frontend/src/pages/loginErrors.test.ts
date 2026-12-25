import { describe, expect, it } from 'vitest';
import { ApiError } from '../api/errors';
import i18n from '../i18n';
import { loginErrorMessage } from './loginErrors';

const t = i18n.t.bind(i18n);
const limited = (seconds: number | null) =>
  loginErrorMessage(new ApiError('rateLimited', { status: 429, retryAfterSeconds: seconds }), t);

describe('login: espera del Retry-After en el mensaje', () => {
  it('segundos razonables: los dice; 0 cuenta como 1', () => {
    expect(limited(30)).toBe(
      'Demasiados intentos. Espera 30 segundos antes de volver a intentarlo.',
    );
    expect(limited(0)).toBe('Demasiados intentos. Espera 1 segundo antes de volver a intentarlo.');
  });

  it('más de una hora (o un valor absurdo): «más tarde», no un número enorme', () => {
    expect(limited(3601)).toBe('Demasiados intentos. Vuelve a intentarlo más tarde.');
    expect(limited(1e23)).toBe('Demasiados intentos. Vuelve a intentarlo más tarde.');
  });
});
