/**
 * La gestión de usuarios de la interfaz frente al backend (D-152):
 * - `manageUsers` da exactamente los roles de TODAS las acciones (`action_roles`) de las
 *   vistas de backend/apps/core/memberships.py e invitations.py;
 * - los roles invitables, los idiomas del correo y la ruta de aceptación coinciden con
 *   backend/apps/core/models.py e invitations.py;
 * - los nombres de los roles en la interfaz son los del correo de invitación
 *   (`_ROLE_LABELS`) y los de `Role` (español).
 */
import { describe, expect, it } from 'vitest';
import invitationsPy from '../../../backend/apps/core/invitations.py?raw';
import membershipsPy from '../../../backend/apps/core/memberships.py?raw';
import modelsPy from '../../../backend/apps/core/models.py?raw';
import passwordResetPy from '../../../backend/apps/core/password_reset.py?raw';
import type { Role } from '../api/contract';
import { RESET_PASSWORD_PATH } from '../api/password';
import { INVITABLE_ROLES, INVITATION_LANGUAGES, INVITATION_PATH } from '../api/usersContract';
import en from '../i18n/locales/en.json';
import es from '../i18n/locales/es.json';
import fr from '../i18n/locales/fr.json';
import { ALL_ROLES, pythonRoleTable } from '../test/pythonRoleTable';
import { can } from './permissions';

const ROLE_NAMES: Record<string, Role> = {
  'Role.ADMIN': 'admin',
  'Role.ACCOUNTANT': 'accountant',
  'Role.VIEWER': 'viewer',
};

/** Roles de cada acción de cada vista: `action_roles = {"get": (Role.ADMIN,), …}`. */
function actionRoles(source: string): Role[][] {
  const result: Role[][] = [];
  for (const block of source.matchAll(/action_roles\s*=\s*\{([^}]*)\}/g)) {
    for (const entry of (block[1] ?? '').matchAll(/"(\w+)":\s*\(([^)]*)\)/g)) {
      const roles = (entry[2] ?? '')
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean)
        .map((item) => {
          const role = ROLE_NAMES[item];
          if (!role) throw new Error(`Rol desconocido: ${item}`);
          return role;
        });
      result.push(roles);
    }
  }
  return result;
}

describe('gestión de usuarios: permisos = backend', () => {
  const all = [...actionRoles(membershipsPy), ...actionRoles(invitationsPy)];

  it('se leen las acciones de las dos vistas (listar, cambiar, retirar, reiniciar los dos pasos, invitar, reenviar, cancelar)', () => {
    // memberships: get, patch, delete; invitations: get, post, delete, post.
    expect(all.length).toBe(8);
  });

  it.each(ALL_ROLES)('manageUsers para %s coincide con todas las acciones', (role) => {
    for (const roles of all) {
      expect(can(role, 'manageUsers'), role).toBe(roles.includes(role));
    }
  });
});

describe('gestión de usuarios: constantes = backend', () => {
  it('roles invitables (INVITABLE_ROLES de models.py)', () => {
    expect(pythonRoleTable(modelsPy).get('INVITABLE_ROLES')).toEqual([...INVITABLE_ROLES]);
  });

  it('idiomas del correo (InvitationLanguage)', () => {
    const block = /class InvitationLanguage\(models\.TextChoices\):([\s\S]*?)\r?\n\r?\n/.exec(
      modelsPy,
    );
    const values = [...(block?.[1] ?? '').matchAll(/=\s*"(\w+)"/g)].map((m) => m[1]);
    expect(values).toEqual([...INVITATION_LANGUAGES]);
  });

  it('ruta de la pantalla de aceptación (INVITATION_PATH) y token en el fragmento', () => {
    expect(invitationsPy).toContain(`INVITATION_PATH = "${INVITATION_PATH}"`);
    expect(invitationsPy).toContain('company_link(subdomain, INVITATION_PATH, token, language)');
    expect(invitationsPy).toContain('#token={token}');
  });

  it('ruta de la pantalla de contraseña nueva (RESET_PATH)', () => {
    expect(passwordResetPy).toContain(`RESET_PATH = "${RESET_PASSWORD_PATH}"`);
  });
});

describe('nombres de los roles = los del backend', () => {
  it('español: los de Role (Administrador, Contador, Consulta)', () => {
    expect(modelsPy).toContain(`ADMIN = "admin", _("${es.roles.admin}")`);
    expect(modelsPy).toContain(`ACCOUNTANT = "accountant", _("${es.roles.accountant}")`);
    expect(modelsPy).toContain(`HR = "hr", _("${es.roles.hr}")`);
    expect(modelsPy).toContain(`VIEWER = "viewer", _("${es.roles.viewer}")`);
  });

  it.each([
    ['es', es],
    ['fr', fr],
    ['en', en],
  ] as const)('%s: los del correo de invitación (_ROLE_LABELS)', (language, texts) => {
    const labels = invitationsPy.split('_ROLE_LABELS = {')[1]?.split('\n}')[0];
    const block = labels?.split('"' + language + '": {')[1]?.split('}')[0];
    for (const role of INVITABLE_ROLES) {
      expect(block).toContain('Role.' + role.toUpperCase() + ': "' + texts.roles[role] + '"');
    }
  });
});
