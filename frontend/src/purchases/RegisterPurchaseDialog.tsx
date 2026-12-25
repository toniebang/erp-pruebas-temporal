import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isVersionConflict } from '../api/documentVersion';
import type { PurchaseInvoiceDetail } from '../api/purchaseInvoiceContract';
import { firstOpenDate } from '../entries/postingDate';
import { useFiscalYears } from '../data/accountingQueries';
import { useBusinessToday } from '../format/useBusinessToday';
import { purchaseRegisterBody } from '../api/purchaseInvoices';
import { isApiError } from '../api/errors';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { Notice } from '../components/Notice';
import { SafeText } from '../components/SafeText';
import { Table, type TableColumn } from '../components/Table';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { useIsCurrentSession } from '../data/entryQueries';
import {
  useFreshPurchaseInvoice,
  useRegisterPurchaseInvoice,
  useReloadPurchaseInvoice,
} from '../data/purchaseInvoiceQueries';
import { compareDecimals, sumDecimals } from '../format/decimalMath';
import { useFormat } from '../format/useFormat';
import { answeredWithoutWriting, useBodyBoundIdempotencyKey } from '../invoicing/draftConcurrency';
import { VersionConflictNotice } from '../invoicing/VersionConflictNotice';
import { stripControlChars } from '../format/unicodeText';
import styles from '../entries/Entries.module.css';

export interface RegisterPurchaseDialogProps {
  companyId: string;
  invoice: PurchaseInvoiceDetail;
  /** Cuenta de proveedores configurada (null si falta). */
  payableAccountCode: string | null;
  onClose: () => void;
  onRegistered: (warnings: string[]) => void;
}

interface PreviewRow {
  key: string;
  account: string;
  name: string;
  debit: string;
  credit: string;
}

/**
 * Confirmación antes de registrar (contabiliza un asiento, irreversible): muestra el
 * asiento que se generará con los importes de las líneas que dio el servidor (cargo a
 * cada cuenta de gasto por la suma de sus líneas y abono a la cuenta de proveedores).
 * Al abrirse vuelve a leer la factura: la vista previa nunca sale de la caché. Envía la
 * versión y el total que muestra el diálogo; si otra persona la cambió entretanto, el 409
 * `version_conflict` se avisa y se ofrece recargar, sin reintentar.
 */
export function RegisterPurchaseDialog({
  companyId,
  invoice: cached,
  payableAccountCode,
  onClose,
  onRegistered,
}: RegisterPurchaseDialogProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const mutation = useRegisterPurchaseInvoice(companyId);
  const isCurrentSession = useIsCurrentSession(companyId);
  const guard = useSubmitGuard();
  /**
   * La misma clave para el mismo cuerpo mientras no haya respuesta clara: un reintento no
   * registra dos veces. Otra versión (u otro total), otra clave.
   */
  const idempotency = useBodyBoundIdempotencyKey();
  const reloadInvoice = useReloadPurchaseInvoice(companyId);
  const [reloading, setReloading] = useState(false);
  const invoiceQuery = useFreshPurchaseInvoice(companyId, cached.id);
  const reload = invoiceQuery.isSuccess ? 'ok' : invoiceQuery.isError ? 'error' : 'loading';
  /** La factura recién leída del servidor (null mientras carga o si falla). */
  const fresh = reload === 'ok' ? (invoiceQuery.data ?? null) : null;
  const invoice = fresh ?? cached;
  const years = useFiscalYears(companyId);
  const today = useBusinessToday();
  const proposal = firstOpenDate(invoice.supplierInvoiceDate, years.data ?? [], today);
  const confirmedPostingDate = proposal ?? undefined;
  const amount = (value: string) => format.amount(value, { currency: invoice.currency });

  const byAccount = new Map<string, { code: string; name: string; amounts: string[] }>();
  for (const line of invoice.lines) {
    const group = byAccount.get(line.accountId) ?? {
      code: line.accountCode,
      name: line.accountName,
      amounts: [],
    };
    group.amounts.push(line.amount);
    byAccount.set(line.accountId, group);
  }
  const rows: PreviewRow[] = [...byAccount.entries()]
    .sort(([, a], [, b]) => a.code.localeCompare(b.code))
    .map(([id, group]) => ({
      key: id,
      account: group.code,
      name: group.name,
      debit: sumDecimals(group.amounts),
      credit: '',
    }));
  const debit = sumDecimals(rows.map((row) => row.debit));
  rows.push({
    key: 'payable',
    account: payableAccountCode ?? t('purchases.register.payableMissing'),
    name: invoice.supplierName,
    debit: '',
    credit: invoice.total,
  });
  const balanced = compareDecimals(debit, invoice.total) === 0;
  const alreadyRegistered = invoice.status === 'registered';
  const blocked =
    alreadyRegistered ||
    !balanced ||
    invoice.lines.length === 0 ||
    compareDecimals(invoice.total, invoice.supplierTotal) !== 0 ||
    compareDecimals(invoice.total, '0') <= 0;

  const columns: TableColumn<PreviewRow>[] = [
    {
      key: 'account',
      header: t('purchases.register.account'),
      render: (row) => <span className={`${styles.strong} num`}>{row.account}</span>,
    },
    {
      key: 'party',
      header: t('purchases.register.party'),
      render: (row) => (row.key === 'payable' ? <SafeText text={row.name} /> : ''),
    },
    {
      key: 'debit',
      header: t('purchases.register.debit'),
      numeric: true,
      render: (row) => (row.debit === '' ? '' : amount(row.debit)),
    },
    {
      key: 'credit',
      header: t('purchases.register.credit'),
      numeric: true,
      render: (row) => (row.credit === '' ? '' : amount(row.credit)),
    },
  ];

  const conflict = mutation.isError && isVersionConflict(mutation.error);

  const register = () => {
    if (proposal === null || years.isPending || mutation.isPending || conflict || !guard.acquire())
      return;
    const expectedVersion = invoice.version;
    const expectedTotal = invoice.total;
    const idempotencyKey = idempotency.keyFor(
      purchaseRegisterBody(expectedVersion, expectedTotal, confirmedPostingDate),
    );
    mutation.reset();
    mutation.mutate(
      {
        invoiceId: invoice.id,
        idempotencyKey,
        expectedVersion,
        expectedTotal,
        confirmedPostingDate,
      },
      {
        onSettled: guard.release,
        onSuccess: (result, _variables, context) => {
          if (isCurrentSession(context)) onRegistered(result.warnings);
        },
        onError: (error) => {
          // El servidor respondió sin registrar: la próxima vez, otra clave.
          if (isApiError(error) && answeredWithoutWriting(error)) {
            idempotency.forget();
            if (error.status === 400) void years.refetch();
          }
        },
      },
    );
  };

  /** Tras el 409 de versión: vuelve a leer la factura y deja revisar antes de registrar. */
  const reloadAfterConflict = () => {
    if (reloading) return;
    setReloading(true);
    void reloadInvoice(invoice.id).finally(() => {
      setReloading(false);
      mutation.reset();
    });
  };

  return (
    <Dialog
      icon="stamp"
      title={t('purchases.register.title')}
      onClose={onClose}
      busy={mutation.isPending}
      wide
    >
      <div className={styles.dialogForm}>
        <p>
          {t('purchases.register.text', {
            supplier: stripControlChars(invoice.supplierName),
            number: stripControlChars(invoice.supplierInvoiceNumber),
            total: amount(invoice.total),
            currency: invoice.currency,
          })}
        </p>
        <Notice variant="warning">{t('purchases.vatNotice')}</Notice>
        {fresh && alreadyRegistered && (
          <Notice variant="error">{t('purchases.register.alreadyRegistered')}</Notice>
        )}
        {fresh && blocked && !alreadyRegistered && (
          <Notice variant="error">{t('purchases.register.blocked')}</Notice>
        )}
        {fresh && !alreadyRegistered && proposal === null && (
          <Notice variant="error">{t('lateEntry.unavailable')}</Notice>
        )}
        {fresh && !alreadyRegistered && proposal && (
          <Notice variant="warning">
            <strong>{t('lateEntry.closed')}</strong>
            <p>
              {t('lateEntry.supplier')} · {format.date(invoice.supplierInvoiceDate)}
            </p>
            <p>
              {t('lateEntry.posting')} · <strong>{format.date(proposal)}</strong>
            </p>
          </Notice>
        )}
        <h3>{t('purchases.register.previewTitle')}</h3>
        {reload === 'loading' && <p role="status">{t('purchases.register.reloading')}</p>}
        {reload === 'error' && (
          <ApiErrorNotice
            error={invoiceQuery.error}
            title={t('purchases.register.reloadError')}
            onRetry={() => void invoiceQuery.refetch()}
          />
        )}
        {fresh && (
          <>
            <Table
              caption={t('purchases.register.previewTitle')}
              hideCaption
              columns={columns}
              rows={rows}
              rowKey={(row) => row.key}
              totals={{
                label: t('purchases.register.totals'),
                values: { debit: amount(debit), credit: amount(invoice.total) },
              }}
            />
            <p role="status" className={balanced ? styles.balanced : styles.unbalanced}>
              {balanced ? t('purchases.register.balanced') : t('purchases.register.unbalanced')}
            </p>
          </>
        )}
        <p className={styles.note}>{t('purchases.register.dateNote')}</p>
        <p className={styles.strong}>{t('purchases.register.final')}</p>
        {conflict && (
          <VersionConflictNotice
            action="register"
            onReload={reloadAfterConflict}
            reloading={reloading}
          />
        )}
        {mutation.isError && !conflict && (
          <ApiErrorNotice error={mutation.error} title={t('purchases.register.error')} />
        )}
        {mutation.isError &&
          isApiError(mutation.error) &&
          !answeredWithoutWriting(mutation.error) && (
            <Notice>{t('purchases.register.unanswered')}</Notice>
          )}
        <DialogActions>
          <Button onClick={onClose} disabled={mutation.isPending}>
            {t('purchases.register.back')}
          </Button>
          <Button
            variant="primary"
            onClick={register}
            disabled={
              proposal === null ||
              years.isPending ||
              mutation.isPending ||
              blocked ||
              fresh === null ||
              conflict ||
              reloading
            }
          >
            {mutation.isPending
              ? t('purchases.register.submitting')
              : t('purchases.register.submit')}
          </Button>
        </DialogActions>
      </div>
    </Dialog>
  );
}
