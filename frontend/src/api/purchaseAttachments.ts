import { type Attachment, downloadFile, parseAttachment } from './attachments';
import type { ApiClient } from './client';
import { ContractError } from './contract';
import { invoicePath } from './purchaseInvoices';

export const MAX_FILES = 5;
function path(invoiceId: string, file?: Attachment) {
  const base = invoicePath(invoiceId) + 'attachments/';
  return file ? base + encodeURIComponent(file.id) + '/' : base;
}

export async function listAttachments(client: ApiClient, invoiceId: string, signal: AbortSignal) {
  const data = await client.request(path(invoiceId), { signal });
  if (!Array.isArray(data) || data.length > MAX_FILES)
    throw new ContractError('Lista de adjuntos no válida');
  const files = data.map(parseAttachment);
  if (new Set(files.map((file) => file.id)).size !== files.length)
    throw new ContractError('Adjunto repetido');
  return files;
}

export async function uploadAttachment(client: ApiClient, invoiceId: string, file: File) {
  const body = new FormData();
  body.append('file', file);
  return parseAttachment(await client.request(path(invoiceId), { method: 'POST', body }));
}

export async function removeAttachment(client: ApiClient, invoiceId: string, file: Attachment) {
  await client.request(path(invoiceId, file), { method: 'DELETE' });
}

export function downloadAttachment(client: ApiClient, invoiceId: string, file: Attachment) {
  return downloadFile(client, path(invoiceId, file), file);
}
