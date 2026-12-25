import { useTranslation } from 'react-i18next';
import { Icon } from '../components/Icon';
import ui from './Payroll.module.css';

const symbols = {
  paid: 'check',
  open: 'pending',
  pending: 'pending',
  partial: 'partial',
  cancelled: 'cancelEvent',
  zero: 'minus',
} as const;
export function Status({ state, label }: { state: keyof typeof symbols; label: string }) {
  return (
    <span className={ui.status} data-state={state}>
      <Icon name={symbols[state]} size={15} />
      {label}
    </span>
  );
}
export function Method({ method }: { method: string }) {
  const { t } = useTranslation();
  return (
    <span className={ui.method}>
      <Icon name={method === 'cash' ? 'advances' : 'bank'} size={16} />
      {t(method === 'cash' ? 'monthlyPayroll.cash' : 'monthlyPayroll.transfer')}
    </span>
  );
}
export function Progress({ value, total, label }: { value: string; total: string; label: string }) {
  return (
    <progress
      className={ui.progress}
      aria-label={label}
      max={Math.max(1, Number(total))}
      value={Math.max(0, Number(value))}
    />
  );
}
