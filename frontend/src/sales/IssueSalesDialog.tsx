import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isVersionConflict } from '../api/documentVersion';
import { isApiError } from '../api/errors';
import type {
  InvoicingSettings,
  SalesInvoiceDetail,
  SalesInvoiceWriteResult,
} from '../api/salesInvoiceContract';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { Notice } from '../components/Notice';
import { SafeText } from '../components/SafeText';
import { Table, type TableColumn } from '../components/Table';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { salesIssueBody } from '../api/salesInvoices';
import { useFiscalYears } from '../data/accountingQueries';
import { useIsCurrentSession } from '../data/entryQueries';
import {
  useFreshSalesInvoice,
  useIssueSalesInvoice,
  useReloadSalesInvoice,
} from '../data/salesInvoiceQueries';
import { compareDecimals, sumDecimals } from '../format/decimalMath';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { answeredWithoutWriting, useBodyBoundIdempotencyKey } from '../invoicing/draftConcurrency';
import { VersionConflictNotice } from '../invoicing/VersionConflictNotice';
import entryStyles from '../entries/Entries.module.css';
import { closedIssueProposal } from './closedIssueDate';
import styles from './Sales.module.css';

export interface IssueSalesDialogProps {
  companyId: string;
  invoice: SalesInvoiceDetail;
  /** Configuración de facturación (null si no se ha podido leer). */
  settings: InvoicingSettings | null;
  onClose: () => void;
  onIssued: (result: SalesInvoiceWriteResult) => void;
}

interface PreviewRow {
  key: string;
  account: string;
  party: string;
  debit: string;
  credit: string;
}

/**
 * Confirmación antes de emitir, que es IRREVERSIBLE: la factura recibe el siguiente
 * número de la serie FV, se contabiliza y ya no se puede editar ni borrar. Al abrirse
 * vuelve a leer la factura (nada sale de la caché) y muestra el resumen y el asiento que
 * se contabilizará: el backend no ofrece vista previa, así que se arma con los importes
 * de las líneas que dio el servidor (cargo a la cuenta de clientes por el total y abono
 * a cada cuenta de ingresos por la suma de sus líneas, como `services.issue_invoice`).
 * El servidor genera el asiento definitivo.
 *
 * Envía la versión de la factura que muestra el diálogo (`expected_version`); si otra
 * persona la cambió entretanto, el 409 `version_conflict` se avisa y se ofrece recargar,
 * sin reintentar.
 *
 * Si la fecha del borrador cae en un periodo cerrado, el diálogo muestra las dos fechas y
 * la emisión confirma la de hoy (`confirmed_issue_date`); el servidor lo vuelve a comprobar.
 */
export function IssueSalesDialog({
  companyId,
  invoice: cached,
  settings,
  onClose,
  onIssued,
}: IssueSalesDialogProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const today = useBusinessToday();
  const mutation = useIssueSalesInvoice(companyId);
  const isCurrentSession = useIsCurrentSession(companyId);
  const guard = useSubmitGuard();
  /**
   * La misma clave para el mismo cuerpo mientras no haya respuesta clara: un reintento no
   * emite dos veces. Otra versión, otra clave.
   */
  const idempotency = useBodyBoundIdempotencyKey();
  const reloadInvoice = useReloadSalesInvoice(companyId);
  const [reloading, setReloading] = useState(false);
  const invoiceQuery = useFreshSalesInvoice(companyId, cached.id);
  const reload = invoiceQuery.isSuccess ? 'ok' : invoiceQuery.isError ? 'error' : 'loading';
  /** La factura recién leída del servidor (null mientras carga o si falla). */
  const fresh = reload === 'ok' ? (invoiceQuery.data ?? null) : null;
  const invoice = fresh ?? cached;
  const years = useFiscalYears(companyId);
  const proposal = closedIssueProposal(invoice.issueDate, years.data ?? [], today);
  const confirmedIssueDate = proposal ?? undefined;
  const amount = (value: string) => format.amount(value, { currency: invoice.currency });

  const byAccount = new Map<string, { code: string; amounts: string[] }>();
  for (const line of invoice.lines) {
    const group = byAccount.get(line.accountId) ?? { code: line.accountCode, amounts: [] };
    group.amounts.push(line.amount);
    byAccount.set(line.accountId, group);
  }
  const credits: PreviewRow[] = [...byAccount.entries()]
    .sort(([, a], [, b]) => a.code.localeCompare(b.code))
    .map(([id, group]) => ({
      key: id,
      account: group.code,
      party: '',
      debit: '',
      credit: sumDecimals(group.amounts),
    }))
    .filter((row) => compareDecimals(row.credit, '0') > 0);
  const credit = sumDecimals(credits.map((row) => row.credit));
  const receivable = settings?.receivableAccountCode ?? null;
  const rows: PreviewRow[] = [
    {
      key: 'receivable',
      account: receivable ?? t('sales.issue.receivableMissing'),
      party: invoice.customerName,
      debit: invoice.total,
      credit: '',
    },
    ...credits,
  ];
  const balanced = compareDecimals(credit, invoice.total) === 0;
  const alreadyIssued = invoice.status === 'issued';
  const missingSettings =
    settings === null || settings.salesJournalId === null || receivable === null;
  const blocked =
    alreadyIssued ||
    missingSettings ||
    !balanced ||
    invoice.lines.length === 0 ||
    compareDecimals(invoice.total, '0') <= 0;

  const columns: TableColumn<PreviewRow>[] = [
    {
      key: 'account',
      header: t('sales.issue.account'),
      render: (row) => <span className={`${entryStyles.strong} num`}>{row.account}</span>,
    },
    {
      key: 'party',
      header: t('sales.issue.party'),
      render: (row) => (row.party === '' ? '' : <SafeText text={row.party} />),
    },
    {
      key: 'debit',
      header: t('sales.issue.debit'),
      numeric: true,
      render: (row) => (row.debit === '' ? '' : amount(row.debit)),
    },
    {
      key: 'credit',
      header: t('sales.issue.credit'),
      numeric: true,
      render: (row) => (row.credit === '' ? '' : amount(row.credit)),
    },
  ];

  const conflict = mutation.isError && isVersionConflict(mutation.error);

  const issue = () => {
    if (proposal === null || years.isPending || mutation.isPending || conflict || !guard.acquire())
      return;
    const expectedVersion = invoice.version;
    const idempotencyKey = idempotency.keyFor(salesIssueBody(expectedVersion, confirmedIssueDate));
    mutation.reset();
    mutation.mutate(
      { invoiceId: invoice.id, idempotencyKey, expectedVersion, confirmedIssueDate },
      {
        onSettled: guard.release,
        onSuccess: (result, _variables, context) => {
          if (isCurrentSession(context)) onIssued(result);
        },
        onError: (error) => {
          // El servidor respondió sin emitir: la próxima vez, otra clave.
          if (isApiError(error) && answeredWithoutWriting(error)) {
            idempotency.forget();
            // Quizá se cerró un periodo entretanto: recalcular la propuesta.
            if (error.status === 400) void years.refetch();
          }
        },
      },
    );
  };

  /** Tras el 409 de versión: vuelve a leer la factura y deja revisar antes de emitir. */
  const reloadAfterConflict = () => {
    if (reloading) return;
    setReloading(true);
    void reloadInvoice(invoice.id).finally(() => {
      setReloading(false);
      mutation.reset();
    });
  };

  const issueDate = confirmedIssueDate ?? invoice.issueDate ?? today;
  return (
    <Dialog
      icon="issue"
      title={t('sales.issue.title')}
      onClose={onClose}
      busy={mutation.isPending}
      wide
    >
      <div className={entryStyles.dialogForm}>
        <p className={styles.irreversible}>{t('sales.issue.irreversible')}</p>
        <dl className={entryStyles.dataList}>
          <div className={entryStyles.dataItem}>
            <dt>{t('sales.fields.customer')}</dt>
            <dd>
              <SafeText text={invoice.customerName} />
            </dd>
          </div>
          <div className={entryStyles.dataItem}>
            <dt>{t('sales.issue.total', { currency: invoice.currency })}</dt>
            <dd className="num">{amount(invoice.total)}</dd>
          </div>
          <div className={entryStyles.dataItem}>
            <dt>{t('sales.issue.issueDate')}</dt>
            <dd>
              <span className="num">{format.date(issueDate)}</span>
              {invoice.issueDate === null && (
                <span className={entryStyles.secondary}>{t('sales.issue.issueDateToday')}</span>
              )}
            </dd>
          </div>
          <div className={entryStyles.dataItem}>
            <dt>{t('sales.fields.dueDate')}</dt>
            <dd>
              {invoice.dueDate === null ? (
                t('sales.detail.dueDatePending')
              ) : (
                <span className="num">{format.date(invoice.dueDate)}</span>
              )}
            </dd>
          </div>
          <div className={`${entryStyles.dataItem} ${entryStyles.wideItem}`}>
            <dt>{t('sales.fields.number')}</dt>
            <dd>{t('sales.issue.numbering')}</dd>
          </div>
        </dl>
        <Notice variant="warning">{t('sales.vatNotice')}</Notice>
        {fresh && alreadyIssued && (
          <Notice variant="error">
            {t('sales.issue.alreadyIssued', { number: invoice.number ?? '' })}
          </Notice>
        )}
        {fresh && !alreadyIssued && missingSettings && (
          <Notice variant="error">{t('sales.issue.missingSettings')}</Notice>
        )}
        {fresh && !alreadyIssued && !missingSettings && blocked && (
          <Notice variant="error">{t('sales.issue.blocked')}</Notice>
        )}
        {fresh && !alreadyIssued && proposal === null && (
          <Notice variant="error">{t('sales.issue.closedUnavailable')}</Notice>
        )}
        {fresh && !alreadyIssued && proposal && invoice.issueDate !== null && (
          <Notice variant="warning">
            <strong>{t('sales.issue.closedPeriod')}</strong>
            <p>
              {t('sales.issue.draftDate')} · {format.date(invoice.issueDate)}
            </p>
            <p>
              {t('sales.issue.issueDate')} · <strong>{format.date(proposal)}</strong>
            </p>
          </Notice>
        )}
        <h3>{t('sales.issue.previewTitle')}</h3>
        {reload === 'loading' && <p role="status">{t('sales.issue.reloading')}</p>}
        {reload === 'error' && (
          <ApiErrorNotice
            error={invoiceQuery.error}
            title={t('sales.issue.reloadError')}
            onRetry={() => void invoiceQuery.refetch()}
          />
        )}
        {fresh && (
          <>
            <Table
              caption={t('sales.issue.previewTitle')}
              hideCaption
              columns={columns}
              rows={rows}
              rowKey={(row) => row.key}
              totals={{
                label: t('sales.issue.totals'),
                values: { debit: amount(invoice.total), credit: amount(credit) },
              }}
            />
            <p role="status" className={balanced ? entryStyles.balanced : entryStyles.unbalanced}>
              {balanced ? t('sales.issue.balanced') : t('sales.issue.unbalanced')}
            </p>
            <p className={entryStyles.note}>
              {t('sales.issue.previewNote', {
                journal: settings?.salesJournalCode ?? t('sales.issue.receivableMissing'),
              })}
            </p>
          </>
        )}
        {conflict && (
          <VersionConflictNotice
            action="issue"
            onReload={reloadAfterConflict}
            reloading={reloading}
          />
        )}
        {mutation.isError && !conflict && (
          <ApiErrorNotice error={mutation.error} title={t('sales.issue.error')} />
        )}
        {mutation.isError &&
          isApiError(mutation.error) &&
          !answeredWithoutWriting(mutation.error) && <Notice>{t('sales.issue.unanswered')}</Notice>}
        <DialogActions>
          <Button onClick={onClose} disabled={mutation.isPending}>
            {t('sales.issue.back')}
          </Button>
          <Button
            variant="primary"
            onClick={issue}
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
            {mutation.isPending ? t('sales.issue.submitting') : t('sales.issue.submit')}
          </Button>
        </DialogActions>
      </div>
    </Dialog>
  );
}
