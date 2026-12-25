import { type ReactNode, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation, useNavigate } from 'react-router';
import type { CompanyMembership } from '../api/contract';
import {
  missingIssueSettings,
  type SalesInvoiceDetail,
  type SalesInvoiceLine,
  type SalesInvoiceWriteResult,
} from '../api/salesInvoiceContract';
import { isSalesInvoiceId } from '../api/salesInvoices';
import { useServices } from '../app/servicesContext';
import { Button } from '../components/Button';
import { Icon } from '../components/Icon';
import actionsStyles from '../components/InvoiceActions.module.css';
import { Notice } from '../components/Notice';
import { QueryBoundary } from '../components/QueryBoundary';
import { SafeText } from '../components/SafeText';
import { SidePanel } from '../components/SidePanel';
import { Table, type TableColumn } from '../components/Table';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { useRememberDocument } from '../data/recentDocuments';
import { useInvoicingSettings, useSalesInvoice } from '../data/salesInvoiceQueries';
import { entryPath } from '../entries/links';
import { useFormat } from '../format/useFormat';
import { partyPath } from '../parties/links';
import { DeleteSalesDialog } from './DeleteSalesDialog';
import { DeliveryNoticeBlock } from './DeliveryNoticeBlock';
import { IssueSalesDialog } from './IssueSalesDialog';
import { editSalesInvoicePath, salesNavigationStateOf } from './links';
import { SalesPdfActions, SalesPdfNotices } from './SalesPdf';
import { useSalesPdf } from './useSalesPdf';
import { SalesStatusTag } from './SalesStatusTag';
import { SalesWarnings } from './SalesWarnings';
import styles from '../entries/Entries.module.css';

export interface SalesInvoicePanelProps {
  invoiceId: string;
  /** Cierra el panel (Esc, botón o fondo). */
  onClose: () => void;
  /** La fila de la lista que lo abrió, para devolverle el foco al cerrar. */
  returnFocus?: (() => HTMLElement | null | undefined) | undefined;
}

/**
 * Una factura de venta en el panel lateral sobre la lista: datos, fecha de entrega con su
 * aviso, líneas, total, idioma del documento y el PDF; en un borrador, según el rol,
 * editar, borrar y emitir (con confirmación, porque emitir es irreversible).
 */
export function SalesInvoicePanel(props: SalesInvoicePanelProps) {
  const company = useCompany();
  const { t } = useTranslation();
  if (!isSalesInvoiceId(props.invoiceId)) {
    return (
      <SidePanel
        title={t('sales.detail.title')}
        closeLabel={t('sales.panel.close')}
        onClose={props.onClose}
        returnFocus={props.returnFocus}
      >
        <Notice variant="error">{t('sales.detail.notFound')}</Notice>
      </SidePanel>
    );
  }
  return <Detail key={`${company.id}-${props.invoiceId}`} company={company} {...props} />;
}

function Detail({
  company,
  invoiceId,
  onClose,
  returnFocus,
}: SalesInvoicePanelProps & { company: CompanyMembership }) {
  const { t } = useTranslation();
  const location = useLocation();
  const navigate = useNavigate();
  const { client } = useServices();
  const query = useSalesInvoice(company.id, invoiceId);
  useRememberDocument('sales', query.isSuccess ? query.data : undefined);
  const pdf = useSalesPdf(invoiceId);
  const internal = can(company.role, 'viewSalesInternalData');
  const canManage = can(company.role, 'manageSalesInvoice');
  const canIssue = can(company.role, 'issueSalesInvoice');
  const settingsQuery = useInvoicingSettings(company.id, canIssue);
  const [dialog, setDialog] = useState<'issue' | 'delete' | null>(null);
  const [issued, setIssued] = useState<SalesInvoiceWriteResult | null>(null);
  // Los avisos de «guardado» se leen una vez (solo si son de esta sesión y empresa) y se
  // quitan del historial: «Atrás» o recargar no los vuelve a mostrar.
  const [saved] = useState(() =>
    salesNavigationStateOf(location.state, {
      session: client.sessionMarker(),
      companyId: company.id,
    }),
  );
  const hasSavedState =
    typeof location.state === 'object' && location.state !== null && 'done' in location.state;
  useEffect(() => {
    if (!hasSavedState) return;
    void navigate(location.pathname + location.search, { replace: true, state: null });
  }, [hasSavedState, navigate, location.pathname, location.search]);

  const invoice = query.data;
  const draft = invoice?.status === 'draft';
  const actions = invoice !== undefined && draft && (canManage || canIssue);
  const title = !invoice
    ? t('sales.detail.title')
    : invoice.number
      ? t('sales.detail.titleNumber', { number: invoice.number })
      : t('sales.detail.titleDraft');

  return (
    <SidePanel
      title={title}
      meta={invoice && <PanelMeta invoice={invoice} />}
      closeLabel={t('sales.panel.close')}
      onClose={onClose}
      returnFocus={returnFocus}
      footer={
        invoice ? (
          <div className={actionsStyles.actions}>
            {actions && canManage && (
              <Button className={actionsStyles.remove} onClick={() => setDialog('delete')}>
                <Icon name="delete" size={17} />
                {t('sales.detail.delete')}
              </Button>
            )}
            {actions && canManage && (
              <Button
                className={actionsStyles.edit}
                onClick={() => void navigate(editSalesInvoicePath(invoice.id))}
              >
                <Icon name="edit" size={17} />
                {t('sales.detail.edit')}
              </Button>
            )}
            <SalesPdfActions invoice={invoice} pdf={pdf} primary={!(actions && canIssue)} />
            {actions && canIssue && (
              <Button variant="primary" onClick={() => setDialog('issue')}>
                <Icon name="issue" size={18} />
                {t('sales.detail.issue')}
              </Button>
            )}
          </div>
        ) : undefined
      }
    >
      <QueryBoundary
        query={query}
        loadingText={t('sales.detail.loading')}
        errorTitle={t('sales.detail.loadError')}
      >
        {(invoice) => {
          const settings = settingsQuery.data ?? null;
          const isDraft = invoice.status === 'draft';
          return (
            <>
              {issued !== null && invoice.status === 'issued' && (
                <Notice variant="success">
                  <strong>{t('sales.detail.issued', { number: invoice.number ?? '' })}</strong>
                </Notice>
              )}
              {issued !== null && (
                <SalesWarnings
                  title={t('sales.warningsTitle')}
                  warnings={issued.warnings}
                  invoice={invoice}
                />
              )}
              {issued === null && saved && (
                <Notice variant="success">{t('sales.detail.saved')}</Notice>
              )}
              {issued === null && saved && (
                <SalesWarnings
                  title={t('sales.warningsTitle')}
                  warnings={saved.warnings}
                  invoice={invoice}
                />
              )}
              <SalesPdfNotices invoice={invoice} pdf={pdf} />
              {isDraft && canIssue && settings && missingIssueSettings(settings) && (
                <Notice variant="warning">{t('sales.missingSettings')}</Notice>
              )}
              {isDraft && <Notice>{t('sales.detail.draftNote')}</Notice>}
              <DeliveryNoticeBlock invoice={invoice} />
              <InvoiceHeader invoice={invoice} internal={internal} />
              <InvoiceLines invoice={invoice} />
              <p className={styles.note}>
                {isDraft ? t('sales.pdf.draftPreview') : t('sales.pdf.languageNote')}
                {!internal && ` ${t('sales.pdf.viewerCopy')}`}
              </p>
              {/* Sin `isDraft`: al emitir, la caché pasa la factura a «emitida» antes de que
                  el diálogo reciba su `onSuccess`; si se desmontara entonces, TanStack Query
                  no lo llamaría y el panel no mostraría el número asignado. Solo se abre
                  desde el botón, que existe únicamente en borradores. */}
              {dialog === 'issue' && (
                <IssueSalesDialog
                  companyId={company.id}
                  invoice={invoice}
                  settings={settings}
                  onClose={() => setDialog(null)}
                  onIssued={(result) => {
                    setDialog(null);
                    setIssued(result);
                  }}
                />
              )}
              {dialog === 'delete' && isDraft && (
                <DeleteSalesDialog
                  companyId={company.id}
                  invoice={invoice}
                  onClose={() => setDialog(null)}
                  onDeleted={onClose}
                />
              )}
            </>
          );
        }}
      </QueryBoundary>
    </SidePanel>
  );
}

/** Bajo el título: estado y cliente. */
function PanelMeta({ invoice }: { invoice: SalesInvoiceDetail }) {
  return (
    <>
      <SalesStatusTag status={invoice.status} />
      <span>
        <SafeText text={invoice.customerName} />
      </span>
    </>
  );
}

function DataItem({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className={styles.dataItem}>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function InvoiceHeader({
  invoice,
  internal,
}: {
  invoice: SalesInvoiceDetail;
  /** Solo administrador y contador ven dirección, emails y observaciones. */
  internal: boolean;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const notSet = <span className={styles.notSet}>{t('sales.notSet')}</span>;
  const date = (value: string | null, empty: ReactNode = notSet) =>
    value === null ? empty : <span className="num">{format.date(value)}</span>;
  const draft = invoice.status === 'draft';
  return (
    <div className={styles.document}>
      <dl className={styles.dataList}>
        <DataItem label={t('sales.fields.number')}>
          {invoice.number ? (
            <span className="num">{invoice.number}</span>
          ) : (
            <span className={styles.notSet}>{t('sales.detail.numberPending')}</span>
          )}
        </DataItem>
        <DataItem label={t('sales.fields.customer')}>
          <Link to={partyPath(invoice.customerId)}>
            <SafeText text={invoice.customerName} />
          </Link>
          {invoice.customerTaxId && (
            <span className={styles.secondary}>
              {t('sales.fields.taxId')} <SafeText text={invoice.customerTaxId} />
            </span>
          )}
        </DataItem>
        <DataItem label={t('sales.fields.issueDate')}>
          {date(
            invoice.issueDate,
            <span className={styles.notSet}>{t('sales.detail.issueDatePending')}</span>,
          )}
        </DataItem>
        <DataItem label={t('sales.fields.dueDate')}>
          {date(
            invoice.dueDate,
            draft ? (
              <span className={styles.notSet}>{t('sales.detail.dueDatePending')}</span>
            ) : (
              notSet
            ),
          )}
        </DataItem>
        <DataItem label={t('sales.fields.deliveryDate')}>{date(invoice.deliveryDate)}</DataItem>
        <DataItem label={t('sales.fields.language')}>
          {t(`sales.languages.${invoice.language}`)}
        </DataItem>
        <DataItem label={t('sales.fields.entry')}>
          {invoice.journalEntryId && invoice.journalEntryNumber ? (
            <Link to={entryPath(invoice.journalEntryId)} className="num">
              {invoice.journalEntryNumber}
            </Link>
          ) : (
            notSet
          )}
        </DataItem>
        {internal && invoice.customerAddress !== null && (
          <DataItem label={t('sales.fields.address')}>
            {invoice.customerAddress === '' ? notSet : <SafeText text={invoice.customerAddress} />}
          </DataItem>
        )}
        {internal && invoice.createdByEmail !== null && (
          <DataItem label={t('sales.fields.createdBy')}>
            <SafeText text={invoice.createdByEmail} />
          </DataItem>
        )}
        {internal && invoice.issuedByEmail !== null && (
          <DataItem label={t('sales.fields.issuedBy')}>
            <SafeText text={invoice.issuedByEmail} />
          </DataItem>
        )}
        {internal && invoice.notes !== null && (
          <div className={`${styles.dataItem} ${styles.wideItem}`}>
            <dt>{t('sales.fields.notes')}</dt>
            <dd>{invoice.notes === '' ? notSet : <SafeText text={invoice.notes} />}</dd>
          </div>
        )}
      </dl>
      <p className={styles.note}>
        {invoice.customerDataIsSnapshot
          ? t('sales.detail.snapshot')
          : t('sales.detail.liveCustomer')}
      </p>
    </div>
  );
}

function InvoiceLines({ invoice }: { invoice: SalesInvoiceDetail }) {
  const { t } = useTranslation();
  const format = useFormat();
  const amount = (value: string) => format.amount(value, { currency: invoice.currency });
  const number = (value: string) => format.amount(value);
  if (invoice.lines.length === 0) return <Notice>{t('sales.detail.noLines')}</Notice>;
  const columns: TableColumn<SalesInvoiceLine>[] = [
    {
      key: 'no',
      header: t('sales.lines.lineNo'),
      render: (line) => <span className={styles.lineNo}>{String(line.lineNo)}</span>,
    },
    {
      key: 'description',
      header: t('sales.lines.description'),
      render: (line) => (
        <>
          <SafeText text={line.description} />
          <span className={styles.secondary}>
            <span className="num">{line.accountCode}</span> <SafeText text={line.accountName} />
          </span>
        </>
      ),
    },
    {
      key: 'quantity',
      header: t('sales.lines.quantity'),
      numeric: true,
      render: (line) => number(line.quantity),
    },
    {
      key: 'unitPrice',
      header: t('sales.lines.unitPrice'),
      numeric: true,
      render: (line) => number(line.unitPrice),
    },
    {
      key: 'discountPercent',
      header: t('sales.lines.discount'),
      numeric: true,
      render: (line) => number(line.discountPercent),
    },
    {
      key: 'amount',
      header: t('sales.lines.amount'),
      numeric: true,
      render: (line) => amount(line.amount),
    },
  ];
  return (
    <Table
      caption={t('sales.lines.title')}
      columns={columns}
      rows={invoice.lines}
      rowKey={(line) => String(line.lineNo)}
      totals={{
        label: t('sales.lines.total', { currency: invoice.currency }),
        values: { amount: amount(invoice.total) },
      }}
    />
  );
}
