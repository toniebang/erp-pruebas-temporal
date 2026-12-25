import { useTranslation } from 'react-i18next';
import { Notice } from '../components/Notice';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import styles from './Entries.module.css';

export interface ConfirmPostDialogProps {
  journal: string;
  date: string;
  operationDate?: string | undefined;
  lines: number;
  /** Total ya formateado (el mismo en el Debe y en el Haber). */
  total: string;
  currency: string;
  busy: boolean;
  onConfirm: () => void;
  onClose: () => void;
}

/**
 * Confirmación antes de contabilizar (acción irreversible, docs/diseno.md «Teclado»):
 * el botón y `Ctrl S` abren este diálogo; nunca contabilizan directamente.
 */
export function ConfirmPostDialog({
  journal,
  date,
  operationDate,
  lines,
  total,
  currency,
  busy,
  onConfirm,
  onClose,
}: ConfirmPostDialogProps) {
  const { t } = useTranslation();
  return (
    <Dialog icon="entries" title={t('entries.form.confirm.title')} onClose={onClose} busy={busy}>
      <div className={styles.dialogForm}>
        {operationDate && (
          <Notice variant="warning">
            <strong>{t('lateEntry.closed')}</strong>
            <p>
              {t('lateEntry.operation')} · {operationDate}
            </p>
            <p>
              {t('lateEntry.posting')} · <strong>{date}</strong>
            </p>
          </Notice>
        )}
        <p>{t('entries.form.confirm.text', { journal, date, lines, total, currency })}</p>
        <p className={styles.strong}>{t('entries.form.confirm.final')}</p>
        <DialogActions>
          <Button onClick={onClose} disabled={busy}>
            {t('entries.form.confirm.back')}
          </Button>
          <Button variant="primary" onClick={onConfirm} disabled={busy}>
            {busy ? t('entries.form.submitting') : t('entries.form.confirm.submit')}
          </Button>
        </DialogActions>
      </div>
    </Dialog>
  );
}
