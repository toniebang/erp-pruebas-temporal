import { type ReactNode, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useCurrentUser } from '../auth/authContext';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { TwoFactorDialog } from './TwoFactorDialog';

/**
 * Para lo que pide un código en cada operación: a quien no tiene la verificación en dos
 * pasos se le explica y se le lleva a activarla; después sigue con lo que iba a hacer. Es
 * una ayuda: quien exige el código es el servidor.
 */
export function TwoFactorGate({
  text,
  onClose,
  children,
}: {
  /** Por qué hace falta aquí. */
  text: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const { twoFactor } = useCurrentUser();
  // Se decide al abrir: que `/me/` cambie no puede quitar de la vista los códigos de
  // recuperación, que solo se muestran una vez.
  const [step, setStep] = useState<'ask' | 'setup' | 'ready'>(
    twoFactor?.enabled === false ? 'ask' : 'ready',
  );
  if (step === 'ready') return children;
  if (step === 'setup')
    return <TwoFactorDialog onClose={onClose} onActivated={() => setStep('ready')} />;
  return (
    <Dialog icon="security" title={t('twoFactor.setup.start')} onClose={onClose}>
      <p>{text}</p>
      <DialogActions>
        <Button onClick={onClose}>{t('common.cancel')}</Button>
        <Button variant="primary" data-autofocus="" onClick={() => setStep('setup')}>
          {t('twoFactor.setup.begin')}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
