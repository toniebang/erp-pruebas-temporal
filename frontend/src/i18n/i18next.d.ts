import 'i18next';
import type es from './locales/es.json';

// Claves tipadas: una clave que no existe en es.json no compila.
declare module 'i18next' {
  interface CustomTypeOptions {
    defaultNS: 'translation';
    resources: { translation: typeof es };
  }
}
