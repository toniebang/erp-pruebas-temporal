import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isVersionConflict } from '../api/documentVersion';
import { isApiError } from '../api/errors';
import type { SalesInvoiceDetail } from '../api/salesInvoiceContract';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { useIsCurrentSession } from '../data/entryQueries';
import { useDeleteSalesInvoice, useReloadSalesInvoice } from '../data/salesInvoiceQueries';
import { stripControlChars } from '../format/unicodeText';
import { VersionConflictNotice } from '../invoicing/VersionConflictNotice';
import styles from '../entries/Entries.module.css';

export interface DeleteSalesDialogProps {
  companyId: string;
  invoice: SalesInvoiceDetail;
  onClose: () => void;
  onDeleted: () => void;
}

/** Confirmación antes de borrar un borrador (solo borradores; no tiene número). */
export function DeleteSalesDialog({
  companyId,
  invoice,
  onClose,
  onDeleted,
}: DeleteSalesDialogProps) {
  const { t } = useTranslation();
  const mutation = useDeleteSalesInvoice(companyId);
  const isCurrentSession = useIsCurrentSession(companyId);
  const guard = useSubmitGuard();
  const reloadInvoice = useReloadSalesInvoice(companyId);
  const [reloading, setReloading] = useState(false);
  const conflict = mutation.isError && isVersionConflict(mutation.error);
  const remove = () => {
    if (mutation.isPending || conflict || !guard.acquire()) return;
    mutation.reset();
    // La versión que el usuario ve: si otra persona cambió el borrador, 409 y no se borra.
    mutation.mutate(
      { invoiceId: invoice.id, expectedVersion: invoice.version },
      {
        onSettled: guard.release,
        onSuccess: (_data, _variables, context) => {
          if (isCurrentSession(context)) onDeleted();
        },
        onError: (error, _variables, context) => {
          // Ya no existe (borrado desde otra pestaña): el resultado es el mismo.
          if (isApiError(error) && error.kind === 'notFound' && isCurrentSession(context)) {
            onDeleted();
          }
        },
      },
    );
  };
  /** Tras el 409 de versión: vuelve a leer el borrador (el panel muestra los cambios). */
  const reload = () => {
    if (reloading) return;
    setReloading(true);
    void reloadInvoice(invoice.id).finally(() => {
      setReloading(false);
      mutation.reset();
    });
  };
  return (
    <Dialog
      icon="delete"
      tone="danger"
      title={t('sales.delete.title')}
      onClose={onClose}
      busy={mutation.isPending}
    >
      <div className={styles.dialogForm}>
        <p>
          {t('sales.delete.text', {
            id: invoice.id,
            customer: stripControlChars(invoice.customerName),
          })}
        </p>
        {conflict && (
          <VersionConflictNotice action="delete" onReload={reload} reloading={reloading} />
        )}
        {mutation.isError && !conflict && (
          <ApiErrorNotice error={mutation.error} title={t('sales.delete.error')} />
        )}
        <DialogActions>
          <Button onClick={onClose} disabled={mutation.isPending}>
            {t('sales.delete.back')}
          </Button>
          <Button
            variant="primary"
            onClick={remove}
            disabled={mutation.isPending || conflict || reloading}
          >
            {mutation.isPending ? t('sales.delete.submitting') : t('sales.delete.submit')}
          </Button>
        </DialogActions>
      </div>
    </Dialog>
  );
}
