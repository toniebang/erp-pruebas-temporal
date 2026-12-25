export const EMPLOYEES_PATH = '/payroll/employees';

export function employeePath(id: string) {
  return `${EMPLOYEES_PATH}/${encodeURIComponent(id)}`;
}
