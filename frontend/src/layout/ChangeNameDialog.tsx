import { type SyntheticEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { changeName } from '../api/profile';
import { useServices } from '../app/servicesContext';
import { useAuth, useCurrentUser } from '../auth/authContext';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Field } from '../components/Field';
import { useAction } from '../twoFactor/useAction';
import styles from '../twoFactor/TwoFactor.module.css';

const MAX_LENGTH = 200;

/** Cambiar el nombre propio (D-293): solo se muestra; no sirve para entrar ni da permisos. */
export function ChangeNameDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const { client } = useServices();
  const { reconcile } = useAuth();
  const { fullName } = useCurrentUser();
  const { busy, error, run } = useAction();
  const [name, setName] = useState(fullName);
  const next = name.trim();
  const blocked = busy || next === '' || next === fullName;
  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (blocked) return;
    void run(
      () => changeName(client, next),
      () => {
        reconcile(); // vuelve a pedir el usuario: el nombre nuevo sale en toda la interfaz
        onClose();
      },
    );
  };
  return (
    <Dialog icon="user" title={t('profile.name.title')} busy={busy} onClose={onClose}>
      <form className={styles.stack} onSubmit={onSubmit}>
        {error !== null && <ApiErrorNotice error={error} omitFieldErrors={false} />}
        <Field
          label={t('profile.name.label')}
          hint={t('profile.name.hint')}
          required
          autoComplete="name"
          maxLength={MAX_LENGTH}
          value={name}
          disabled={busy}
          onChange={(event) => setName(event.target.value)}
        />
        <DialogActions>
          <DialogCancel onClick={onClose} disabled={busy}>
            {t('common.cancel')}
          </DialogCancel>
          <Button type="submit" variant="primary" disabled={blocked}>
            {t('profile.name.save')}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
