import type { ApiClient, DownloadedFile } from './client';
import { apiConfig } from './config';
import { ContractError, type ReportPeriod } from './contract';
import type { GeneralJournalOrder } from './entryContract';
import type { Language } from '../i18n/languages';

/** Informe que se exporta, con los filtros aplicados en pantalla. */
export type ReportExport =
  | {
      report: 'generalJournal';
      /** null: el periodo por defecto del servidor (1 de enero a hoy). */
      period: ReportPeriod | null;
      order: GeneralJournalOrder;
    }
  | { report: 'ledger'; period: ReportPeriod; accountCode: string }
  | {
      report: 'trialBalance';
      period: ReportPeriod;
      includeZero: boolean;
      maxLevel: number | null;
    }
  | {
      report: 'financialStatements';
      period: null;
      fiscalYearId: string;
      fileType: 'pdf' | 'xlsx';
      includeZero: boolean;
    };

const ENDPOINTS: Record<ReportExport['report'], string> = {
  generalJournal: `${apiConfig.endpoints.generalJournal}export/`,
  ledger: `${apiConfig.endpoints.ledger}export/`,
  trialBalance: `${apiConfig.endpoints.trialBalance}export/`,
  financialStatements: `${apiConfig.endpoints.financialStatements}export/`,
};

/** Parámetros de la exportación: los filtros del informe y el idioma de la interfaz. */
export function exportParams(spec: ReportExport, language: Language): URLSearchParams {
  const params = new URLSearchParams();
  if (spec.period) {
    params.set('date_from', spec.period.dateFrom);
    params.set('date_to', spec.period.dateTo);
  }
  if (spec.report === 'generalJournal') params.set('order', spec.order);
  if (spec.report === 'ledger') params.set('account_code', spec.accountCode);
  if (spec.report === 'trialBalance') {
    params.set('include_zero', String(spec.includeZero));
    if (spec.maxLevel !== null) params.set('max_level', String(spec.maxLevel));
  }
  if (spec.report === 'financialStatements') {
    params.set('fiscal_year', spec.fiscalYearId);
    params.set('file_type', spec.fileType);
    params.set('include_zero', String(spec.includeZero));
  }
  params.set('language', language);
  return params;
}

const FALLBACK_NAME = 'informe.csv';

/**
 * Nombre de archivo de `Content-Disposition` (`filename*=UTF-8''…` o `filename="…"`),
 * sin rutas ni caracteres de control. Sin nombre válido, `informe.csv`.
 */
export function filenameFromDisposition(header: string | null): string {
  if (!header) return FALLBACK_NAME;
  let name: string | null = null;
  const extended = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(header);
  if (extended?.[1]) {
    try {
      name = decodeURIComponent(extended[1].trim());
    } catch {
      name = null;
    }
  }
  if (name === null) {
    const plain = /filename\s*=\s*(?:"([^"]*)"|([^;]+))/i.exec(header);
    name = (plain?.[1] ?? plain?.[2] ?? '').trim();
  }
  // También los controles bidireccionales (U+202A–U+202E, U+2066–U+2069): «x\u202Eexe.pdf»
  // se vería como «xfdp.exe».
  const clean = name
    // eslint-disable-next-line no-control-regex
    .replace(/[\u0000-\u001f\u007f/\\\u202a-\u202e\u2066-\u2069]/g, '')
    .replace(/^\.+/, '');
  return clean === '' ? FALLBACK_NAME : clean.slice(0, 200);
}

/** Descarga el archivo con la sesión (cabecera Authorization), no con un enlace directo. */
export async function downloadReportExport(
  client: ApiClient,
  spec: ReportExport,
  language: Language,
  signal?: AbortSignal,
): Promise<{ blob: Blob; filename: string }> {
  const path = `${ENDPOINTS[spec.report]}?${exportParams(spec, language).toString()}`;
  const file = (await client.request(path, {
    responseType: 'file',
    ...(signal ? { signal } : {}),
  })) as DownloadedFile;
  // Se comprueba la forma y no `instanceof Blob`: el Blob de la respuesta puede venir de
  // otro entorno (pruebas) y seguir siendo válido.
  const blob: unknown = file.blob;
  if (
    typeof blob !== 'object' ||
    blob === null ||
    typeof (blob as Partial<Blob>).size !== 'number' ||
    typeof (blob as Partial<Blob>).arrayBuffer !== 'function'
  ) {
    throw new ContractError('Exportación sin archivo');
  }
  return { blob: file.blob, filename: filenameFromDisposition(file.contentDisposition) };
}

/** `code` del error de la API cuando la exportación supera el límite de líneas. */
export const EXPORT_TOO_LARGE = 'export_too_large';
