import { useTranslation } from 'react-i18next';
import { useFiscalYears } from '../data/accountingQueries';
import { fiscalYearContaining } from '../fiscalYears/fiscalYears';
import { stripControlChars } from '../format/unicodeText';
import { useBusinessToday } from '../format/useBusinessToday';
import styles from './CompanyHeader.module.css';
import { useCompany } from './useCompany';

/**
 * Empresa del menú lateral (en el sitio del antiguo selector): su nombre y, debajo, el
 * ejercicio que contiene la fecha de hoy (D-103; hoy es el de Africa/Malabo, como en el
 * backend). Fijos: la empresa es la de la dirección y no se cambia aquí.
 *
 * El nombre se pinta sin caracteres de control (`stripControlChars`): un control bidi
 * (U+202E y similares) haría que «Alfa SA ‮1202 oicicrejE» se leyera como «Alfa SA
 * Ejercicio 2021», un ejercicio que no es. `<bdi>` aísla además el nombre del texto vecino.
 */
export function CompanyHeader() {
  const company = useCompany();
  return (
    <div className={styles.company}>
      <p className={styles.name}>
        <bdi>{stripControlChars(company.name)}</bdi>
      </p>
      <CurrentFiscalYear companyId={company.id} />
    </div>
  );
}

/** «Ejercicio AAAA»; nada mientras carga, si falla o si hoy no cae en ningún ejercicio. */
function CurrentFiscalYear({ companyId }: { companyId: string }) {
  const { t } = useTranslation();
  const { data } = useFiscalYears(companyId);
  const today = useBusinessToday();
  const current = data ? fiscalYearContaining(data, today) : null;
  if (!current) return null;
  const startYear = current.startDate.slice(0, 4);
  const endYear = current.endDate.slice(0, 4);
  return (
    <p className={styles.fiscalYear}>
      {startYear === endYear
        ? t('company.fiscalYear', { year: startYear })
        : t('company.fiscalYearSpan', { startYear, endYear })}
    </p>
  );
}
