import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { type AuditPerson, type AuditRecord } from '../api/audit';
import { isRecord } from '../api/contract';
import { isIsoInstant } from '../api/usersContract';
import { isValidIsoDate } from '../format/today';
import { stripControlChars } from '../format/unicodeText';
import { useFormat } from '../format/useFormat';

type Labels = Partial<Record<string, string>>;

const MONTH = /^\d{4}-\d{2}$/;
const DECIMAL = /^-?\d+(\.\d+)?$/;
/** Campos con un mes guardado como su primer día. */
const MONTH_FIELDS = new Set(['month', 'payroll_month', 'first_month']);
/** Campos con importes, cantidades o porcentajes guardados como texto. */
const NUMBER_FIELDS = new Set(
  (
    'absence_cost amount amount_currency balance base_salary credit days day_overtime_rate debit ' +
    'deductions discount_percent employer_rate exchange_rate exempt extra fund fund_rate gross ' +
    'hours installment net night_overtime_rate other paid quantity salary share_capital social ' +
    'social_rate supplier_total tax total unit_price'
  ).split(' '),
);
/** Listas de nombres de campos cuyo texto no se guarda. */
const FIELD_LISTS = new Set(['text_changed', 'contact_fields_set', 'contact_fields_changed']);

/**
 * La auditoría en palabras: nombres de campos, valores, personas y documentos en el idioma
 * de la interfaz. Lo que no está traducido se muestra tal cual, nunca se esconde.
 */
export function useAuditText() {
  const { t } = useTranslation();
  const format = useFormat();
  return useMemo(() => {
    const kinds = t('audit.kinds', { returnObjects: true }) as Labels;
    const actions = t('audit.actions', { returnObjects: true }) as Labels;
    const areas = t('audit.areas', { returnObjects: true }) as Labels;
    const fields = t('audit.fields', { returnObjects: true }) as Labels;
    const values = t('audit.values', { returnObjects: true }) as Partial<Record<string, Labels>>;

    const field = (key: string) => fields[key] ?? key;

    const scalar = (key: string, value: unknown, names: AuditRecord['names']): string => {
      if (value === null || value === undefined || value === '') return t('audit.none');
      if (typeof value === 'boolean') return value ? t('audit.yes') : t('audit.no');
      if (typeof value === 'number') return names[key]?.[String(value)] ?? String(value);
      if (typeof value !== 'string') return JSON.stringify(value);
      const known = values[key]?.[value];
      if (known !== undefined) return known;
      if (MONTH_FIELDS.has(key) && isValidIsoDate(value)) return format.month(value);
      if (isValidIsoDate(value)) return format.date(value);
      if (isIsoInstant(value)) return format.dateTime(value);
      if (NUMBER_FIELDS.has(key) && DECIMAL.test(value)) return format.amount(value);
      return stripControlChars(value);
    };

    /** Una entrada por línea: las líneas de un asiento o de una factura son objetos. */
    const lines = (key: string, value: unknown, names: AuditRecord['names']): string[] => {
      if (Array.isArray(value)) {
        if (value.length === 0) return [t('audit.none')];
        if (FIELD_LISTS.has(key)) return [value.map((item) => field(String(item))).join(', ')];
        if (value.some(isRecord)) return value.flatMap((item) => lines(key, item, names));
        return [value.map((item) => scalar(key, item, names)).join(', ')];
      }
      if (isRecord(value)) {
        const parts = Object.entries(value)
          .filter(([, item]) => item !== null && item !== '' && item !== '0' && item !== '0.00')
          .filter(([name]) => name !== 'id')
          .map(([name, item]) => `${field(name)}: ${lines(name, item, names).join('; ')}`);
        return [parts.length > 0 ? parts.join(' · ') : t('audit.none')];
      }
      return [scalar(key, value, names)];
    };

    const reference = (record: AuditRecord) =>
      stripControlChars(record.reference)
        .split(' · ')
        .map((part) => {
          if (MONTH.test(part) && isValidIsoDate(`${part}-01`)) return format.month(`${part}-01`);
          const [start = '', end = '', ...rest] = part.split('/');
          return rest.length === 0 && isValidIsoDate(start) && isValidIsoDate(end)
            ? `${format.date(start)} – ${format.date(end)}`
            : part;
        })
        .join(' · ');

    const personName = (person: AuditPerson) =>
      stripControlChars(person.fullName).trim() ||
      stripControlChars(person.email ?? '') ||
      t('audit.formerUser');

    return {
      kind: (record: AuditRecord) => kinds[record.kind] ?? record.objectType,
      action: (record: AuditRecord) => actions[record.action] ?? record.action,
      area: (key: string) => areas[key] ?? key,
      known: (key: string) => fields[key] !== undefined,
      field,
      lines,
      reference,
      personName,
      person: (record: AuditRecord) => (record.user ? personName(record.user) : t('audit.system')),
    };
  }, [t, format]);
}
