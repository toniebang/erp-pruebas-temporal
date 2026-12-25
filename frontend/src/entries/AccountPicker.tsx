import { useTranslation } from 'react-i18next';
import type { Account } from '../api/contract';
import { Combobox, type ComboboxOption } from '../components/Combobox';
import { matchAccounts } from './entryLabels';
import { accountLabel } from './entryForm';

export interface AccountPickerProps {
  lineNumber: number;
  accounts: readonly Account[];
  loading: boolean;
  failed: boolean;
  text: string;
  error?: string | undefined;
  onType: (text: string) => void;
  onChoose: (account: Account) => void;
}

/** Cuenta de una línea: buscador por código o nombre, solo cuentas que admiten asientos. */
export function AccountPicker({
  lineNumber,
  accounts,
  loading,
  failed,
  text,
  error,
  onType,
  onChoose,
}: AccountPickerProps) {
  const { t } = useTranslation();
  const matches = matchAccounts(accounts, text);
  const options: ComboboxOption[] = matches.map((account) => ({
    value: account.id,
    label: accountLabel(account),
    detail: account.requiresParty ? t('entries.form.requiresParty') : undefined,
  }));
  return (
    <Combobox
      label={t('entries.form.accountOf', { number: lineNumber })}
      hideLabel
      inputValue={text}
      onInputChange={onType}
      options={options}
      onSelect={(option) => {
        const account = matches.find((item) => item.id === option.value);
        if (account) onChoose(account);
      }}
      loading={loading}
      loadingText={t('entries.form.accountsLoading')}
      emptyText={failed ? t('entries.form.accountsError') : t('entries.form.noAccounts')}
      error={error}
    />
  );
}
