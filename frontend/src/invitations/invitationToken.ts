/** Token del enlace de invitación (`/invitacion#token=…&lang=…`): ver `auth/linkToken`. */
import { createLinkToken } from '../auth/linkToken';

export { languageFromHash, type UrlWindow } from '../auth/linkToken';

/** Formato de `secrets.token_urlsafe` que admite el backend (`_TOKEN_RE`). */
const link = createLinkToken(/^[A-Za-z0-9_-]{20,128}$/);

export const tokenFromHash = link.fromHash;
export const captureInvitationToken = link.capture;
export const capturedInvitationLanguage = link.language;
export const forgetInvitationToken = link.forget;
