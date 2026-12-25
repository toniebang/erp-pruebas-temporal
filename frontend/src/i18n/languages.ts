export const LANGUAGES = ['es', 'fr', 'en'] as const;
export type Language = (typeof LANGUAGES)[number];
export const DEFAULT_LANGUAGE: Language = 'es';
/** El idioma se recuerda en localStorage (no es un dato sensible). */
export const LANGUAGE_STORAGE_KEY = 'ohadaerp.language';

export function isLanguage(value: unknown): value is Language {
  return typeof value === 'string' && (LANGUAGES as readonly string[]).includes(value);
}

/** Idioma de la interfaz a partir de un código ("fr", "fr-FR"…); por defecto, español. */
export function asLanguage(value: string | null | undefined): Language {
  const base = value?.split('-')[0]?.toLowerCase();
  return isLanguage(base) ? base : DEFAULT_LANGUAGE;
}
