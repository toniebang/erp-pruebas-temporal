/** Token del enlace de contraseña olvidada: ver `auth/linkToken`. */
import { createLinkToken } from '../auth/linkToken';

/** Valor firmado de Django: base64 en tres partes separadas por `:`. */
export const resetToken = createLinkToken(/^[A-Za-z0-9_:-]{20,500}$/);
