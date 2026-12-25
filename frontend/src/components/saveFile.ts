/** Tiempo antes de liberar el ObjectURL (el navegador ya ha empezado la descarga). */
const REVOKE_AFTER_MS = 1_000;

/** Guarda un archivo descargado con su nombre y libera el ObjectURL. */
export function saveFile(blob: Blob, filename: string) {
  const link = document.createElement('a');
  const url = URL.createObjectURL(blob);
  link.href = url;
  link.download = filename;
  link.rel = 'noopener';
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), REVOKE_AFTER_MS);
}
