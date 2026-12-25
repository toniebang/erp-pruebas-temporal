/**
 * Fidelidad del backend falso de compras (fakePurchases.ts): los mensajes que devuelve
 * siguen escritos así en Python, y el cálculo de las líneas es el de `line_amount`.
 */
import { describe, expect, it } from 'vitest';
import corePermissionsPy from '../../../backend/apps/core/permissions.py?raw';
import fieldsPy from '../../../backend/apps/core/fields.py?raw';
import servicesPyRaw from '../../../backend/apps/invoicing/purchase_services.py?raw';
import serializersPyRaw from '../../../backend/apps/invoicing/purchase_serializers.py?raw';
import salesServicesPy from '../../../backend/apps/invoicing/services.py?raw';
import { lineAmount } from '../format/decimalMath';
import {
  DESCRIPTION_REQUIRED,
  duplicateDraftWarning,
  duplicateRegisteredError,
  duplicateRegisteredWarning,
  MISSING_JOURNAL,
  NO_LINES,
  NO_ROLE_MESSAGE,
  NOT_SUPPLIER,
  REQUIRED,
  SUPPLIER_DATE_FUTURE,
  SUPPLIER_INACTIVE,
  totalMismatchWarning,
  UNKNOWN_FIELD,
  VAT_NOT_REGISTERED_WARNING,
} from './fakePurchases';

/** Python sin saltos ni comillas de concatenación: «"a " "b"» → «a b». */
const flat = (text: string) =>
  text
    .replace(/\r\n/g, '\n')
    .replace(/"\s*\n\s*f?"/g, '')
    .replace(/\s+/g, ' ');
const servicesPy = flat(servicesPyRaw);

describe('mensajes del falso de compras = mensajes de Python', () => {
  it('avisos y errores de purchase_services.py', () => {
    expect(servicesPy).toContain(VAT_NOT_REGISTERED_WARNING);
    expect(servicesPy).toContain(duplicateDraftWarning('{pk}', '{supplier_number}'));
    expect(servicesPy).toContain(duplicateRegisteredWarning('{number}', '{supplier_number}'));
    expect(servicesPy).toContain(
      totalMismatchWarning('{supplier_total}', '{total}', '{difference}'),
    );
    expect(servicesPy).toContain(MISSING_JOURNAL);
    expect(servicesPy).toContain(NO_LINES);
    expect(servicesPy).toContain(NOT_SUPPLIER('{supplier}'));
    expect(servicesPy).toContain(SUPPLIER_INACTIVE('{supplier}'));
    expect(servicesPy).toContain(
      SUPPLIER_DATE_FUTURE('{supplier_invoice_date.isoformat()}', '{current.isoformat()}'),
    );
    expect(servicesPy).toContain(
      duplicateRegisteredError('{invoice.supplier_invoice_number}', 'X').replace(
        ' (factura X)',
        '{where}',
      ),
    );
    expect(servicesPy).toContain('f"Línea {n}: la descripción"');
    expect(flat(salesServicesPy)).toContain(
      'raise InvoicingError(f"{label} es obligatorio.", code="required", field=field)',
    );
    // _check_text: f"{label} es obligatorio." con label «Línea {n}: la descripción».
    expect(DESCRIPTION_REQUIRED(1)).toBe('Línea 1: la descripción es obligatorio.');
  });

  it('roles, obligatorios y campos desconocidos', () => {
    expect(corePermissionsPy).toContain(`NO_ROLE_MESSAGE = "${NO_ROLE_MESSAGE}"`);
    expect(serializersPyRaw).toContain(`["${REQUIRED}"]`);
    expect(fieldsPy).toContain(`["${UNKNOWN_FIELD}"]`);
  });

  it('importe de línea como line_amount: exacto y redondeo mitad hacia arriba', () => {
    expect(lineAmount('2', '50000', '0', 0)).toBe('100000');
    expect(lineAmount('3', '333.335', '0', 2)).toBe('1000.01');
    expect(lineAmount('1', '1000', '12.5', 0)).toBe('875');
    expect(lineAmount('1', '1', '50', 0)).toBe('1');
    expect(lineAmount('1', '0.5', '0', 0)).toBe('1');
    expect(lineAmount('1', '0.49', '0', 0)).toBe('0');
    expect(lineAmount('1.5', '10', '100', 2)).toBe('0.00');
    expect(flat(salesServicesPy)).toContain('rounding=ROUND_HALF_UP');
  });
});
