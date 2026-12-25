import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isVersionConflict } from '../api/documentVersion';
import type { PurchaseInvoiceDetail } from '../api/purchaseInvoiceContract';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { useIsCurrentSession } from '../data/entryQueries';
import { useDeletePurchaseInvoice, useReloadPurchaseInvoice } from '../data/purchaseInvoiceQueries';
import { isApiError } from '../api/errors';
import { stripControlChars } from '../format/unicodeText';
import { VersionConflictNotice } from '../invoicing/VersionConflictNotice';
import styles from '../entries/Entries.module.css';

export interface DeletePurchaseDialogProps {
  companyId: string;
  invoice: PurchaseInvoiceDetail;
  onClose: () => void;
  onDeleted: () => void;
}

/** Confirmación antes de borrar un borrador (solo borradores; no deja número). */
export function DeletePurchaseDialog({
  companyId,
  invoice,
  onClose,
  onDeleted,
}: DeletePurchaseDialogProps) {
  const { t } = useTranslation();
  const mutation = useDeletePurchaseInvoice(companyId);
  const isCurrentSession = useIsCurrentSession(companyId);
  const guard = useSubmitGuard();
  const reloadInvoice = useReloadPurchaseInvoice(companyId);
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
        onError: (error) => {
          // Ya no existe (borrado desde otra pestaña): el resultado es el mismo.
          if (isApiError(error) && error.kind === 'notFound') onDeleted();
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
      title={t('purchases.delete.title')}
      onClose={onClose}
      busy={mutation.isPending}
    >
      <div className={styles.dialogForm}>
        <p>
          {t('purchases.delete.text', {
            supplier: stripControlChars(invoice.supplierName),
            number: stripControlChars(invoice.supplierInvoiceNumber),
          })}
        </p>
        {conflict && (
          <VersionConflictNotice action="delete" onReload={reload} reloading={reloading} />
        )}
        {mutation.isError && !conflict && (
          <ApiErrorNotice error={mutation.error} title={t('purchases.delete.error')} />
        )}
        <DialogActions>
          <Button onClick={onClose} disabled={mutation.isPending}>
            {t('purchases.delete.back')}
          </Button>
          <Button
            variant="primary"
            onClick={remove}
            disabled={mutation.isPending || conflict || reloading}
          >
            {mutation.isPending ? t('purchases.delete.submitting') : t('purchases.delete.submit')}
          </Button>
        </DialogActions>
      </div>
    </Dialog>
  );
}
