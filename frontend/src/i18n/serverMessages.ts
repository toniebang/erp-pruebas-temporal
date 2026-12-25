import i18n from './index';
import { asLanguage } from './languages';
import english from './server.en.json';

// DRF aún devuelve texto libre. Traducir solo errores y avisos después de asignar
// cada mensaje a su campo por los prefijos originales. Nunca procesar datos de negocio.
const labels = new Map(
  Object.entries({
    'La razón social o nombre': 'Legal or personal name',
    'El nombre comercial': 'Trading name',
    'La forma jurídica': 'Legal form',
    'El número RCCM': 'RCCM number',
    'El código ANIF': 'ANIF code',
    'La dirección': 'Address',
    'La ciudad': 'City',
    'El teléfono': 'Phone',
    'Las notas': 'Notes',
    'El email': 'Email',
    'El plazo de pago': 'Payment term',
    'El plazo de pago como proveedor': 'Supplier payment term',
    'El número de la factura del proveedor': 'Supplier invoice number',
    'La base sin IVA de la factura del proveedor': 'Supplier amount excluding VAT',
    'Las observaciones': 'Remarks',
    'la descripción': 'Description',
    'la cantidad': 'Quantity',
    'el precio unitario': 'Unit price',
    'el descuento': 'Discount',
    'la cuenta de gasto': 'Expense account',
    'La cuenta de gasto por defecto': 'Default expense account',
    'la cuenta de ingresos': 'Revenue account',
    'El nombre de la cuenta': 'Account name',
    'El concepto del asiento': 'Entry description',
    'el concepto': 'Description',
    'La referencia del justificante': 'Document reference',
    Debe: 'Debit',
    Haber: 'Credit',
  }),
);

const messages = new Map(Object.entries(english));
const patterns = [...messages]
  .filter(([source]) => source.includes('{}'))
  .sort(([a], [b]) => b.length - a.length)
  .map(([source, target]) => ({ parts: source.split('{}'), target }));

// Comparar fragmentos literales, sin expresiones regulares construidas con datos externos.
function translate(message: string): string {
  const exact = messages.get(message);
  if (exact) return exact;
  for (const { parts, target } of patterns) {
    const prefix = parts[0] ?? '';
    const suffix = parts.at(-1) ?? '';
    if (!message.startsWith(prefix) || !message.endsWith(suffix)) continue;
    const values: string[] = [];
    let start = prefix.length;
    for (let i = 1; i < parts.length; i++) {
      const part = parts[i] ?? '';
      const end =
        i === parts.length - 1 ? message.length - part.length : message.indexOf(part, start);
      if (end < start) break;
      const value = message.slice(start, end);
      values.push(i === 1 && !prefix ? (labels.get(value) ?? value) : value);
      start = end + part.length;
    }
    if (values.length !== parts.length - 1) continue;
    return target.replaceAll('{}', () => values.shift() ?? '');
  }
  // Conservar motivos desconocidos en vez de ocultarlos o inventar una traducción.
  return message;
}

export function serverMessage(message: string): string {
  if (message === 'El saldo ha cambiado. Recarga el asiento antes de corregirlo.')
    return i18n.t('storno.stale');
  if (message === 'Selecciona líneas con importes positivos que no superen el saldo pendiente.')
    return i18n.t('storno.limit');
  if (asLanguage(i18n.language) !== 'en') return message;
  const line = /^Línea (\d+): (.*)$/s.exec(message);
  return line ? `Line ${line[1]}: ${translate(line[2] ?? '')}` : translate(message);
}

export function serverFields<K extends string>(fields: Partial<Record<K, string>>) {
  const result = { ...fields };
  for (const key in result) {
    const value = result[key];
    if (value) result[key] = serverMessage(value);
  }
  return result;
}

export function serverForm<H extends string, L extends string>(errors: {
  header: Partial<Record<H, string>>;
  lines: Record<number, Partial<Record<L, string>>>;
  general: string[];
}) {
  const lines = { ...errors.lines };
  for (const [key, fields] of Object.entries(errors.lines))
    lines[Number(key)] = serverFields(fields);
  return { header: serverFields(errors.header), lines, general: errors.general.map(serverMessage) };
}
