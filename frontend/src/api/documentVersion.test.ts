/**
 * Versión de los borradores de venta y compra (concurrencia optimista): el contrato
 * exige `version` (entero entre 1 y 2^31-1) en lista y detalle, los cuerpos de las
 * acciones llevan `expected_version`, el 409 de versión se distingue de otros 409 por su
 * `code` y los nombres y límites siguen en Python.
 */
import { describe, expect, it } from 'vitest';
import serializersPy from '../../../backend/apps/invoicing/serializers.py?raw';
import servicesPy from '../../../backend/apps/invoicing/services.py?raw';
import purchaseSerializersPy from '../../../backend/apps/invoicing/purchase_serializers.py?raw';
import { VERSION_CONFLICT_MESSAGE } from '../test/fakeVersion';
import { draftInvoice } from '../test/purchaseFixtures';
import { draftSale } from '../test/salesFixtures';
import { ContractError } from './contract';
import {
  conflictCurrentVersion,
  documentVersion,
  isVersionConflict,
  MAX_DOCUMENT_VERSION,
  VERSION_CONFLICT_CODE,
  withExpectedVersion,
} from './documentVersion';
import { ApiError } from './errors';
import { parsePurchaseInvoiceDetail, parsePurchaseInvoiceSummary } from './purchaseInvoiceContract';
import { purchaseRegisterBody } from './purchaseInvoices';
import { parseSalesInvoiceDetail, parseSalesInvoiceSummary } from './salesInvoiceContract';

const flat = (text: string) => text.replace(/\s+/g, ' ');
const INVALID: [string, unknown][] = [
  ['falta', undefined],
  ['null', null],
  ['cero', 0],
  ['negativa', -1],
  ['decimal', 1.5],
  ['texto', '3'],
  ['booleano', true],
  ['mayor que 2^31-1', MAX_DOCUMENT_VERSION + 1],
  ['NaN', Number.NaN],
];

function without(record: object, key: string): Record<string, unknown> {
  return Object.fromEntries(Object.entries(record).filter(([name]) => name !== key));
}

describe('version en el contrato', () => {
  it('lee la versión de ventas y compras (lista y detalle)', () => {
    expect(parseSalesInvoiceSummary(draftSale()).version).toBe(3);
    expect(parseSalesInvoiceDetail(draftSale()).version).toBe(3);
    expect(parsePurchaseInvoiceSummary(draftInvoice()).version).toBe(2);
    expect(parsePurchaseInvoiceDetail(draftInvoice()).version).toBe(2);
  });

  it('admite los extremos 1 y 2^31-1', () => {
    expect(parseSalesInvoiceDetail(draftSale({ version: 1 })).version).toBe(1);
    expect(
      parsePurchaseInvoiceDetail(draftInvoice({ version: MAX_DOCUMENT_VERSION })).version,
    ).toBe(MAX_DOCUMENT_VERSION);
  });

  it.each(INVALID)('rechaza una versión %s', (_name, value) => {
    const sale =
      value === undefined ? without(draftSale(), 'version') : { ...draftSale(), version: value };
    const purchase =
      value === undefined
        ? without(draftInvoice(), 'version')
        : { ...draftInvoice(), version: value };
    expect(() => parseSalesInvoiceSummary(sale)).toThrow(ContractError);
    expect(() => parseSalesInvoiceDetail(sale)).toThrow(ContractError);
    expect(() => parsePurchaseInvoiceSummary(purchase)).toThrow(ContractError);
    expect(() => parsePurchaseInvoiceDetail(purchase)).toThrow(ContractError);
  });

  it('documentVersion lee otra clave', () => {
    expect(documentVersion({ current_version: 7 }, 'current_version')).toBe(7);
  });
});

describe('cuerpos con expected_version', () => {
  it('añade la versión sin perder los cambios', () => {
    expect(withExpectedVersion(4, { notes: 'x' })).toEqual({ expected_version: 4, notes: 'x' });
    expect(withExpectedVersion(1)).toEqual({ expected_version: 1 });
  });

  it('registro de compra: versión y total', () => {
    expect(purchaseRegisterBody(2, '150000')).toEqual({
      expected_version: 2,
      expected_total: '150000',
    });
  });

  it.each([0, -1, 1.5, MAX_DOCUMENT_VERSION + 1])('no envía una versión imposible (%s)', (v) => {
    expect(() => withExpectedVersion(v)).toThrow();
  });
});

describe('409 de versión', () => {
  const conflict = new ApiError('conflict', {
    status: 409,
    body: {
      detail: 'La factura ha cambiado desde que la abriste.',
      code: 'version_conflict',
      field: 'expected_version',
      current_version: 5,
    },
  });

  it('se reconoce por su código y da la versión guardada', () => {
    expect(isVersionConflict(conflict)).toBe(true);
    expect(conflictCurrentVersion(conflict)).toBe(5);
  });

  it.each([
    [
      'otro 409 sin código',
      new ApiError('conflict', { status: 409, body: { detail: 'En curso.' } }),
    ],
    [
      'un 400 «ya emitida»',
      new ApiError('validation', { status: 400, body: { code: 'already_issued', detail: 'x' } }),
    ],
    [
      'el código con otro estado',
      new ApiError('validation', { status: 400, body: { code: 'version_conflict' } }),
    ],
    ['un error que no es de la API', new Error('version_conflict')],
  ])('no confunde %s', (_name, error) => {
    expect(isVersionConflict(error)).toBe(false);
    expect(conflictCurrentVersion(error)).toBeNull();
  });

  it('una versión guardada imposible no se toma', () => {
    const odd = new ApiError('conflict', {
      status: 409,
      body: { code: 'version_conflict', current_version: '5' },
    });
    expect(isVersionConflict(odd)).toBe(true);
    expect(conflictCurrentVersion(odd)).toBeNull();
  });
});

describe('paridad con Python', () => {
  it('nombres, límites y obligatoriedad siguen en el backend', () => {
    const sales = flat(serializersPy);
    const purchases = flat(purchaseSerializersPy);
    expect(sales).toContain(
      `MAX_VERSION = ${MAX_DOCUMENT_VERSION.toLocaleString('en').replace(/,/g, '_')}`,
    );
    expect(sales).toContain(
      'JSONIntegerField(min_value=1, max_value=MAX_VERSION, required=required)',
    );
    expect(servicesPy).toContain(`VERSION_CONFLICT_CODE = "${VERSION_CONFLICT_CODE}"`);
    expect(servicesPy).toContain('field="expected_version"');
    // El mensaje del falso (fakeVersion.ts) es el de services.py, en dos trozos.
    for (const part of VERSION_CONFLICT_MESSAGE.split(/(?<=\. )/)) {
      expect(servicesPy).toContain(part);
    }
    expect(servicesPy).toContain('extra={"current_version": invoice.version}');
    for (const name of [
      'InvoiceEditSerializer',
      'InvoiceIssueSerializer',
      'InvoiceDeleteSerializer',
    ]) {
      expect(sales).toMatch(
        new RegExp(
          `class ${name}\\b[^]*?expected_version = expected_version_field\\(required=True\\)`,
        ),
      );
    }
    // Hallazgo bajo 1 de la revisión de seguridad: también obligatoria al borrar.
    expect(sales).not.toMatch(/expected_version_field\(required=False\)/);
    expect(purchases.match(/expected_version_field\(required=True\)/g)).toHaveLength(3);
    expect(purchases).not.toMatch(/expected_version_field\(required=False\)/);
    expect(sales).toContain('"version",');
    expect(purchases).toContain('"version",');
  });
});
