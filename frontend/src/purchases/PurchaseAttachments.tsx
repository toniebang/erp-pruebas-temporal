import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  type Attachment,
  attachmentProblem,
  downloadAttachment,
  fileProblem,
  listAttachments,
  MAX_FILES,
  removeAttachment,
  uploadAttachment,
} from '../api/purchaseAttachments';
import { useServices } from '../app/servicesContext';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { Notice } from '../components/Notice';
import { QueryBoundary } from '../components/QueryBoundary';
import { SafeText } from '../components/SafeText';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { useIsCurrentSession } from '../data/entryQueries';
import { queryKeys } from '../data/queryKeys';
import { useFormat } from '../format/useFormat';
import styles from './PurchaseAttachments.module.css';

type Operation = { kind: 'upload'; file: File } | { kind: 'download' | 'remove'; file: Attachment };
type Props = { companyId: string; invoiceId: string };

export function PurchaseAttachments({ companyId, invoiceId }: Props) {
  const { t } = useTranslation(undefined, { keyPrefix: 'purchases.attachments' });
  const [open, setOpen] = useState(false);
  const { client } = useServices();
  const queryClient = useQueryClient();
  const current = useIsCurrentSession(companyId);
  const format = useFormat();
  const picker = useRef<HTMLInputElement>(null);
  const guard = useSubmitGuard();
  const [selected, setSelected] = useState<Attachment | null>(null);
  const [busy, setBusy] = useState<Operation['kind'] | null>(null);
  const [done, setDone] = useState<'added' | 'removed' | null>(null);
  const [failure, setFailure] = useState<{ kind: Operation['kind']; error: unknown } | null>(null);
  const [problem, setProblem] = useState<ReturnType<typeof attachmentProblem>>(null);
  const queryKey = [...queryKeys.purchaseInvoice(companyId, invoiceId), 'attachments'];
  const query = useQuery({
    queryKey,
    enabled: open,
    gcTime: 0,
    staleTime: 0,
    queryFn: ({ signal }) => listAttachments(client, invoiceId, signal),
  });

  async function run(operation: Operation) {
    if (!guard.acquire()) return;
    const context = { session: client.sessionMarker() };
    setBusy(operation.kind);
    setDone(null);
    setFailure(null);
    setProblem(null);
    try {
      if (operation.kind === 'download') {
        const blob = await downloadAttachment(client, invoiceId, operation.file);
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
        const saved = await uploadAttachment(client, invoiceId, operation.file);
        if (!current(context)) return;
        queryClient.setQueryData<Attachment[]>(
          queryKey,
          (files) => files && [...files.filter((f) => f.id !== saved.id), saved],
        );
        setDone('added');
      } else {
        await removeAttachment(client, invoiceId, operation.file);
        if (!current(context)) return;
        queryClient.setQueryData<Attachment[]>(queryKey, (files) =>
          files?.filter((f) => f.id !== operation.file.id),
        );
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
      if (current(context) && operation.kind !== 'download')
        void queryClient.invalidateQueries({ queryKey });
    }
  }

  const error = failure && (
    <ApiErrorNotice error={failure.error} title={t(`${failure.kind}Error`)} />
  );
  return (
    <details className={styles.panel} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        {t('title')} {query.data && <span>{t('count', { count: query.data.length })}</span>}
      </summary>
      {open && (
        <QueryBoundary query={query} loadingText={t('loading')} errorTitle={t('loadError')}>
          {(files) => (
            <div className={styles.body}>
              <div className={styles.row}>
                <p>{files.length === MAX_FILES ? t('limit') : t('hint')}</p>
                <input
                  hidden
                  ref={picker}
                  type="file"
                  accept=".jpg,.jpeg,.png,.pdf"
                  aria-label={t('add')}
                  onChange={(event) => {
                    const file = event.target.files?.[0];
                    event.target.value = '';
                    if (file) void run({ kind: 'upload', file });
                  }}
                />
                <Button
                  disabled={!!busy || files.length >= MAX_FILES}
                  onClick={() => picker.current?.click()}
                >
                  {t('add')}
                </Button>
              </div>
              {files.length === 0 ? (
                <p>{t('empty')}</p>
              ) : (
                <ul>
                  {files.map((file) => (
                    <li key={file.id} className={styles.row}>
                      <div className={styles.info}>
                        <strong>
                          <SafeText text={file.name} />
                        </strong>
                        <span>
                          {new Intl.NumberFormat(format.locale, {
                            style: 'unit',
                            unit: 'kilobyte',
                            maximumFractionDigits: 1,
                          }).format(file.size / 1000)}{' '}
                          · {format.dateTime(file.createdAt)}
                        </span>
                      </div>
                      <div className={styles.actions}>
                        <Button
                          disabled={!!busy}
                          aria-label={t('downloadLabel', { name: file.name })}
                          onClick={() => void run({ kind: 'download', file })}
                        >
                          {t('download')}
                        </Button>
                        <Button
                          disabled={!!busy}
                          aria-label={t('removeLabel', { name: file.name })}
                          onClick={() => {
                            setFailure(null);
                            setDone(null);
                            setProblem(null);
                            setSelected(file);
                          }}
                        >
                          {t('remove')}
                        </Button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
              {problem && <Notice variant="error">{t(problem)}</Notice>}
              {!selected && error}
              {busy && !selected && (
                <Notice>{busy === 'upload' ? t('uploading') : t('downloading')}</Notice>
              )}
              {done && <Notice variant="success">{t(done)}</Notice>}
            </div>
          )}
        </QueryBoundary>
      )}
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
          <div className={styles.body}>
            <p>{t('confirm')}</p>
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
    </details>
  );
}
