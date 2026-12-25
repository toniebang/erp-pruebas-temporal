/**
 * Errores de un 400 al crear o editar el borrador de una factura (compra o venta): por
 * campo de cabecera, por línea y generales. Común a los dos contratos: cada uno da sus
 * nombres de campo y los prefijos de los mensajes `detail` de sus servicios.
 */
import { isRecord, validationEntries } from './contract';

export interface DocumentErrors<H extends string, L extends string> {
  header: Partial<Record<H, string>>;
  /** Por índice de línea (0 = primera). */
  lines: Record<number, Partial<Record<L | 'line', string>>>;
  general: string[];
}

export interface DocumentErrorConfig<H extends string, L extends string> {
  /** Clave del servidor → campo de cabecera. */
  headerKeys: Readonly<Record<string, H>>;
  /** Clave del servidor dentro de una línea → campo de línea. */
  lineKeys: Readonly<Record<string, L>>;
  /** Principio de un `detail` sin línea → campo (el más largo primero). */
  headerPrefixes: readonly (readonly [string, H])[];
  /** Principio del resto de «Línea N: …» → campo de línea. */
  linePrefixes: readonly (readonly [string, L])[];
}

const LINE_MESSAGE = /^Línea (\d+): (.*)$/s;

function messagesOf(value: unknown): string[] {
  if (typeof value === 'string') return [value];
  if (Array.isArray(value)) return value.filter((item): item is string => typeof item === 'string');
  return [];
}

function append<K extends string>(target: Partial<Record<K, string>>, key: K, message: string) {
  const previous = target[key];
  target[key] = previous ? `${previous} ${message}` : message;
}

export function parseDocumentErrors<H extends string, L extends string>(
  body: unknown,
  config: DocumentErrorConfig<H, L>,
): DocumentErrors<H, L> {
  const errors: DocumentErrors<H, L> = { header: {}, lines: {}, general: [] };
  const lineErrors = (index: number) => {
    errors.lines[index] ??= {};
    return errors.lines[index];
  };
  const placeDetail = (message: string) => {
    const line = LINE_MESSAGE.exec(message);
    if (line) {
      const rest = line[2] ?? '';
      if (Number(line[1]) < 1) {
        errors.general.push(message);
        return;
      }
      const field = config.linePrefixes.find(([prefix]) => rest.startsWith(prefix))?.[1];
      append<L | 'line'>(lineErrors(Number(line[1]) - 1), field ?? 'line', rest);
      return;
    }
    const header = config.headerPrefixes.find(([prefix]) => message.startsWith(prefix));
    if (header) append(errors.header, header[1], message);
    else errors.general.push(message);
  };
  if (!isRecord(body)) return errors;
  for (const [key, value] of validationEntries(body, true)) {
    if (key === 'lines' && isRecord(value)) {
      for (const [indexText, lineValue] of Object.entries(value)) {
        const index = Number(indexText);
        if (!Number.isInteger(index) || index < 0 || !isRecord(lineValue)) continue;
        for (const [lineKey, messages] of Object.entries(lineValue)) {
          for (const message of messagesOf(messages)) {
            // Object.hasOwn: una clave del servidor como «constructor» no debe dar una
            // propiedad heredada del prototipo.
            const lineField = Object.hasOwn(config.lineKeys, lineKey)
              ? config.lineKeys[lineKey]
              : undefined;
            append<L | 'line'>(lineErrors(index), lineField ?? 'line', message);
          }
        }
      }
      continue;
    }
    const messages = messagesOf(value);
    if (key === 'detail' || key === 'non_field_errors') {
      for (const message of messages) placeDetail(message);
      continue;
    }
    const field = Object.hasOwn(config.headerKeys, key) ? config.headerKeys[key] : undefined;
    for (const message of messages) {
      if (field) append(errors.header, field, message);
      else errors.general.push(message);
    }
  }
  return errors;
}
