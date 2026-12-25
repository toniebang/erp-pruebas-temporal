import type { AuditRecord } from '../api/audit';

export interface FieldChange {
  key: string;
  before: unknown;
  after: unknown;
}

export interface FieldValue {
  key: string;
  value: unknown;
}

/** Ids, huellas y procedencia técnica: se muestran aparte y plegados. */
const TECHNICAL = new Set(
  (
    'advance_id content_type employee_id entries first id invitation invoice_id ' +
    'last_posting_number migration operator previous previous_version ' +
    'registration_series_by_fiscal_year renumbered salary_payment sha256 size ' +
    'template token_renewed version warning_codes'
  ).split(' '),
);
/** Listas de dos elementos que no son [anterior, nuevo]. */
const LISTS = new Set([
  'adopted_children',
  'codes',
  'grouping_codes',
  'party_codes',
  'contact_fields_changed',
  'contact_fields_set',
  'salary_payments',
  'text_changed',
  'warning_codes',
  'warnings',
]);

function isPair(key: string, value: unknown, action: string): value is [unknown, unknown] {
  if (!Array.isArray(value) || value.length !== 2 || LISTS.has(key)) return false;
  // Las líneas de un alta o un borrado son una lista; en una modificación, [antes, ahora].
  return key !== 'lines' || (action === 'update' && value.every(Array.isArray));
}

/** Separa lo que cambió (antes y ahora), los datos sueltos y lo técnico. */
export function splitChanges(record: AuditRecord, known: (key: string) => boolean) {
  const changed: FieldChange[] = [];
  const data: FieldValue[] = [];
  const technical: FieldValue[] = [];
  for (const [key, value] of Object.entries(record.changes)) {
    if (TECHNICAL.has(key) || !known(key)) technical.push({ key, value });
    else if (isPair(key, value, record.action))
      changed.push({ key, before: value[0], after: value[1] });
    else data.push({ key, value });
  }
  return { changed, data, technical };
}
