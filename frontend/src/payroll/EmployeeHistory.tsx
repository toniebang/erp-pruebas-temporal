import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { LIST_PAGE_SIZE } from '../api/contract';
import { history, positionLabel, type Employee } from '../api/payroll';
import { useServices } from '../app/servicesContext';
import { Pager } from '../components/Pager';
import { QueryBoundary } from '../components/QueryBoundary';
import { useFormat } from '../format/useFormat';
import styles from './Employees.module.css';

interface Props {
  employee: Employee;
  companyId: string;
}

const events = {
  conditions: 'conditions',
  register: 'registered',
  renew: 'renewed',
  terminate: 'ended',
  rehire: 'rehired',
} as const;
/** Versiones de la ficha, de la más reciente a la más antigua. */
export function HistoryList({ employee, companyId }: Props) {
  const { t, i18n } = useTranslation();
  const { client } = useServices();
  const format = useFormat();
  const [page, setPage] = useState(1);
  const query = useQuery({
    queryKey: ['payroll', companyId, 'history', employee.employee_id, page],
    queryFn: ({ signal }) => history(client, employee, page, signal),
    gcTime: 0,
  });
  return (
    <QueryBoundary query={query} loadingText={t('payroll.loading')} errorTitle={t('payroll.error')}>
      {(data) => (
        <>
          {data.results.map((row) => (
            <div className={styles.revision} key={row.version}>
              <span>
                {format.date(row.effective_from)} · {t(`payroll.contract.${events[row.event]}`)}
                {row.contract_start && (
                  <>
                    <br />
                    {format.date(row.contract_start)} –{' '}
                    {row.contract_end
                      ? format.date(row.contract_end)
                      : t('payroll.contract.permanent')}
                  </>
                )}
                {row.inactive_from && (
                  <>
                    <br />
                    {t('payroll.contract.terminated')} · {format.date(row.inactive_from)} ·{' '}
                    {row.exit_reason}
                  </>
                )}
              </span>
              <span>
                {row.name} · {positionLabel(row, i18n.language)}
                <br />
                {row.department} · {t(`payroll.${row.schedule}`)}
              </span>
              <strong className="num">
                {format.amount(row.base_salary, { currency: 'XAF', withCurrencyCode: true })}
              </strong>
            </div>
          ))}
          <Pager
            label={t('payroll.history')}
            page={page}
            pages={Math.ceil(data.count / LIST_PAGE_SIZE)}
            onPage={setPage}
          />
        </>
      )}
    </QueryBoundary>
  );
}

/** El mismo historial, plegado, dentro de un diálogo. */
export function History(props: Props) {
  const { t } = useTranslation();
  return (
    <details className={styles.history}>
      <summary>{t('payroll.history')}</summary>
      <HistoryList {...props} />
    </details>
  );
}
