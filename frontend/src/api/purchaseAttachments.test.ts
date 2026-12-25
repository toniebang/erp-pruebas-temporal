import { describe, expect, it, vi } from 'vitest';
import { ApiClient } from './client';
import { ContractError } from './contract';
import { ApiError } from './errors';
import { attachmentProblem, fileProblem } from './attachments';
import { listAttachments, downloadAttachment } from './purchaseAttachments';

const file = {
  id: '7',
  filename: 'café.pdf',
  size: 5,
  content_type: 'application/pdf',
  created_at: '2026-12-15T10:00:00Z',
};
function setup(body: unknown) {
  const client = new ApiClient({ tenant: 'alfa', channel: null, locks: null });
  vi.spyOn(client, 'request').mockResolvedValue(body);
  return client;
}

describe('adjuntos de compras', () => {
  it('comprueba nombre y tamaño antes de enviar', () => {
    expect(fileProblem({ name: 'Bata.JPEG', size: 10485760 })).toBeNull();
    expect(fileProblem({ name: 'Bata.PNG', size: 10485761 })).toBe('size');
    expect(fileProblem({ name: 'foto.png', size: 0 })).toBe('size');
    for (const name of ['x.exe', 'a.pdf.exe', '../x.png', 'a\u202eb.jpg', 'x'.repeat(180) + '.pdf'])
      expect(fileProblem({ name, size: 3 })).toBe('name');
  });
  it('reconoce los motivos de rechazo del servidor', () => {
    expect(attachmentProblem(new ApiError('validation', { body: { attachment: 'limit' } }))).toBe(
      'limit',
    );
    expect(attachmentProblem(new ApiError('unexpected', { status: 413 }))).toBe('size');
  });
  it('rechaza rutas, duplicados y archivos con un tipo inesperado', async () => {
    for (const data of [
      [file, file],
      [{ ...file, id: '../' }],
      [{ ...file, content_type: 'text/html' }],
      [{ ...file, size: 0 }],
    ])
      await expect(
        listAttachments(setup(data), '41', new AbortController().signal),
      ).rejects.toThrow(ContractError);
  });
  it('comprueba el contenido descargado antes de guardarlo', async () => {
    const [item] = await listAttachments(setup([file]), '41', new AbortController().signal);
    if (!item) throw new Error('Falta el archivo');
    for (const blob of [
      new Blob(['12345'], { type: 'text/html' }),
      new Blob(['123'], { type: file.content_type }),
    ])
      await expect(downloadAttachment(setup(blob), '41', item)).rejects.toThrow(ContractError);
  });
});
