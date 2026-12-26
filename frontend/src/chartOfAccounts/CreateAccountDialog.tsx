import { type SyntheticEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { Account, Role } from '../api/contract';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Checkbox } from '../components/Checkbox';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Field } from '../components/Field';
import { useFocusFirstInvalid } from '../components/useFocusFirstInvalid';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { can } from '../company/permissions';
import { useCreateAccount } from '../data/accountingQueries';
import { describeApiError } from '../data/apiErrorMessage';
import { htmlMaxLength } from '../format/unicodeText';
import {
  ACCOUNT_CODE_MAX_LENGTH,
  ACCOUNT_NAME_MAX_LENGTH,
  type AccountFormErrors,
  type AccountFormValues,
  validateAccountForm,
} from './accountForm';
import { findParentFor } from './chart';
import styles from './ChartOfAccounts.module.css';

export interface CreateAccountDialogProps {
  companyId: string;
  role: Role;
  accounts: readonly Account[];
  /** Lo escrito vive en la pantalla: si el diálogo se cierra por un error, no se pierde. */
  values: AccountFormValues;
  onChange: (values: AccountFormValues) => void;
  onClose: () => void;
  onCreated: (account: Account) => void;
}

/** Alta de una cuenta con validación en el navegador y errores del servidor por campo. */
export function CreateAccountDialog({
  companyId,
  role,
  accounts,
  values,
  onChange,
  onClose,
  onCreated,
}: CreateAccountDialogProps) {
  const { t } = useTranslation();
  const mutation = useCreateAccount(companyId);
  const [errors, setErrors] = useState<AccountFormErrors>({});
  const { formRef, focusFirstInvalid } = useFocusFirstInvalid();
  const submitGuard = useSubmitGuard();
  const canGroup = can(role, 'setAccountPosting');
  const canParty = can(role, 'setAccountParty');

  const code = values.code.trim();
  const parent = /^\d+$/.test(code) ? findParentFor(accounts, code) : null;
  const parentHint = !/^\d+$/.test(code)
    ? t('chart.form.codeHint')
    : parent
      ? t('chart.form.parent', { code: parent.code, name: parent.name })
      : t('chart.form.noParent');

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (mutation.isPending) return;
    const found = validateAccountForm(values, accounts, t);
    setErrors(found);
    if (Object.keys(found).length > 0) {
      focusFirstInvalid();
      return;
    }
    if (!submitGuard.acquire()) return;
    mutation.reset();
    mutation.mutate(
      {
        code,
        name: values.name.trim(),
        allowsPosting: !(canGroup && values.grouping),
        requiresParty: canParty && values.requiresParty,
      },
      {
        onSettled: submitGuard.release,
        onSuccess: onCreated,
        onError: (error) => {
          setErrors(describeApiError(error, t).fields);
          focusFirstInvalid();
        },
      },
    );
  };

  return (
    <Dialog
      keepsDraft
      icon="accounts"
      title={t('chart.createDialog.title')}
      onClose={onClose}
      busy={mutation.isPending}
    >
      <form ref={formRef} className={styles.form} onSubmit={onSubmit} noValidate>
        {mutation.isError && <ApiErrorNotice error={mutation.error} />}
        <Field
          label={t('chart.form.code')}
          name="code"
          inputMode="numeric"
          autoComplete="off"
          maxLength={ACCOUNT_CODE_MAX_LENGTH + 5}
          value={values.code}
          onChange={(event) => onChange({ ...values, code: event.target.value })}
          hint={parentHint}
          error={errors.code}
        />
        {parent && !parent.isActive && (
          <p className={styles.warning}>{t('chart.form.parentInactive', { code: parent.code })}</p>
        )}
        <Field
          label={t('chart.form.name')}
          name="name"
          autoComplete="off"
          maxLength={htmlMaxLength(ACCOUNT_NAME_MAX_LENGTH, 5)}
          value={values.name}
          onChange={(event) => onChange({ ...values, name: event.target.value })}
          error={errors.name}
        />
        {canGroup && (
          <Checkbox
            label={t('chart.form.grouping')}
            hint={t('chart.form.groupingHint')}
            checked={values.grouping}
            onChange={(event) => onChange({ ...values, grouping: event.target.checked })}
            error={errors.allowsPosting}
          />
        )}
        {canParty && (
          <Checkbox
            label={t('chart.form.requiresParty')}
            hint={t('chart.form.requiresPartyHint')}
            checked={values.requiresParty}
            onChange={(event) => onChange({ ...values, requiresParty: event.target.checked })}
            error={errors.requiresParty}
          />
        )}
        <DialogActions>
          <DialogCancel onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel')}
          </DialogCancel>
          <Button type="submit" variant="primary" disabled={mutation.isPending}>
            {mutation.isPending
              ? t('chart.createDialog.submitting')
              : t('chart.createDialog.submit')}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
