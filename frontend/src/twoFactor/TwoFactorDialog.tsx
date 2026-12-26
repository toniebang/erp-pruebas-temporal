import { useQuery } from '@tanstack/react-query';
import { type ReactNode, type SyntheticEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  disableTwoFactor,
  fetchTwoFactor,
  forgetTrustedDevices,
  renewRecoveryCodes,
  type TwoFactorDetails,
} from '../api/twoFactor';
import { useServices } from '../app/servicesContext';
import { useAuth, useCurrentUser } from '../auth/authContext';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { LockSwitch } from '../components/LockSwitch';
import { Notice } from '../components/Notice';
import { queryKeys } from '../data/queryKeys';
import { QueryBoundary } from '../components/QueryBoundary';
import { useFormat } from '../format/useFormat';
import { CodeField } from './CodeField';
import { RecoveryCodes } from './RecoveryCodes';
import styles from './TwoFactor.module.css';
import { TwoFactorErrorNotice } from './TwoFactorErrorNotice';
import { TwoFactorSetup } from './TwoFactorSetup';
import { useAction } from './useAction';

type View =
  | { kind: 'summary' }
  | { kind: 'setup' }
  | { kind: 'renew' }
  | { kind: 'disable' }
  | { kind: 'codes'; codes: string[] };

/** Con estos códigos de recuperación o menos, se avisa. */
const FEW_CODES = 3;

/** Verificación en dos pasos propia: activarla, cambiar de móvil, códigos y dispositivos. */
export function TwoFactorDialog({
  onClose,
  onActivated,
}: {
  onClose: () => void;
  /** Se abre solo para activarla: empieza por ahí y avisa al terminar, sin el resumen. */
  onActivated?: () => void;
}) {
  const { t } = useTranslation();
  const { client } = useServices();
  const { reconcile } = useAuth();
  const { company } = useCurrentUser();
  const action = useAction();
  const [view, setView] = useState<View>({ kind: onActivated ? 'setup' : 'summary' });
  const [message, setMessage] = useState<string | null>(null);
  const query = useQuery({
    queryKey: queryKeys.twoFactor(company.id),
    queryFn: ({ signal }) => fetchTwoFactor(client, signal),
    staleTime: 0,
  });

  const show = (next: View) => {
    action.clearError();
    setMessage(null);
    setView(next);
  };
  /** Ha cambiado: se vuelve al resumen con el estado del servidor (y el aviso, si procede). */
  const changed = (text: string | null) => {
    show({ kind: 'summary' });
    setMessage(text);
    void query.refetch();
    reconcile();
  };
  const backToSummary = () => show({ kind: 'summary' });

  return (
    <Dialog
      icon="security"
      tone={view.kind === 'disable' ? 'danger' : 'primary'}
      title={t('twoFactor.title')}
      onClose={onClose}
      // Con los códigos a la vista, Esc no cierra: no se vuelven a mostrar.
      busy={action.busy || view.kind === 'codes'}
    >
      {view.kind === 'summary' && (
        <div className={styles.stack}>
          {message && <Notice variant="success">{message}</Notice>}
          <TwoFactorErrorNotice error={action.error} />
          <QueryBoundary
            query={query}
            loadingText={t('twoFactor.loading')}
            errorTitle={t('twoFactor.loadError')}
          >
            {(details) => (
              <Summary
                details={details}
                busy={action.busy}
                onView={(kind) => show({ kind })}
                onForget={() =>
                  void action.run(
                    () => forgetTrustedDevices(client),
                    () => changed(t('twoFactor.devicesForgotten')),
                  )
                }
              />
            )}
          </QueryBoundary>
          <DialogActions>
            <Button onClick={onClose} disabled={action.busy}>
              {t('common.close')}
            </Button>
            {query.data?.enabled === false && (
              <Button
                variant="primary"
                onClick={() => show({ kind: 'setup' })}
                disabled={action.busy}
              >
                {t('twoFactor.setup.begin')}
              </Button>
            )}
          </DialogActions>
        </div>
      )}
      {view.kind === 'setup' && (
        <TwoFactorSetup
          enabled={query.data?.enabled ?? false}
          action={action}
          onActivated={(codes) => show({ kind: 'codes', codes })}
          onCancel={onActivated ? onClose : backToSummary}
        />
      )}
      {view.kind === 'renew' && (
        <CodeForm
          text={t('twoFactor.renew.text')}
          submit={t('twoFactor.renew.submit')}
          action={action}
          onSubmit={(code) =>
            void action.run(
              () => renewRecoveryCodes(client, code),
              (codes) => show({ kind: 'codes', codes }),
            )
          }
          onCancel={backToSummary}
        />
      )}
      {view.kind === 'disable' && (
        <CodeForm
          text={t('twoFactor.disable.text')}
          submit={t('twoFactor.disable.submit')}
          action={action}
          onSubmit={(code) =>
            void action.run(
              () => disableTwoFactor(client, code),
              () => changed(t('twoFactor.disable.done')),
            )
          }
          onCancel={backToSummary}
        />
      )}
      {view.kind === 'codes' && (
        <RecoveryCodes
          codes={view.codes}
          onSaved={() => {
            changed(null);
            onActivated?.();
          }}
        />
      )}
    </Dialog>
  );
}

function Summary({
  details,
  busy,
  onView,
  onForget,
}: {
  details: TwoFactorDetails;
  busy: boolean;
  onView: (kind: 'setup' | 'renew' | 'disable') => void;
  onForget: () => void;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  if (!details.enabled) {
    return (
      <>
        <p>{t('twoFactor.about')}</p>
        {details.required && (
          <Notice variant="warning">
            {details.deadline === null
              ? t('twoFactor.mandatory')
              : t('twoFactor.mandatoryBefore', { date: format.dateTime(details.deadline) })}
          </Notice>
        )}
      </>
    );
  }
  return (
    <>
      <ul className={styles.facts}>
        <Fact text={t('twoFactor.active')}>
          <LockSwitch
            label={t('twoFactor.title')}
            locked
            hint={t(details.required ? 'twoFactor.cannotDisable' : 'twoFactor.disable.start')}
            disabled={busy || details.required}
            onClick={() => onView('disable')}
          />
        </Fact>
        <Fact text={t('twoFactor.setup.phone')}>
          <Button onClick={() => onView('setup')} disabled={busy}>
            {t('twoFactor.setup.change')}
          </Button>
        </Fact>
        <Fact text={t('twoFactor.codesLeft', { count: details.recoveryCodesLeft })}>
          <Button onClick={() => onView('renew')} disabled={busy}>
            {t('twoFactor.renew.start')}
          </Button>
        </Fact>
        <Fact
          text={
            details.trustedDevices > 0
              ? t('twoFactor.devices', { count: details.trustedDevices })
              : t('twoFactor.noDevices')
          }
        >
          {details.trustedDevices > 0 && (
            <Button onClick={onForget} disabled={busy}>
              {t('twoFactor.forgetDevices')}
            </Button>
          )}
        </Fact>
      </ul>
      {details.recoveryCodesLeft <= FEW_CODES && (
        <Notice variant="warning">{t('twoFactor.fewCodes')}</Notice>
      )}
      {details.required && <p>{t('twoFactor.cannotDisable')}</p>}
    </>
  );
}

/** Una línea del resumen: qué hay y qué se puede hacer con ello. */
function Fact({ text, children }: { text: string; children: ReactNode }) {
  return (
    <li className={styles.fact}>
      <span className={styles.factText}>{text}</span>
      {children}
    </li>
  );
}

function CodeForm({
  text,
  submit,
  action,
  onSubmit,
  onCancel,
}: {
  text: string;
  submit: string;
  action: ReturnType<typeof useAction>;
  onSubmit: (code: string) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const [code, setCode] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const onFormSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitted(true);
    if (code.trim() !== '') onSubmit(code.trim());
  };
  return (
    <form className={styles.stack} onSubmit={onFormSubmit} noValidate>
      <p>{text}</p>
      <TwoFactorErrorNotice error={action.error} />
      <CodeField
        value={code}
        onChange={setCode}
        error={action.error}
        missing={submitted && code.trim() === ''}
        hint={t('twoFactor.codeOrRecovery')}
        autoFocus
      />
      <DialogActions>
        <DialogCancel onClick={onCancel} disabled={action.busy}>
          {t('common.cancel')}
        </DialogCancel>
        <Button type="submit" variant="primary" disabled={action.busy}>
          {action.busy ? t('twoFactor.checking') : submit}
        </Button>
      </DialogActions>
    </form>
  );
}
