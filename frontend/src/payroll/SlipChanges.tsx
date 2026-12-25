import { useTranslation } from 'react-i18next';
import type { Slip } from '../api/monthly';
import { useFormat } from '../format/useFormat';
import { stripControlChars } from '../format/unicodeText';
import { display } from './payrollSettingsForm';

/** Qué cambió, de qué valor a cuál, quién y cuándo (D-252, D-281). */
export function SlipChanges({ changes }: { changes: Slip['changes'] }) {
  const { t } = useTranslation();
  const fmt = useFormat();
  const show = (field: Slip['changes'][number]['field'], value: string | null) => {
    if (field === 'account') return value ? stripControlChars(value) : t('payroll.profile.notSet');
    if (value === null) return t('monthlyPayroll.changeUnset');
    if (field === 'salary' || field === 'day_overtime_rate' || field === 'night_overtime_rate')
      return fmt.amount(value) + ' XAF';
    return display(field, value, fmt.locale) + ' %';
  };
  return (
    <ul>
      {changes.map((c, i) => (
        <li key={i}>
          {t('monthlyPayroll.change', {
            field: t(
              c.field === 'salary'
                ? 'monthlyPayroll.base'
                : c.field === 'account'
                  ? 'payroll.profile.account_number'
                  : `payrollSettings.fields.${c.field}`,
            ),
            before: show(c.field, c.before),
            after: show(c.field, c.after),
            author: c.author,
            date: fmt.dateTime(c.at),
          })}
        </li>
      ))}
    </ul>
  );
}
