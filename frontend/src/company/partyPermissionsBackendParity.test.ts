/**
 * Los permisos de terceros de la interfaz (permissions.ts) son una copia de
 * backend/apps/parties/permissions.py y de la tabla de emails internos de
 * backend/apps/core/permissions.py. Esta prueba lee los archivos Python del repositorio:
 * si el backend cambia una tabla, falla aquí en lugar de ofrecer (o esconder) botones o
 * campos equivocados.
 */
import { describe, expect, it } from 'vitest';
import corePermissionsPy from '../../../backend/apps/core/permissions.py?raw';
import partyPermissionsPy from '../../../backend/apps/parties/permissions.py?raw';
import partySerializersPy from '../../../backend/apps/parties/serializers.py?raw';
import partyViewsPy from '../../../backend/apps/parties/views.py?raw';
import { ALL_ROLES, pythonRoleTable } from '../test/pythonRoleTable';
import { can } from './permissions';

describe('permisos de terceros de la interfaz = permisos del backend', () => {
  const parties = pythonRoleTable(partyPermissionsPy);
  const core = pythonRoleTable(corePermissionsPy);

  it('los archivos del backend se leen y tienen las tablas esperadas', () => {
    expect(parties.get('READ_ROLES')).toEqual(['admin', 'accountant', 'viewer']);
    expect(parties.has('MANAGE_PARTY_ROLES')).toBe(true);
    expect(parties.has('VIEW_CONTACT_ROLES')).toBe(true);
    expect(core.has('VIEW_INTERNAL_USER_EMAIL_ROLES')).toBe(true);
  });

  it('viewInternalUserEmail da exactamente los roles de VIEW_INTERNAL_USER_EMAIL_ROLES', () => {
    const expected = core.get('VIEW_INTERNAL_USER_EMAIL_ROLES') ?? [];
    for (const role of ALL_ROLES) {
      expect(can(role, 'viewInternalUserEmail'), role).toBe(expected.includes(role));
    }
  });

  it('manageParty da exactamente los roles de MANAGE_PARTY_ROLES', () => {
    const expected = parties.get('MANAGE_PARTY_ROLES') ?? [];
    for (const role of ALL_ROLES) {
      expect(can(role, 'manageParty'), role).toBe(expected.includes(role));
    }
  });

  it('viewPartyContact = VIEW_CONTACT_ROLES y VIEW_INTERNAL_USER_EMAIL_ROLES (party_serializer_class)', () => {
    const contact = parties.get('VIEW_CONTACT_ROLES') ?? [];
    const emails = core.get('VIEW_INTERNAL_USER_EMAIL_ROLES') ?? [];
    for (const role of ALL_ROLES) {
      expect(can(role, 'viewPartyContact'), role).toBe(
        contact.includes(role) && emails.includes(role),
      );
    }
  });

  it('las vistas usan MANAGE_PARTY_ROLES para crear, editar, activar y desactivar', () => {
    for (const action of ['create', 'edit', 'activate', 'deactivate']) {
      expect(partyViewsPy).toContain(`"${action}": permissions.MANAGE_PARTY_ROLES`);
    }
    for (const action of ['list', 'retrieve']) {
      expect(partyViewsPy).toContain(`"${action}": permissions.READ_ROLES`);
    }
  });

  it('los datos de contacto que se ocultan al lector son los que el contrato espera', () => {
    const match = /^CONTACT_FIELDS = \(([^)]*)\)/m.exec(partySerializersPy);
    const fields = (match?.[1] ?? '')
      .split(',')
      .map((item) => item.trim().replace(/"/g, ''))
      .filter(Boolean);
    expect(fields.sort()).toEqual(['address', 'email', 'notes', 'phone']);
  });
});
