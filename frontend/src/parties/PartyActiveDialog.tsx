import { useTranslation } from 'react-i18next';
import type { Party } from '../api/contract';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { useSetPartyActive } from '../data/partyQueries';
import styles from './Parties.module.css';

export interface PartyActiveDialogProps {
  companyId: string;
  party: Party;
  onClose: () => void;
  onDone: (party: Party) => void;
}

/**
 * Confirmación para activar o desactivar un tercero. Si el backend lo impide (saldo
 * distinto de cero en alguna cuenta), su motivo se muestra aquí mismo.
 */
export function PartyActiveDialog({ companyId, party, onClose, onDone }: PartyActiveDialogProps) {
  const { t } = useTranslation();
  const mutation = useSetPartyActive(companyId);
  const activate = !party.isActive;
  const params = { name: party.name };

  const confirm = () => {
    if (mutation.isPending) return;
    mutation.reset();
    mutation.mutate({ partyId: party.id, active: activate }, { onSuccess: onDone });
  };

  const submitText = activate
    ? mutation.isPending
      ? t('parties.activeDialog.activating')
      : t('parties.activeDialog.activateSubmit')
    : mutation.isPending
      ? t('parties.activeDialog.deactivating')
      : t('parties.activeDialog.deactivateSubmit');

  return (
    <Dialog
      icon="parties"
      title={
        activate
          ? t('parties.activeDialog.activateTitle', params)
          : t('parties.activeDialog.deactivateTitle', params)
      }
      onClose={onClose}
      busy={mutation.isPending}
    >
      <div className={styles.form}>
        <p>
          {activate
            ? t('parties.activeDialog.activateText', params)
            : t('parties.activeDialog.deactivateText', params)}
        </p>
        {mutation.isError && <ApiErrorNotice error={mutation.error} />}
        <DialogActions>
          <Button onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel')}
          </Button>
          <Button variant="primary" onClick={confirm} disabled={mutation.isPending}>
            {submitText}
          </Button>
        </DialogActions>
      </div>
    </Dialog>
  );
}
