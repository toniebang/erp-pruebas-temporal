import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useServices } from '../app/servicesContext';
import { isRecord } from '../api/contract';
import { isApiError } from '../api/errors';
import { invoicePath } from '../api/purchaseInvoices';
import { salesInvoiceEndpoint } from '../api/salesInvoices';
import { Button } from '../components/Button';
import { Notice } from '../components/Notice';
import { describeApiError } from './apiErrorMessage';

type Lease = { token: string; until: number };

/** Una clave distinta por formulario, incluso en dos pestañas de la misma cuenta. */
export function useDraftLock(kind: 'sales' | 'purchases', id: string | undefined) {
  const { client } = useServices();
  const { t } = useTranslation();
  const [generation, retry] = useState(0);
  const [lease, setLease] = useState<Lease | null>(null);
  const [failure, setFailure] = useState<unknown>(null);
  useEffect(() => {
    if (!id) return;
    const path = (kind === 'sales' ? salesInvoiceEndpoint(id) : invoicePath(id)) + 'edit-lock/';
    const token = crypto.randomUUID();
    let stopped = false;
    const isStopped = () => stopped;
    let pending = false;
    let renew: number | undefined;
    let expire: number | undefined;
    const request = (operation: 'acquire' | 'renew' | 'release') =>
      client.request(path, {
        method: 'POST',
        body: { operation, token },
        keepalive: operation === 'release',
      });
    function stop() {
      stopped = true;
      window.clearTimeout(renew);
      window.clearTimeout(expire);
    }
    function release() {
      void request('release').catch(() => undefined);
    }
    function lost(error: unknown) {
      stop();
      setLease(null);
      setFailure(error);
    }
    async function update(operation: 'acquire' | 'renew') {
      if (stopped || pending) return;
      pending = true;
      const start = Date.now();
      try {
        const result = await request(operation);
        if (isStopped()) {
          release();
          return;
        }
        if (!isRecord(result) || typeof result['ttl'] !== 'number' || result['ttl'] < 10)
          throw new Error();
        const until = start + result['ttl'] * 1000;
        if (until <= Date.now()) throw new Error();
        setLease({ token, until });
        window.clearTimeout(expire);
        expire = window.setTimeout(() => lost(new Error()), until - Date.now());
        renew = window.setTimeout(() => void update('renew'), (until - Date.now()) / 3);
      } catch (error) {
        if (!isStopped()) {
          if (operation === 'renew' || !isApiError(error)) release();
          lost(error);
        }
      } finally {
        pending = false;
      }
    }
    function leave() {
      stop();
      release();
    }
    function returnToPage(event: PageTransitionEvent) {
      if (event.persisted) lost(new Error());
    }
    void Promise.resolve().then(() => update('acquire'));
    window.addEventListener('pagehide', leave);
    window.addEventListener('pageshow', returnToPage);
    return () => {
      window.removeEventListener('pagehide', leave);
      window.removeEventListener('pageshow', returnToPage);
      if (!stopped && !pending) release();
      stop();
    };
  }, [client, generation, id, kind]);

  const blocker =
    !id || lease ? null : failure === null ? (
      <Notice>{t('invoiceEdit.checking')}</Notice>
    ) : (
      <Notice variant="warning">
        <p>{isApiError(failure) ? describeApiError(failure, t).message : t('invoiceEdit.lost')}</p>
        <Button
          onClick={() => {
            setFailure(null);
            retry((n) => n + 1);
          }}
        >
          {t('invoiceEdit.retry')}
        </Button>
      </Notice>
    );
  return {
    blocker,
    token: lease?.token,
    canSave: () => !id || (lease !== null && Date.now() < lease.until),
  };
}
