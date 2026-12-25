import type { ReportPeriod } from '../api/contract';
import { useFiscalYears } from '../data/accountingQueries';
import { useBusinessToday } from '../format/useBusinessToday';

/** Fechas del ejercicio que contiene hoy; null si aún no han cargado o no hay ninguno. */
export function useCurrentFiscalYearPeriod(companyId: string): ReportPeriod | null {
  const today = useBusinessToday();
  const { data } = useFiscalYears(companyId);
  const year = data?.find((item) => item.startDate <= today && today <= item.endDate);
  return year ? { dateFrom: year.startDate, dateTo: year.endDate } : null;
}
