import { isIsoInstant } from './usersContract';
import type { ApiClient } from './client';
import { apiConfig } from './config';
import {
  ContractError,
  isRecord,
  parseCountedPage,
  requireBoolean,
  requireDecimal,
  requireDate,
  requireInteger,
  requireString,
} from './contract';
import { positiveId } from './entryContract';

const base = apiConfig.endpoints.monthly;
export const fields = [
  'salary',
  'day_rate',
  'night_rate',
  'extra',
  'exempt',
  'absence_cost',
  'social',
  'fund',
  'tax',
  'other',
  'employer',
] as const;
/** Importes que fija el servidor con la ficha y los Ajustes de nómina (D-234). */
export const computedFields = [
  'salary',
  'day_rate',
  'night_rate',
  'social',
  'fund',
  'employer',
] as const;
/** Importes que se revisan siempre a mano. El impuesto lo propone el sistema (D-311). */
export const manualFields = ['extra', 'exempt', 'absence_cost', 'other'] as const;
export const rateKeys = [
  'day_overtime_rate',
  'night_overtime_rate',
  'social_rate',
  'fund_rate',
  'employer_rate',
] as const;
export type RateKey = (typeof rateKeys)[number];
export type Inputs = Record<(typeof fields)[number] | 'method', string> & {
  loan_ids?: number[];
  excluded_overtime?: number[];
  /** El impuesto se ha corregido a mano: no se usa el calculado con la tabla. */
  tax_manual?: boolean;
};
/** Tabla del impuesto guardada en el recibo: límites inferiores anuales y tipos en %. */
export type TaxScale = { law: string; brackets: { from: string; rate: string }[] };
export type OvertimeItem = {
  revision: number;
  kind: 'day_overtime' | 'night_overtime';
  date: string;
  hours: string;
  incident: number;
};
function parseOvertime(raw: unknown): OvertimeItem[] | null {
  if (raw === undefined) return null; // recibos anteriores a D-233
  if (!Array.isArray(raw)) throw new ContractError('Horas extra inválidas');
  return raw.map((item: unknown) => {
    if (!Array.isArray(item) || item.length !== 5) throw new ContractError('Hora extra inválida');
    const [revision, kind, date, hours, incident] = item as unknown[];
    const record = { revision, date, hours, incident };
    if (kind !== 'day_overtime' && kind !== 'night_overtime')
      throw new ContractError('Hora extra inválida');
    return {
      revision: Number(positiveId(record, 'revision')),
      kind,
      date: requireDate(record, 'date'),
      hours: requireDecimal(record, 'hours'),
      incident: Number(positiveId(record, 'incident')),
    };
  });
}
function parseRates(raw: unknown): Record<RateKey, string | null> | null {
  if (raw === undefined) return null;
  if (!isRecord(raw)) throw new ContractError('Ajustes inválidos');
  const rates = {} as Record<RateKey, string | null>;
  for (const key of rateKeys) rates[key] = raw[key] === null ? null : requireDecimal(raw, key);
  return rates;
}
/** Salario por tramos cuando cambia dentro del mes: [base, días sobre 30]. */
function parseSegments(raw: unknown): { base: string; days: number }[] | null {
  if (raw === undefined) return null;
  if (!Array.isArray(raw)) throw new ContractError('Tramos de salario inválidos');
  return raw.map((item: unknown) => {
    if (!Array.isArray(item) || item.length !== 2) throw new ContractError('Tramo inválido');
    const record = { base: item[0] as unknown, days: item[1] as unknown };
    return { base: requireDecimal(record, 'base'), days: requireInteger(record, 'days') };
  });
}
function parseTaxScale(raw: unknown): TaxScale | null {
  if (raw === undefined) return null; // anterior a D-311 o a la tabla de la ley
  if (!isRecord(raw) || !Array.isArray(raw['brackets']))
    throw new ContractError('Tabla del impuesto inválida');
  return {
    law: requireString(raw, 'law'),
    brackets: raw['brackets'].map((item: unknown) => {
      if (!Array.isArray(item) || item.length !== 2)
        throw new ContractError('Tramo del impuesto inválido');
      const record = { from: item[0] as unknown, rate: item[1] as unknown };
      return { from: requireDecimal(record, 'from'), rate: requireDecimal(record, 'rate') };
    }),
  };
}
function parsePeriod(raw: unknown): [string, string] | null {
  if (raw === undefined) return null;
  if (!Array.isArray(raw) || raw.length !== 2) throw new ContractError('Periodo inválido');
  const record = { since: raw[0] as unknown, until: raw[1] as unknown };
  return [requireDate(record, 'since'), requireDate(record, 'until')];
}
function parseMark(raw: Record<string, unknown>) {
  const at = requireString(raw, 'at');
  if (!isIsoInstant(at)) throw new ContractError('Fecha de aviso inválida');
  return { author: requireString(raw, 'author'), at };
}
/** Qué cambió desde la última nómina aprobada y quién lo hizo (D-252). */
function parseChanges(raw: unknown) {
  if (!Array.isArray(raw)) throw new ContractError('Avisos inválidos');
  return raw.map((item: unknown) => {
    if (!isRecord(item)) throw new ContractError('Aviso inválido');
    const field = (['salary', ...rateKeys] as const).find((k) => k === item['field']);
    // La cuenta bancaria (D-281) es un texto, no un importe.
    if (item['field'] === 'account')
      return {
        field: 'account' as const,
        before: requireString(item, 'before'),
        after: requireString(item, 'after'),
        ...parseMark(item),
      };
    if (!field) throw new ContractError('Aviso inválido');
    return {
      field,
      before: item['before'] === null ? null : requireDecimal(item, 'before'),
      after: item['after'] === null ? null : requireDecimal(item, 'after'),
      ...parseMark(item),
    };
  });
}
function parseManualBy(raw: unknown) {
  if (raw === null) return null;
  if (!isRecord(raw)) throw new ContractError('Aviso inválido');
  return parseMark(raw);
}
/** Quién dejó el recibo como está; `own` si es quien consulta (D-292). */
function parseReviewedBy(raw: unknown) {
  if (raw === null) return null;
  if (!isRecord(raw)) throw new ContractError('Revisión inválida');
  return {
    ...parseMark(raw),
    /** null: quien revisó ya no está en la empresa. */
    email: raw['email'] === null ? null : requireString(raw, 'email'),
    own: requireBoolean(raw, 'own'),
  };
}
function amounts(raw: unknown) {
  if (!isRecord(raw)) throw new ContractError('Totales inválidos');
  return {
    gross: requireDecimal(raw, 'gross'),
    deductions: requireDecimal(raw, 'deductions'),
    net: requireDecimal(raw, 'net'),
  };
}
function parse(raw: unknown) {
  if (!isRecord(raw) || !isRecord(raw['source']) || !isRecord(raw['inputs']))
    throw new ContractError('Nómina inválida');
  const source = raw['source'],
    data = raw['inputs'];
  const reviewed = requireBoolean(raw, 'reviewed');
  const inputs = {} as Inputs;
  const offered: unknown = source['loans'] ?? [];
  if (!Array.isArray(offered)) throw new ContractError('Préstamos inválidos');
  const loans = offered.map((item: unknown) => {
    if (!isRecord(item)) throw new ContractError('Préstamo inválido');
    return {
      id: Number(positiveId(item, 'id')),
      remaining: requireDecimal(item, 'remaining'),
      due: requireDecimal(item, 'due'),
    };
  });
  if (loans.length) {
    const ids = data['loan_ids'];
    if (!Array.isArray(ids) || !ids.every((id: unknown) => loans.some((l) => l.id === id)))
      throw new ContractError('Cuotas inválidas');
    inputs.loan_ids = loans.filter((l) => ids.includes(l.id)).map((l) => l.id);
  }
  const overtime = parseOvertime(source['overtime']);
  const excluded: unknown = data['excluded_overtime'] ?? [];
  if (
    !Array.isArray(excluded) ||
    !excluded.every((id: unknown) => overtime?.some((o) => o.revision === id))
  )
    throw new ContractError('Horas extra excluidas inválidas');
  if (overtime?.length)
    inputs.excluded_overtime = overtime
      .filter((o) => excluded.includes(o.revision))
      .map((o) => o.revision);
  for (const key of fields)
    inputs[key] = !reviewed && data[key] === undefined ? '0' : requireDecimal(data, key);
  inputs.method = requireMethod(data['method'], reviewed);
  if (data['tax_manual'] !== undefined) inputs.tax_manual = requireBoolean(data, 'tax_manual');
  return {
    id: positiveId(raw, 'id'),
    reviewed,
    loans,
    paid: requireDecimal(raw, 'paid'),
    paymentVersion: requireInteger(raw, 'payment_version'),
    ...amounts(raw),
    changes: parseChanges(raw['changes']),
    manualBy: parseManualBy(raw['manual_by']),
    reviewedBy: parseReviewedBy(raw['reviewed_by']),
    usualMethod: raw['usual_method'] ? requireMethod(raw['usual_method'], true) : '',
    inputs,
    name: requireString(source, 'name'),
    code: requireString(source, 'code'),
    start: requireString(source, 'start'),
    end: requireString(source, 'end'),
    registered: requireBoolean(source, 'registered'),
    base: requireDecimal(source, 'base'),
    days: source['days'] === undefined ? 30 : requireInteger(source, 'days'),
    segments: parseSegments(source['segments']),
    period: parsePeriod(source['period']),
    rates: parseRates(source['rates']),
    taxScale: parseTaxScale(source['tax_scale']),
    overtime,
    day: requireDecimal(source, 'day_overtime'),
    night: requireDecimal(source, 'night_overtime'),
    absence: requireDecimal(source, 'absence'),
    late: requireDecimal(source, 'late'),
    bonus: requireDecimal(source, 'bonus'),
    deduction: requireDecimal(source, 'deduction'),
  };
}
function requireMethod(value: unknown, reviewed: boolean) {
  if (value === 'cash' || value === 'transfer') return value;
  if (!reviewed && value === undefined) return '';
  throw new ContractError('Forma de pago inválida');
}
export type Slip = ReturnType<typeof parse>;
/** El impuesto se escribe: por corrección o porque el recibo no lleva tabla. */
export function taxIsTyped(row: Slip, values: Inputs) {
  return row.taxScale === null || values.tax_manual === true;
}
/** Lo que se envía al revisar: nunca los importes calculados, que el servidor rechaza. */
export function reviewBody(row: Slip, values: Inputs) {
  const body: Record<string, unknown> = { method: values.method };
  for (const key of manualFields) body[key] = values[key];
  // Sin `tax`, el servidor usa el calculado (D-311).
  if (taxIsTyped(row, values)) body['tax'] = values.tax;
  if (row.loans.length) body['loan_ids'] = values.loan_ids ?? [];
  if (row.overtime?.length) body['excluded_overtime'] = values.excluded_overtime ?? [];
  return body;
}
export async function monthly(
  client: ApiClient,
  month: string,
  page: number,
  signal: AbortSignal,
  search = '',
) {
  const params = new URLSearchParams({ month, page: String(page) });
  if (search) params.set('search', search);
  const raw = await client.request(base + '?' + params.toString(), { signal });
  if (!isRecord(raw)) throw new ContractError('Mes inválido');
  return {
    ...parseCountedPage(raw, parse),
    version: requireInteger(raw, 'version'),
    /** Recibos del mes; `count` son los que coinciden con la búsqueda. */
    employees: requireInteger(raw, 'employees'),
    reviewed: requireInteger(raw, 'reviewed'),
    /** Recibos revisados por quien consulta: con alguno, no puede aprobar el mes (D-252). */
    ownReviews: requireInteger(raw, 'own_reviews'),
    approved: requireBoolean(raw, 'approved'),
    paid: requireDecimal(raw, 'paid'),
    totals: amounts(raw['totals']),
  };
}
export async function members(client: ApiClient, page: number, signal: AbortSignal) {
  return parseCountedPage(
    await client.request(base + 'access/?page=' + String(page), { signal }),
    (raw) => {
      if (!isRecord(raw)) throw new ContractError('Usuario inválido');
      return {
        id: positiveId(raw, 'id'),
        name: requireString(raw, 'name'),
        email: requireString(raw, 'email'),
        enabled: requireBoolean(raw, 'enabled'),
      };
    },
  );
}
export function postPayroll(client: ApiClient, path: string, body: unknown) {
  return client.request(base + path + '/', { method: 'POST', body });
}
export async function download(
  client: ApiClient,
  id: string,
  lang: string,
  month: string,
  kind: 'receipt' | 'voucher' = 'receipt',
) {
  const file = await client.request(base + id + '/' + kind + '/?lang=' + lang, {
    responseType: 'blob',
  });
  if (!(file instanceof Blob) || file.type !== 'application/pdf')
    throw new ContractError('PDF inválido');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(file);
  a.download = kind + '-' + month + '-' + id + '.pdf';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

/** Quién queda por cobrar en un mes aprobado: todo el mes, sin páginas. */
export async function pendingPayments(client: ApiClient, month: string, signal: AbortSignal) {
  const raw = await client.request(base + 'pending/?month=' + month, { signal });
  if (!isRecord(raw) || !Array.isArray(raw['results']))
    throw new ContractError('Pendientes inválidos');
  const results = raw['results'].map((item: unknown) => {
    if (!isRecord(item)) throw new ContractError('Pendiente inválido');
    const method = requireMethod(item['method'], true);
    if (method === '') throw new ContractError('Forma de pago inválida');
    return {
      id: positiveId(item, 'id'),
      name: requireString(item, 'name'),
      code: requireString(item, 'code'),
      method,
      due: requireDecimal(item, 'due'),
      changes: parseChanges(item['changes']),
    };
  });
  return {
    count: requireInteger(raw, 'count'),
    total: requireDecimal(raw, 'total'),
    fingerprint: requireString(raw, 'fingerprint'),
    results,
  };
}

function parseReversal(raw: unknown) {
  if (raw === null) return null;
  if (!isRecord(raw)) throw new ContractError('Reversión inválida');
  const created = requireString(raw, 'created_at');
  if (!isIsoInstant(created)) throw new ContractError('Fecha de reversión inválida');
  return { created, author: requireString(raw, 'author'), reason: requireString(raw, 'reason') };
}

export type Payment = Awaited<ReturnType<typeof paymentHistory>>['results'][number];

export async function paymentHistory(
  client: ApiClient,
  id: string,
  page: number,
  signal: AbortSignal,
) {
  return parseCountedPage(
    await client.request(base + id + '/payments/?page=' + String(page), { signal }),
    (raw) => {
      if (!isRecord(raw) || (raw['method'] !== 'cash' && raw['method'] !== 'transfer'))
        throw new ContractError('Pago inválido');
      return {
        id: positiveId(raw, 'id'),
        reversal: parseReversal(raw['reversal']),
        date: requireDate(raw, 'date'),
        month: requireDate(raw, 'month'),
        method: requireMethod(raw['method'], true),
        author: requireString(raw, 'author'),
        reference: requireString(raw, 'reference'),
        amount: requireDecimal(raw, 'amount'),
      };
    },
  );
}
