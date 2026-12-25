import type { TFunction } from 'i18next';

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+$/;

/**
 * Email que trae la navegación (p. ej. tras aceptar una invitación), en el estado del
 * historial: nunca en la URL. Solo un texto razonable; cualquier otra cosa se ignora.
 */
export function emailFromState(state: unknown): string {
  if (typeof state !== 'object' || state === null || !('email' in state)) return '';
  const email = state.email;
  return typeof email === 'string' && email.length <= 254 ? email : '';
}

/** Qué falla en el email escrito (sin espacios alrededor), o null. */
export function emailProblem(email: string, t: TFunction): string | null {
  if (email === '') return t('login.errors.emailRequired');
  return EMAIL_PATTERN.test(email) ? null : t('login.errors.emailInvalid');
}
