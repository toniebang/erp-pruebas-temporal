import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { pendingPayroll } from '../api/monthly';
import { useServices } from '../app/servicesContext';
import { useCompany } from '../company/useCompany';
import { Icon } from '../components/Icon';
import { useFormat } from '../format/useFormat';
import styles from './PayrollIndicator.module.css';

const REFRESH = 5 * 60_000;

/**
 * Aviso de la barra superior (D-294): las nóminas de un mes están revisadas y listas para
 * aprobar o, ya aprobadas, por pagar. Lleva a ese mes. Sin nada pendiente no aparece, y si
 * no se puede consultar tampoco: es una ayuda, no un dato que falte en pantalla.
 */
export function PayrollIndicator() {
  const { t } = useTranslation();
  const fmt = useFormat();
  const { client } = useServices();
  const company = useCompany();
  const admin = company.role === 'admin';
  const { data } = useQuery({
    queryKey: ['payroll', company.id, 'monthly', 'pending'],
    queryFn: ({ signal }) => pendingPayroll(client, signal),
    refetchInterval: REFRESH,
    retry: false,
  });
  const ready = data?.ready[0];
  // Solo un administrador paga: a los demás no les espera nada.
  const item = ready ?? (admin ? data?.unpaid[0] : undefined);
  if (!item) return null;
  const state = ready ? 'ready' : 'unpaid';
  const label = [
    t(`payrollAlert.${state}Label`, { count: item.employees, month: fmt.month(item.month) }),
    ready && (!admin ? t('payrollAlert.byAdmin') : ready.own && t('payrollAlert.byOther')),
  ]
    .filter(Boolean)
    .join(' ');
  return (
    <Link
      to={'/payroll/monthly?month=' + item.month.slice(0, 7)}
      className={styles.indicator}
      data-state={state}
      aria-label={label}
      title={label}
    >
      <span className={styles.icon}>
        <Icon name={ready ? 'approve' : 'wallet'} size={20} />
        <span className={styles.badge}>{item.employees}</span>
      </span>
      <span className={styles.caption}>
        {t('nav.payroll')}
        <strong>{t(`payrollAlert.${state}`)}</strong>
      </span>
    </Link>
  );
}
