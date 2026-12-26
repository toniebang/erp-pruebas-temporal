import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { pendingPayments, postPayroll } from '../api/monthly';
import { useServices } from '../app/servicesContext';
import { useCompany } from '../company/useCompany';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { DateField } from '../components/DateField';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { Notice } from '../components/Notice';
import { QueryBoundary } from '../components/QueryBoundary';
import { sumDecimals } from '../format/decimalMath';
import { isValidIsoDate } from '../format/today';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { newIdempotencyKey } from '../parties/partyForm';
import styles from './Employees.module.css';
import ui from './Payroll.module.css';
import { Method } from './PayrollUI';
import { SlipChanges } from './SlipChanges';

const METHODS = ['transfer', 'cash'] as const;

/**
 * Pagar de una vez a todos los que quedan pendientes en el mes, también los de otras
 * páginas. Se revisa quién y cuánto; los importes son los saldos y no se editan. Cada forma
 * de pago lleva su referencia.
 */
export function PayAllDialog({
  month,
  period,
  close,
  done,
}: {
  month: string;
  period: string;
  close: () => void;
  done: () => void;
}) {
  const { t } = useTranslation();
  const fmt = useFormat();
  const today = useBusinessToday();
  const { client } = useServices();
  const company = useCompany();
  const cache = useQueryClient();
  const [date, setDate] = useState(today);
  const [references, setReferences] = useState({ cash: '', transfer: '' });
  const [key] = useState(newIdempotencyKey);
  const queryKey = ['payroll', company.id, 'monthly'];
  const query = useQuery({
    queryKey: [...queryKey, 'pending', month],
    queryFn: ({ signal }) => pendingPayments(client, month, signal),
    staleTime: 0,
    gcTime: 0,
  });
  const groups = METHODS.map((method) => ({
    method,
    rows: query.data?.results.filter((r) => r.method === method) ?? [],
  })).filter((group) => group.rows.length > 0);
  const ready =
    groups.length > 0 &&
    !query.isFetching &&
    isValidIsoDate(date) &&
    date >= month &&
    date <= today &&
    groups.every(({ method }) => references[method].trim() !== '');
  const save = useMutation({
    mutationKey: queryKey,
    gcTime: 0,
    retry: false,
    mutationFn: () =>
      postPayroll(client, 'pay-all', {
        month,
        date,
        request_key: key,
        references: Object.fromEntries(
          groups.map(({ method }) => [method, references[method].trim()]),
        ),
        // Lo que se ha revisado: si ya no es lo mismo, el servidor no paga nada.
        count: query.data?.count,
        total: query.data?.total,
        fingerprint: query.data?.fingerprint,
      }),
    onSuccess: async () => {
      await cache.invalidateQueries({ queryKey });
      done();
    },
    onError: () => {
      void cache.invalidateQueries({ queryKey });
    },
  });
  return (
    <Dialog
      icon="wallet"
      className={ui.dialog}
      title={t('salaryPayments.payAll') + ' · ' + period}
      busy={save.isPending}
      onClose={close}
      wide
    >
      <QueryBoundary
        query={query}
        loadingText={t('advances.loading')}
        errorTitle={t('monthlyPayroll.error')}
      >
        {(data) => (
          <form
            className={styles.form}
            onSubmit={(event) => {
              event.preventDefault();
              if (ready && !save.isPending) save.mutate();
            }}
          >
            {data.count === 0 ? (
              <Notice>{t('salaryPayments.nothingPending')}</Notice>
            ) : (
              <>
                <div className={ui.paymentTotal}>
                  <span>{t('salaryPayments.people', { count: data.count })}</span>
                  <span>
                    {t('salaryPayments.total')}
                    <strong>
                      {fmt.amount(data.total)} {'XAF'}
                    </strong>
                  </span>
                </div>
                <div className={styles.grid}>
                  <DateField
                    label={t('salaryPayments.date')}
                    min={month}
                    max={today}
                    value={date}
                    onChange={setDate}
                  />
                  {groups.map(({ method }) => (
                    <Field
                      key={method}
                      required
                      maxLength={80}
                      label={t(`salaryPayments.${method}`)}
                      value={references[method]}
                      onChange={(e) => setReferences({ ...references, [method]: e.target.value })}
                    />
                  ))}
                </div>
                {data.results
                  .filter((r) => r.method === 'transfer' && r.changes.length > 0)
                  .map((r) => (
                    <Notice key={r.id} variant="warning">
                      <strong>{t('salaryPayments.accountChanged', { name: r.name })}</strong>
                      <SlipChanges changes={r.changes} />
                    </Notice>
                  ))}
                <div
                  className={ui.payees}
                  role="region"
                  aria-label={t('salaryPayments.payees')}
                  // Con muchos empleados se desplaza: también con el teclado.
                  tabIndex={0}
                >
                  {groups.map(({ method, rows }) => (
                    <section key={method}>
                      <header>
                        <Method method={method} />
                        <strong>
                          {fmt.amount(sumDecimals(rows.map((r) => r.due)))} {'XAF'}
                        </strong>
                      </header>
                      <ul>
                        {rows.map((r) => (
                          <li key={r.id}>
                            <span>
                              {r.name} <small>{r.code}</small>
                            </span>
                            <span>{fmt.amount(r.due)}</span>
                          </li>
                        ))}
                      </ul>
                    </section>
                  ))}
                </div>
                <Notice variant="warning">{t('salaryPayments.warning')}</Notice>
              </>
            )}
            {save.isError && <ApiErrorNotice error={save.error} omitFieldErrors={false} />}
            <DialogActions>
              <DialogCancel onClick={close} disabled={save.isPending}>
                {t('common.cancel')}
              </DialogCancel>
              {data.count > 0 && (
                <Button type="submit" variant="primary" disabled={!ready || save.isPending}>
                  <Icon name="check" size={16} />
                  {t('salaryPayments.recordAll')}
                </Button>
              )}
            </DialogActions>
          </form>
        )}
      </QueryBoundary>
    </Dialog>
  );
}
