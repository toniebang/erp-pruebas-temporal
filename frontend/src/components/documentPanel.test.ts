import { describe, expect, it } from 'vitest';
import {
  documentPanelPath,
  INVOICE_LINK_ATTRIBUTE,
  OPENED_FROM_LIST,
  openedFromList,
  rowLinkOf,
  withInvoiceParam,
} from './documentPanel';

describe('panel lateral de documento: dirección e historial', () => {
  it('añade o quita `invoice` conservando los demás parámetros', () => {
    const params = new URLSearchParams('tab=book&date_from=2026-01-01');
    expect(withInvoiceParam(params, '7')).toBe('?tab=book&date_from=2026-01-01&invoice=7');
    expect(withInvoiceParam(new URLSearchParams('invoice=7'), null)).toBe('');
    expect(withInvoiceParam(new URLSearchParams('tab=book&invoice=7'), null)).toBe('?tab=book');
  });

  it('la dirección del documento codifica el id', () => {
    expect(documentPanelPath('/sales-invoices', '501')).toBe('/sales-invoices?invoice=501');
    expect(documentPanelPath('/sales-invoices', 'a&b=1')).toBe('/sales-invoices?invoice=a%26b%3D1');
  });

  it('solo la marca propia dice que se abrió desde la lista', () => {
    expect(openedFromList(OPENED_FROM_LIST)).toBe(true);
    expect(openedFromList({ documentPanel: 'otra' })).toBe(false);
    expect(openedFromList(null)).toBe(false);
    expect(openedFromList('list')).toBe(false);
  });

  it('localiza la fila solo con un id válido (sin inyectar selectores)', () => {
    const container = document.createElement('div');
    const link = document.createElement('a');
    link.setAttribute(INVOICE_LINK_ATTRIBUTE, '5');
    container.append(link);
    const valid = (id: string) => /^[1-9]\d*$/.test(id);
    expect(rowLinkOf(container, '5', valid)).toBe(link);
    expect(rowLinkOf(container, '"]*', valid)).toBeNull();
    expect(rowLinkOf(container, null, valid)).toBeNull();
    expect(rowLinkOf(null, '5', valid)).toBeNull();
  });
});
