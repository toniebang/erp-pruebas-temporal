import {
  MAX_PURCHASE_INVOICE_LINES,
  PURCHASE_LINE_DESCRIPTION_MAX_LENGTH,
} from '../api/purchaseInvoiceContract';
import { InvoiceLinesEditor, type InvoiceLinesEditorProps } from '../invoicing/InvoiceLinesEditor';

export type PurchaseLinesEditorProps = Omit<
  InvoiceLinesEditorProps,
  'texts' | 'maxLines' | 'descriptionMaxLength'
>;

/** Líneas del borrador: cuenta de gasto, descripción, cantidad, precio, descuento e importe. */
export function PurchaseLinesEditor(props: PurchaseLinesEditorProps) {
  return (
    <InvoiceLinesEditor
      texts="purchases.form"
      maxLines={MAX_PURCHASE_INVOICE_LINES}
      descriptionMaxLength={PURCHASE_LINE_DESCRIPTION_MAX_LENGTH}
      {...props}
    />
  );
}
