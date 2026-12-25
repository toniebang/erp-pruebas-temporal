import '@fontsource-variable/fraunces';
import '@fontsource-variable/inter';
import '@fontsource/ibm-plex-mono/500.css';
import './styles/global.css';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { Entry } from './app/Entry';
import { servicesForHostname } from './app/servicesContext';
import { initI18n } from './i18n';
import { TENANT_BASE_DOMAIN } from './tenant/baseDomain';
import { applyTheme, readThemePreference } from './theme/theme';

// Antes de pintar nada: sin destello del tema claro cuando se eligió el oscuro.
applyTheme(readThemePreference());
initI18n();

const root = document.getElementById('root');
if (!root) throw new Error('Falta el elemento #root');

// La empresa sale de la dirección (D-111): se decide una vez, fuera de React.
const services = servicesForHostname(window.location.hostname, TENANT_BASE_DOMAIN);

createRoot(root).render(
  <StrictMode>
    <Entry services={services} baseDomain={TENANT_BASE_DOMAIN} location={window.location} />
  </StrictMode>,
);
