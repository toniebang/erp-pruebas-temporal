/**
 * Los permisos de facturas de venta de la interfaz son copia de
 * backend/apps/invoicing/permissions.py (y de la tabla de emails internos de
 * backend/apps/core/permissions.py). Si el backend cambia una tabla, falla aquí.
 */
import { describe, expect, it } from 'vitest';
import corePermissionsPy from '../../../backend/apps/core/permissions.py?raw';
import invoicingPermissionsPy from '../../../backend/apps/invoicing/permissions.py?raw';
import viewsPy from '../../../backend/apps/invoicing/views.py?raw';
import { ALL_ROLES, pythonRoleTable } from '../test/pythonRoleTable';
import { can } from './permissions';

describe('permisos de facturas de venta de la interfaz = permisos del backend', () => {
  const invoicing = pythonRoleTable(invoicingPermissionsPy);
  const core = pythonRoleTable(corePermissionsPy);
  const roles = (name: string) => {
    const found = invoicing.get(name);
    if (!found) throw new Error(`Falta ${name} en permissions.py`);
    return found;
  };

  it('todos los roles leen la lista, el detalle y el PDF (también consulta)', () => {
    const flat = viewsPy.replace(/\s+/g, ' ');
    for (const action of ['list', 'retrieve', 'pdf']) {
      expect(flat).toContain(`"${action}": permissions.READ_ROLES`);
    }
    expect([...roles('READ_ROLES')].sort()).toEqual(['accountant', 'admin', 'viewer']);
  });

  it('manageSalesInvoice = MANAGE_INVOICE_ROLES (crear, editar y borrar borradores)', () => {
    const flat = viewsPy.replace(/\s+/g, ' ');
    for (const action of ['create', 'edit', 'destroy']) {
      expect(flat).toContain(`"${action}": permissions.MANAGE_INVOICE_ROLES`);
    }
    for (const role of ALL_ROLES) {
      expect(can(role, 'manageSalesInvoice'), role).toBe(
        roles('MANAGE_INVOICE_ROLES').includes(role),
      );
    }
  });

  it('issueSalesInvoice = ISSUE_INVOICE_ROLES (emitir)', () => {
    expect(viewsPy.replace(/\s+/g, ' ')).toContain('"issue": permissions.ISSUE_INVOICE_ROLES');
    for (const role of ALL_ROLES) {
      expect(can(role, 'issueSalesInvoice'), role).toBe(
        roles('ISSUE_INVOICE_ROLES').includes(role),
      );
    }
  });

  it('settings/: todos leen; la configuración se lee también sin permiso de escritura', () => {
    const flat = viewsPy.replace(/\s+/g, ' ');
    expect(flat).toContain(
      '"get": permissions.READ_ROLES, "post": permissions.MANAGE_INVOICING_SETTINGS_ROLES',
    );
  });

  it('viewSalesInternalData = dirección del cliente, datos internos y emails', () => {
    const emails = core.get('VIEW_INTERNAL_USER_EMAIL_ROLES') ?? [];
    for (const role of ALL_ROLES) {
      expect(can(role, 'viewSalesInternalData'), role).toBe(
        roles('VIEW_CUSTOMER_ADDRESS_ROLES').includes(role) &&
          roles('VIEW_INTERNAL_DATA_ROLES').includes(role) &&
          emails.includes(role),
      );
    }
  });
});
