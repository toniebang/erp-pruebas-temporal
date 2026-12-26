import { type SyntheticEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { type Party, partyEditBody, parsePartyValidationErrors } from '../api/contract';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Notice } from '../components/Notice';
import { useFocusFirstInvalid } from '../components/useFocusFirstInvalid';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { describeApiError } from '../data/apiErrorMessage';
import { useEditParty } from '../data/partyQueries';
import {
  formToInput,
  type PartyFormErrors,
  type PartyFormValues,
  partyToFormValues,
  validatePartyForm,
} from './partyForm';
import { PartyFormFields } from './PartyFormFields';
import styles from './Parties.module.css';

export interface EditPartyDialogProps {
  companyId: string;
  party: Party;
  onClose: () => void;
  onSaved: (party: Party) => void;
}

/**
 * Edición de un tercero: se envían solo los campos que cambian. Los datos de contacto
 * solo aparecen si el tercero los trae (el rol los ve).
 */
export function EditPartyDialog({ companyId, party, onClose, onSaved }: EditPartyDialogProps) {
  const { t } = useTranslation();
  const mutation = useEditParty(companyId);
  const withContact = party.contact !== null;
  const [values, setValues] = useState<PartyFormValues>(() => partyToFormValues(party));
  const [errors, setErrors] = useState<PartyFormErrors>({});
  const [noChanges, setNoChanges] = useState(false);
  const { formRef, focusFirstInvalid } = useFocusFirstInvalid();
  const submitGuard = useSubmitGuard();

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (mutation.isPending) return;
    const found = validatePartyForm(values, t, withContact);
    setErrors(found);
    setNoChanges(false);
    if (Object.keys(found).length > 0) {
      focusFirstInvalid();
      return;
    }
    const changes = partyEditBody(party, formToInput(values, withContact));
    if (Object.keys(changes).length === 0) {
      setNoChanges(true);
      return;
    }
    if (!submitGuard.acquire()) return;
    mutation.reset();
    mutation.mutate(
      { partyId: party.id, changes },
      {
        onSettled: submitGuard.release,
        onSuccess: onSaved,
        onError: (error) => {
          setErrors(describeApiError(error, t, parsePartyValidationErrors).fields);
          focusFirstInvalid();
        },
      },
    );
  };

  return (
    <Dialog
      icon="edit"
      title={t('parties.editDialog.title', { name: party.name })}
      onClose={onClose}
      busy={mutation.isPending}
      wide
    >
      <form ref={formRef} className={styles.form} onSubmit={onSubmit} noValidate>
        {mutation.isError && (
          <ApiErrorNotice error={mutation.error} parseErrors={parsePartyValidationErrors} />
        )}
        {noChanges && <Notice>{t('parties.editDialog.noChanges')}</Notice>}
        <PartyFormFields
          values={values}
          onChange={setValues}
          errors={errors}
          withContact={withContact}
        />
        <DialogActions>
          <DialogCancel onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel')}
          </DialogCancel>
          <Button type="submit" variant="primary" disabled={mutation.isPending}>
            {mutation.isPending
              ? t('parties.editDialog.submitting')
              : t('parties.editDialog.submit')}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
