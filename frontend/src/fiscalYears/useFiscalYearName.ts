import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import type { FiscalYear } from '../api/contract';
import { useFiscalYears } from '../data/accountingQueries';

/** Años del ejercicio: «2026» o, si abarca dos años, «2026–2027» (con el texto del idioma). */
export function fiscalYearYears(
  year: Pick<FiscalYear, 'startDate' | 'endDate'>,
  span: (startYear: string, endYear: string) => string,
): string {
  const startYear = year.startDate.slice(0, 4);
  const endYear = year.endDate.slice(0, 4);
  return startYear === endYear ? startYear : span(startYear, endYear);
}

/**
 * Nombre corto de un ejercicio por su id («2026»), para acompañar al número de registro,
 * que vuelve a 1 en cada ejercicio (migración 0021). null mientras la lista de ejercicios
 * no ha cargado, si falla o si el id no está en ella: quien lo usa muestra entonces solo
 * el número, sin inventar el ejercicio.
 */
export function useFiscalYearName(companyId: string): (fiscalYearId: string) => string | null {
  const { t } = useTranslation();
  const { data } = useFiscalYears(companyId);
  return useCallback(
    (fiscalYearId: string) => {
      const year = data?.find((item) => item.id === fiscalYearId);
      return year
        ? fiscalYearYears(year, (startYear, endYear) =>
            t('fiscal.yearSpan', { startYear, endYear }),
          )
        : null;
    },
    [data, t],
  );
}
