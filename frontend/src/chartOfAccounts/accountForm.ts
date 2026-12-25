import type { TFunction } from 'i18next';
import type { Account, FormField } from '../api/contract';
import { charCount } from '../format/unicodeText';

export const ACCOUNT_CODE_MAX_LENGTH = 20;
export const ACCOUNT_NAME_MAX_LENGTH = 200;

export interface AccountFormValues {
  code: string;
  name: string;
  grouping: boolean;
  requiresParty: boolean;
}

export const EMPTY_ACCOUNT_FORM: AccountFormValues = {
  code: '',
  name: '',
  grouping: false,
  requiresParty: false,
};

export type AccountFormErrors = Partial<Record<FormField, string>>;

/** Validación en el navegador (la misma forma que exige el backend; él decide al final). */
export function validateName(name: string, t: TFunction): string | undefined {
  const trimmed = name.trim();
  if (trimmed === '') return t('chart.form.errors.nameRequired');
  if (charCount(trimmed) > ACCOUNT_NAME_MAX_LENGTH) return t('chart.form.errors.nameTooLong');
  return undefined;
}

export function validateAccountForm(
  values: AccountFormValues,
  accounts: readonly Account[],
  t: TFunction,
): AccountFormErrors {
  const errors: AccountFormErrors = {};
  const code = values.code.trim();
  if (code === '') errors.code = t('chart.form.errors.codeRequired');
  else if (!/^\d+$/.test(code)) errors.code = t('chart.form.errors.codeDigits');
  else if (charCount(code) > ACCOUNT_CODE_MAX_LENGTH)
    errors.code = t('chart.form.errors.codeTooLong');
  else if (accounts.some((account) => account.code === code)) {
    errors.code = t('chart.form.errors.codeExists', { code });
  }
  const nameError = validateName(values.name, t);
  if (nameError) errors.name = nameError;
  return errors;
}
