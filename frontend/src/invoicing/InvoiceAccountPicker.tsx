import { useTranslation } from 'react-i18next';
import type { Account } from '../api/contract';
import { Combobox, type ComboboxOption } from '../components/Combobox';
import { matchAccounts } from '../entries/entryLabels';
import { accountText } from './invoiceLineForm';

/** Parte de los textos del formulario: compras (cuenta de gasto) o ventas (de ingresos). */
export type InvoiceFormTexts = 'purchases.form' | 'sales.form';

export interface InvoiceAccountPickerProps {
  texts: InvoiceFormTexts;
  lineNumber: number;
  /** Solo las cuentas que admite la factura (de gasto o de ingresos). */
  accounts: readonly Account[];
  loading: boolean;
  failed: boolean;
  text: string;
  /** Código de la cuenta por defecto (se usa si se deja vacío), o null. */
  defaultCode: string | null;
  error?: string | undefined;
  onType: (text: string) => void;
  onChoose: (account: Account) => void;
}

/** Cuenta de una línea; vacía = la cuenta por defecto de la configuración. */
export function InvoiceAccountPicker({
  texts,
  lineNumber,
  accounts,
  loading,
  failed,
  text,
  defaultCode,
  error,
  onType,
  onChoose,
}: InvoiceAccountPickerProps) {
  const { t } = useTranslation();
  const matches = matchAccounts(accounts, text);
  const options: ComboboxOption[] = matches.map((account) => ({
    value: account.id,
    label: accountText(account),
  }));
  return (
    <Combobox
      label={t(`${texts}.accountOf`, { number: lineNumber })}
      hideLabel
      hint={
        text.trim() === '' && defaultCode !== null
          ? t(`${texts}.defaultAccount`, { code: defaultCode })
          : undefined
      }
      inputValue={text}
      onInputChange={onType}
      options={options}
      onSelect={(option) => {
        const account = matches.find((item) => item.id === option.value);
        if (account) onChoose(account);
      }}
      loading={loading}
      loadingText={t(`${texts}.accountsLoading`)}
      emptyText={failed ? t(`${texts}.accountsError`) : t(`${texts}.noAccounts`)}
      error={error}
    />
  );
}
