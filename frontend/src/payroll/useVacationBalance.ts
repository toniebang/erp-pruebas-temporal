import { useQuery } from '@tanstack/react-query';
import { vacationBalance } from '../api/vacations';
import { useServices } from '../app/servicesContext';

export function useVacationBalance(company: string, id: string, page: number, enabled = true) {
  const { client } = useServices();
  return useQuery({
    queryKey: ['payroll', company, 'vacations', id, page],
    queryFn: ({ signal }) => vacationBalance(client, id, page, signal),
    enabled,
    gcTime: 0,
  });
}
