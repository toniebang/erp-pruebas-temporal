import {
  InvoiceAccountPicker,
  type InvoiceAccountPickerProps,
} from '../invoicing/InvoiceAccountPicker';

export type ExpenseAccountPickerProps = Omit<InvoiceAccountPickerProps, 'texts'>;

/** Cuenta de gasto de una línea; vacía = la cuenta por defecto de la configuración. */
export function ExpenseAccountPicker(props: ExpenseAccountPickerProps) {
  return <InvoiceAccountPicker texts="purchases.form" {...props} />;
}
