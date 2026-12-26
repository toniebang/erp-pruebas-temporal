import { type SyntheticEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { AccountAction } from '../api/accounting';
import type { Account, Role } from '../api/contract';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Checkbox } from '../components/Checkbox';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Field } from '../components/Field';
import { Notice } from '../components/Notice';
import { useFocusFirstInvalid } from '../components/useFocusFirstInvalid';
import { can } from '../company/permissions';
import { PartialChangeError, useEditAccount } from '../data/accountingQueries';
import { describeApiError } from '../data/apiErrorMessage';
import { htmlMaxLength } from '../format/unicodeText';
import { ACCOUNT_NAME_MAX_LENGTH, validateName } from './accountForm';
import styles from './ChartOfAccounts.module.css';

export interface EditAccountDialogProps {
  companyId: string;
  role: Role;
  account: Account;
  onClose: () => void;
  onSaved: (account: Account) => void;
}

/**
 * Edita lo que el backend permite cambiar de una cuenta: el nombre (admin y contador;
 * con movimientos, solo admin) y los indicadores «admite asientos» y «exige tercero»
 * (solo admin). El código es inmutable.
 */
export function EditAccountDialog({
  companyId,
  role,
  account,
  onClose,
  onSaved,
}: EditAccountDialogProps) {
  const { t } = useTranslation();
  const mutation = useEditAccount(companyId);
  const { formRef, focusFirstInvalid } = useFocusFirstInvalid();
  const [name, setName] = useState(account.name);
  const [allowsPosting, setAllowsPosting] = useState(account.allowsPosting);
  const [requiresParty, setRequiresParty] = useState(account.requiresParty);
  const [nameError, setNameError] = useState<string | undefined>(undefined);
  const [noChanges, setNoChanges] = useState(false);
  const canRename = can(role, 'renameAccount') && (role === 'admin' || !account.hasEntries);
  const canPosting = can(role, 'setAccountPosting') && !account.hasEntries;
  const canParty = can(role, 'setAccountParty');

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (mutation.isPending) return;
    const trimmed = name.trim();
    const error = canRename ? validateName(trimmed, t) : undefined;
    setNameError(error);
    if (error) {
      focusFirstInvalid();
      return;
    }
    const actions: AccountAction[] = [];
    if (canPosting && allowsPosting !== account.allowsPosting) {
      actions.push(allowsPosting ? 'allowPosting' : 'disallowPosting');
    }
    if (canParty && requiresParty !== account.requiresParty) {
      actions.push(requiresParty ? 'requireParty' : 'unrequireParty');
    }
    const rename = canRename && trimmed !== account.name ? trimmed : undefined;
    setNoChanges(rename === undefined && actions.length === 0);
    if (rename === undefined && actions.length === 0) return;
    mutation.reset();
    mutation.mutate(
      { accountId: account.id, name: rename, actions },
      {
        onSuccess: () => onSaved(account),
        onError: (failure) => {
          const original = failure instanceof PartialChangeError ? failure.original : failure;
          setNameError(describeApiError(original, t).fields.name);
          focusFirstInvalid();
        },
      },
    );
  };

  const failure = mutation.error;
  const original = failure instanceof PartialChangeError ? failure.original : failure;
  const partial = failure instanceof PartialChangeError && failure.done > 0;

  return (
    <Dialog
      icon="edit"
      title={t('chart.editDialog.title', { code: account.code })}
      onClose={onClose}
      busy={mutation.isPending}
    >
      <form ref={formRef} className={styles.form} onSubmit={onSubmit} noValidate>
        {mutation.isError && <ApiErrorNotice error={original} />}
        {partial && <Notice variant="warning">{t('chart.editDialog.partial')}</Notice>}
        {noChanges && <Notice>{t('chart.editDialog.noChanges')}</Notice>}
        <p className={styles.muted}>{t('chart.editDialog.codeFixed', { code: account.code })}</p>
        <Field
          label={t('chart.form.name')}
          name="name"
          autoComplete="off"
          maxLength={htmlMaxLength(ACCOUNT_NAME_MAX_LENGTH, 5)}
          value={name}
          disabled={!canRename}
          onChange={(event) => setName(event.target.value)}
          hint={role === 'admin' ? undefined : t('chart.editDialog.nameHint')}
          error={nameError}
        />
        <Checkbox
          label={t('chart.editDialog.allowsPosting')}
          hint={
            canPosting ? t('chart.editDialog.allowsPostingHint') : t('chart.editDialog.adminOnly')
          }
          checked={allowsPosting}
          disabled={!canPosting}
          onChange={(event) => setAllowsPosting(event.target.checked)}
        />
        <Checkbox
          label={t('chart.form.requiresParty')}
          hint={canParty ? t('chart.form.requiresPartyHint') : t('chart.editDialog.adminOnly')}
          checked={requiresParty}
          disabled={!canParty}
          onChange={(event) => setRequiresParty(event.target.checked)}
        />
        <DialogActions>
          <DialogCancel onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel')}
          </DialogCancel>
          <Button type="submit" variant="primary" disabled={mutation.isPending}>
            {mutation.isPending ? t('chart.editDialog.submitting') : t('chart.editDialog.submit')}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
