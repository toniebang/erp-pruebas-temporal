import { type SyntheticEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { type Party, partyCreateBody, parsePartyValidationErrors } from '../api/contract';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { useFocusFirstInvalid } from '../components/useFocusFirstInvalid';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { describeApiError } from '../data/apiErrorMessage';
import { useCreateParty } from '../data/partyQueries';
import {
  formToInput,
  newIdempotencyKey,
  type PartyFormErrors,
  type PartyFormValues,
  validatePartyForm,
} from './partyForm';
import { PartyFormFields } from './PartyFormFields';
import styles from './Parties.module.css';

/**
 * Claves `Idempotency-Key` ya usadas, por contenido enviado (JSON del cuerpo → clave).
 * Se recuerdan todas, no solo la última: si el envío A se cortó (quizá se guardó), luego
 * se probó B y se vuelve a A, A reutiliza su clave y el servidor no lo duplica.
 */
export type IdempotencyMemory = Map<string, string>;

export interface CreatePartyDialogProps {
  companyId: string;
  withContact: boolean;
  /** Lo escrito vive en la pantalla: si el diálogo se cierra por un error, no se pierde. */
  values: PartyFormValues;
  onChange: (values: PartyFormValues) => void;
  /**
   * Claves `Idempotency-Key` por contenido, guardadas en la pantalla (sobreviven al
   * cierre del diálogo): si se reintenta con un contenido ya enviado (p. ej. tras un
   * corte de red sin saber si se guardó), el servidor devuelve el tercero ya creado en
   * vez de crear otro.
   */
  idempotencyKeys: IdempotencyMemory;
  onClose: () => void;
  onCreated: (party: Party) => void;
}

/** Alta de un tercero con validación en el navegador y errores del servidor por campo. */
export function CreatePartyDialog({
  companyId,
  withContact,
  values,
  onChange,
  idempotencyKeys,
  onClose,
  onCreated,
}: CreatePartyDialogProps) {
  const { t } = useTranslation();
  const mutation = useCreateParty(companyId);
  const [errors, setErrors] = useState<PartyFormErrors>({});
  const { formRef, focusFirstInvalid } = useFocusFirstInvalid();
  const submitGuard = useSubmitGuard();

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (mutation.isPending) return;
    const found = validatePartyForm(values, t, withContact);
    setErrors(found);
    if (Object.keys(found).length > 0) {
      focusFirstInvalid();
      return;
    }
    if (!submitGuard.acquire()) return;
    const input = formToInput(values, withContact);
    const body = JSON.stringify(partyCreateBody(input));
    let key = idempotencyKeys.get(body);
    if (key === undefined) {
      key = newIdempotencyKey();
      idempotencyKeys.set(body, key);
    }
    mutation.reset();
    mutation.mutate(
      { input, idempotencyKey: key },
      {
        onSettled: submitGuard.release,
        onSuccess: (party) => {
          // Creado: otra alta idéntica después es otro tercero (clave nueva).
          idempotencyKeys.delete(body);
          onCreated(party);
        },
        onError: (error) => {
          setErrors(describeApiError(error, t, parsePartyValidationErrors).fields);
          focusFirstInvalid();
        },
      },
    );
  };

  return (
    <Dialog
      keepsDraft
      icon="parties"
      title={t('parties.createDialog.title')}
      onClose={onClose}
      busy={mutation.isPending}
      wide
    >
      <form ref={formRef} className={styles.form} onSubmit={onSubmit} noValidate>
        {mutation.isError && (
          <ApiErrorNotice error={mutation.error} parseErrors={parsePartyValidationErrors} />
        )}
        <PartyFormFields
          values={values}
          onChange={onChange}
          errors={errors}
          withContact={withContact}
        />
        <DialogActions>
          <DialogCancel onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel')}
          </DialogCancel>
          <Button type="submit" variant="primary" disabled={mutation.isPending}>
            {mutation.isPending
              ? t('parties.createDialog.submitting')
              : t('parties.createDialog.submit')}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
