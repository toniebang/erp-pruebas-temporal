import { useQuery } from '@tanstack/react-query';
import { apiConfig } from '../api/config';
import { ContractError, isRecord, requireId, requireString } from '../api/contract';
import { useServices } from '../app/servicesContext';
import { useCompany } from '../company/useCompany';
import { queryKeys } from '../data/queryKeys';

const automatic = [
  'sales',
  'purchases',
  'periods',
  'issued',
  'received',
  'parties',
  'chronology',
] as const;
const manual = ['depreciation', 'accruals', 'closingEntries', 'statements'] as const;
const keys = [...automatic, ...manual];
type Key = (typeof keys)[number];
export interface Task {
  key: Key;
  status: 'pending' | 'done' | 'manual';
  count: number;
  items: { id: string; label: string }[];
  page: number;
  pages: number;
  available?: number;
  difference?: string;
}

function check(condition: unknown): asserts condition {
  if (!condition) throw new ContractError('Estado de cierre incoherente');
}

function integer(value: unknown): number {
  check(typeof value === 'number' && Number.isSafeInteger(value) && value >= 0);
  return value;
}

/** Detalle que el resumen del dashboard no lleva (B1 de la revisión de seguridad). */
const DETAIL_FIELDS = ['items', 'page', 'pages', 'difference'] as const;

function parseTask(key: Key, raw: unknown, summary: boolean): Task {
  check(isRecord(raw));
  if (summary) check(DETAIL_FIELDS.every((field) => !(field in raw)));
  const status = raw['status'];
  const base = { key, items: [], page: 1, pages: 1 };
  if (manual.some((k) => k === key)) {
    check(status === 'manual');
    return { ...base, status, count: 0 };
  }
  const count = integer(raw['count']);
  check(status === 'pending' || status === 'done');
  check((status === 'done') === (count === 0));
  const task: Task = { ...base, status, count };
  if (key === 'periods') {
    task.available = integer(raw['available']);
    check(task.available <= count);
  } else if (summary) {
    // Resumen: solo el recuento (los cuadres de libros, 0 o 1).
    if (key === 'issued' || key === 'received') check(count <= 1);
  } else if (key === 'issued' || key === 'received') {
    task.difference = requireString(raw, 'difference');
    check(/^-?\d+(?:\.\d+)?$/.test(task.difference));
    check((status === 'done') === /^-?0+(?:\.0+)?$/.test(task.difference));
  } else {
    task.page = integer(raw['page']);
    task.pages = integer(raw['pages']);
    check(task.page > 0 && task.page <= Math.max(1, task.pages));
    const items = raw['items'];
    check(Array.isArray(items) && items.length <= count);
    task.items = items.map((item: unknown) => {
      check(isRecord(item));
      const id = requireId(item, 'id');
      check(/^[1-9]\d*$/.test(id));
      return { id, label: requireString(item, 'label') };
    });
  }
  return task;
}

/**
 * `summary`: resumen del dashboard de Inicio (sin listas ni diferencias: las tareas
 * llegan sin `items`, `page`, `pages` ni `difference`, y si llegan, el contrato está roto).
 */
export function parseStatus(raw: unknown, year: string, { summary = false } = {}) {
  check(isRecord(raw) && requireId(raw, 'fiscal_year') === year);
  const rows = raw['tasks'];
  check(Array.isArray(rows) && rows.length === keys.length);
  const tasks = keys.map((key) =>
    parseTask(
      key,
      rows.find((row: unknown) => isRecord(row) && row['key'] === key),
      summary,
    ),
  );
  const done = tasks.filter((task) => task.status === 'done').length;
  const total = automatic.length;
  return { tasks, done, total, pending: total - done, percent: Math.round((100 * done) / total) };
}

export type Status = ReturnType<typeof parseStatus>;
export interface Selection {
  task: Key;
  page: number;
}

export function useCloseStatus(year: string, selection?: Selection) {
  const company = useCompany();
  const { client } = useServices();
  const suffix =
    selection && selection.page > 1
      ? '?task=' + selection.task + '&page=' + String(selection.page)
      : '';
  return useQuery({
    queryKey: [...queryKeys.closing(company.id), year, suffix],
    queryFn: async ({ signal }) =>
      parseStatus(
        await client.request(
          apiConfig.endpoints.fiscalYears + encodeURIComponent(year) + '/close-status/' + suffix,
          { signal },
        ),
        year,
      ),
  });
}
