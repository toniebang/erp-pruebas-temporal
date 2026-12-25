import type { ApiClient } from './client';
import { ContractError, isRecord, requireString } from './contract';
import { isApiError } from './errors';
import { charCount, stripControlChars } from '../format/unicodeText';

const MAX_SIZE = 10 * 1024 * 1024;
const types = new Map([
  ['pdf', 'application/pdf'],
  ['jpg', 'image/jpeg'],
  ['jpeg', 'image/jpeg'],
  ['png', 'image/png'],
]);

export function fileProblem(file: Pick<File, 'name' | 'size'>) {
  if (file.size < 1 || file.size > MAX_SIZE) return 'size';
  if (
    !/^[^\\/:*?"<>|]+\.(pdf|jpe?g|png)$/i.test(file.name) ||
    charCount(file.name) > 180 ||
    stripControlChars(file.name) !== file.name
  )
    return 'name';
  return null;
}

export function attachmentProblem(error: unknown) {
  if (!isApiError(error)) return null;
  if (error.status === 413) return 'size';
  if (!isRecord(error.body)) return null;
  const code = error.body['attachment'];
  return code === 'size' || code === 'name' || code === 'limit' || code === 'invalid' ? code : null;
}

export function parseAttachment(raw: unknown) {
  if (!isRecord(raw)) throw new ContractError('Adjunto no válido');
  const id = requireString(raw, 'id');
  const name = requireString(raw, 'filename');
  const size = raw['size'];
  const type = requireString(raw, 'content_type');
  const createdAt = requireString(raw, 'created_at');
  if (
    !/^[1-9]\d{0,18}$/.test(id) ||
    typeof size !== 'number' ||
    !Number.isInteger(size) ||
    fileProblem({ name, size }) ||
    types.get(name.split('.').pop()?.toLowerCase() ?? '') !== type ||
    !Number.isFinite(Date.parse(createdAt))
  )
    throw new ContractError('Metadatos de adjunto no válidos');
  return { id, name, size, type, createdAt };
}

export type Attachment = ReturnType<typeof parseAttachment>;

/** Descarga un archivo y comprueba que es el anunciado. */
export async function downloadFile(client: ApiClient, url: string, file: Attachment) {
  const blob = await client.request(url, { responseType: 'blob' });
  if (!(blob instanceof Blob) || blob.size !== file.size || blob.type !== file.type)
    throw new ContractError('El contenido no coincide con el adjunto');
  return blob;
}
