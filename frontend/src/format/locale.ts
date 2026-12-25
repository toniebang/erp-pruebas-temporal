import type { Language } from '../i18n/languages';

/**
 * Locale de Intl para cada idioma de la interfaz. Guinea Ecuatorial (GQ) por defecto.
 * POR VERIFICAR: cuando exista la configuración de formato de la empresa, el locale
 * saldrá de ella y no solo del idioma.
 */
const INTL_LOCALES: Record<Language, string> = {
  es: 'es-GQ',
  fr: 'fr-GQ',
  en: 'en-GB',
};

export function intlLocale(language: Language): string {
  return INTL_LOCALES[language];
}
