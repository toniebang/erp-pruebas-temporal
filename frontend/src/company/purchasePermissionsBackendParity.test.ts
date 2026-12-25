/**
 * Los permisos de facturas de compra de la interfaz son copia de
 * backend/apps/invoicing/permissions.py (y de la tabla de emails internos de
 * backend/apps/core/permissions.py). Si el backend cambia una tabla, falla aquí.
 */
import { describe, expect, it } from 'vitest';
import corePermissionsPy from '../../../backend/apps/core/permissions.py?raw';
import invoicingPermissionsPy from '../../../backend/apps/invoicing/permissions.py?raw';
import purchaseSerializersPy from '../../../backend/apps/invoicing/purchase_serializers.py?raw';
import purchaseViewsPy from '../../../backend/apps/invoicing/purchase_views.py?raw';
import { ALL_ROLES, pythonRoleTable } from '../test/pythonRoleTable';
import { can } from './permissions';

describe('permisos de facturas de compra de la interfaz = permisos del backend', () => {
  const invoicing = pythonRoleTable(invoicingPermissionsPy);
  const core = pythonRoleTable(corePermissionsPy);
  const roles = (name: string) => {
    const found = invoicing.get(name);
    if (!found) throw new Error(`Falta ${name} en permissions.py`);
    return found;
  };

  it('managePurchaseInvoice = MANAGE_PURCHASE_INVOICE_ROLES', () => {
    for (const role of ALL_ROLES) {
      expect(can(role, 'managePurchaseInvoice'), role).toBe(
        roles('MANAGE_PURCHASE_INVOICE_ROLES').includes(role),
      );
    }
  });

  it('registerPurchaseInvoice = REGISTER_PURCHASE_INVOICE_ROLES', () => {
    for (const role of ALL_ROLES) {
      expect(can(role, 'registerPurchaseInvoice'), role).toBe(
        roles('REGISTER_PURCHASE_INVOICE_ROLES').includes(role),
      );
    }
  });

  it('viewPurchaseInternalData = dirección, datos internos y emails (serializer del detalle)', () => {
    const emails = core.get('VIEW_INTERNAL_USER_EMAIL_ROLES') ?? [];
    for (const role of ALL_ROLES) {
      expect(can(role, 'viewPurchaseInternalData'), role).toBe(
        roles('VIEW_SUPPLIER_ADDRESS_ROLES').includes(role) &&
          roles('VIEW_INTERNAL_DATA_ROLES').includes(role) &&
          emails.includes(role),
      );
    }
  });

  it('las vistas usan esas tablas y el lector no recibe los campos internos', () => {
    for (const action of ['create', 'edit', 'destroy']) {
      expect(purchaseViewsPy).toContain(`"${action}": permissions.MANAGE_PURCHASE_INVOICE_ROLES`);
    }
    expect(purchaseViewsPy).toContain('"register": permissions.REGISTER_PURCHASE_INVOICE_ROLES');
    expect(purchaseSerializersPy.replace(/\s+/g, ' ')).toContain(
      '{"supplier_address", "notes", "created_by_email", "registered_by_email"}',
    );
  });
});
