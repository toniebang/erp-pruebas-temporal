import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { type Attachment, attachmentProblem, fileProblem } from '../api/attachments';
import { useServices } from '../app/servicesContext';
import { useIsCurrentSession } from '../data/entryQueries';
import { useFormat } from '../format/useFormat';
import { ApiErrorNotice } from './ApiErrorNotice';
import styles from './Attachments.module.css';
import { Button } from './Button';
import { Dialog, DialogActions } from './Dialog';
import { Icon } from './Icon';
import { IconButton } from './IconButton';
import { Notice } from './Notice';
import { SafeText } from './SafeText';
import { useSubmitGuard } from './useSubmitGuard';

type Operation<F> =
  | { kind: 'upload'; file: File; send: (file: File) => Promise<F> }
  | { kind: 'download' | 'remove'; file: F };

export interface AttachmentsProps<F extends Attachment> {
  companyId: string;
  files: readonly F[];
  max: number;
  /** Un botón por clase de archivo que se puede adjuntar; `text` acorta lo que se ve. */
  uploads: { label: string; text?: string; send: (file: File) => Promise<F> }[];
  download: (file: F) => Promise<Blob>;
  remove: (file: F) => Promise<void>;
  /** Actualiza la lista guardada: con el archivo nuevo o sin el retirado. */
  onChange: (update: (files: readonly F[]) => F[]) => void;
  /** Vuelve a pedir la lista, también tras un fallo que dejó la duda. */
  refresh: () => void;
  /** Clase del archivo, junto a su nombre. */
  describe?: (file: F) => string;
  texts: { hint: string; empty: string; limit: string; confirm: string; removed: string };
}

/** Lista de archivos privados con subida, descarga y retirada (D-150). */
export function Attachments<F extends Attachment>({
  companyId,
  files,
  max,
  uploads,
  download,
  remove,
  onChange,
  refresh,
  describe,
  texts,
}: AttachmentsProps<F>) {
  const { t } = useTranslation(undefined, { keyPrefix: 'purchases.attachments' });
  const { client } = useServices();
  const current = useIsCurrentSession(companyId);
  const format = useFormat();
  const pickers = useRef<(HTMLInputElement | null)[]>([]);
  const guard = useSubmitGuard();
  const [selected, setSelected] = useState<F | null>(null);
  const [busy, setBusy] = useState<Operation<F>['kind'] | null>(null);
  const [done, setDone] = useState<'added' | 'removed' | null>(null);
  const [failure, setFailure] = useState<{ kind: Operation<F>['kind']; error: unknown } | null>(
    null,
  );
  const [problem, setProblem] = useState<ReturnType<typeof attachmentProblem>>(null);

  async function run(operation: Operation<F>) {
    if (!guard.acquire()) return;
    const context = { session: client.sessionMarker() };
    setBusy(operation.kind);
    setDone(null);
    setFailure(null);
    setProblem(null);
    try {
      if (operation.kind === 'download') {
        const blob = await download(operation.file);
        if (!current(context)) return;
        const link = document.createElement('a');
        link.href = URL.createObjectURL(blob);
        link.download = operation.file.name;
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 30000);
        return;
      }
      if (operation.kind === 'upload') {
        const invalid = fileProblem(operation.file);
        if (invalid) {
          setProblem(invalid);
          return;
        }
        const saved = await operation.send(operation.file);
        if (!current(context)) return;
        onChange((list) => [...list.filter((f) => f.id !== saved.id), saved]);
        setDone('added');
      } else {
        await remove(operation.file);
        if (!current(context)) return;
        onChange((list) => list.filter((f) => f.id !== operation.file.id));
        setDone('removed');
        setSelected(null);
      }
    } catch (error) {
      if (!current(context)) return;
      const code = attachmentProblem(error);
      if (code) setProblem(code);
      else setFailure({ kind: operation.kind, error });
    } finally {
      guard.release();
      setBusy(null);
      if (current(context) && operation.kind !== 'download') refresh();
    }
  }

  const error = failure && (
    <ApiErrorNotice error={failure.error} title={t(`${failure.kind}Error`)} />
  );
  return (
    <div className={styles.body}>
      <div className={styles.row}>
        <p>{files.length >= max ? texts.limit : texts.hint}</p>
        <div className={styles.actions}>
          {uploads.map(({ label, text = label, send }, index) => (
            <div key={label}>
              <input
                hidden
                ref={(element) => {
                  pickers.current[index] = element;
                }}
                type="file"
                accept=".jpg,.jpeg,.png,.pdf"
                aria-label={label}
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  event.target.value = '';
                  if (file) void run({ kind: 'upload', file, send });
                }}
              />
              <Button
                aria-label={label}
                title={label}
                disabled={!!busy || files.length >= max}
                onClick={() => pickers.current[index]?.click()}
              >
                <Icon name="plus" size={16} /> {text}
              </Button>
            </div>
          ))}
        </div>
      </div>
      {files.length === 0 ? (
        <p>{texts.empty}</p>
      ) : (
        <ul>
          {files.map((file) => (
            <li key={file.id} className={`${styles.row} ${styles.file}`}>
              <div className={styles.info}>
                <strong>
                  <SafeText text={file.name} />
                </strong>
                <span>
                  {describe && describe(file) + ' · '}
                  {new Intl.NumberFormat(format.locale, {
                    style: 'unit',
                    unit: 'kilobyte',
                    maximumFractionDigits: 1,
                  }).format(file.size / 1000)}{' '}
                  · {format.dateTime(file.createdAt)}
                </span>
              </div>
              <div className={styles.actions}>
                <IconButton
                  icon="download"
                  disabled={!!busy}
                  label={t('downloadLabel', { name: file.name })}
                  onClick={() => void run({ kind: 'download', file })}
                />
                <IconButton
                  icon="delete"
                  danger
                  disabled={!!busy}
                  label={t('removeLabel', { name: file.name })}
                  onClick={() => {
                    setFailure(null);
                    setDone(null);
                    setProblem(null);
                    setSelected(file);
                  }}
                />
              </div>
            </li>
          ))}
        </ul>
      )}
      {problem && <Notice variant="error">{problem === 'limit' ? texts.limit : t(problem)}</Notice>}
      {!selected && error}
      {busy && !selected && (
        <Notice>{busy === 'upload' ? t('uploading') : t('downloading')}</Notice>
      )}
      {done && <Notice variant="success">{done === 'added' ? t('added') : texts.removed}</Notice>}
      {selected && (
        <Dialog
          icon="delete"
          tone="danger"
          title={t('removeLabel', { name: selected.name })}
          busy={!!busy}
          onClose={() => {
            setSelected(null);
            setFailure(null);
          }}
        >
          <div className={styles.confirm}>
            <p>{texts.confirm}</p>
            {error}
            <DialogActions>
              <Button
                disabled={!!busy}
                onClick={() => {
                  setSelected(null);
                  setFailure(null);
                }}
              >
                {t('cancel')}
              </Button>
              <Button
                disabled={!!busy}
                variant="primary"
                onClick={() => void run({ kind: 'remove', file: selected })}
              >
                {busy ? t('removing') : t('remove')}
              </Button>
            </DialogActions>
          </div>
        </Dialog>
      )}
    </div>
  );
}
