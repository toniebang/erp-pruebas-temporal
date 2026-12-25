import { type ReactNode, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation, useNavigate } from 'react-router';
import type { CompanyMembership } from '../api/contract';
import {
  missingPurchasingSettings,
  type PurchaseInvoiceDetail,
  type PurchaseInvoiceLine,
} from '../api/purchaseInvoiceContract';
import { isPurchaseInvoiceId } from '../api/purchaseInvoices';
import { Button } from '../components/Button';
import { Icon } from '../components/Icon';
import actionsStyles from '../components/InvoiceActions.module.css';
import { Notice } from '../components/Notice';
import { QueryBoundary } from '../components/QueryBoundary';
import { SafeText } from '../components/SafeText';
import { SidePanel } from '../components/SidePanel';
import { Table, type TableColumn } from '../components/Table';
import { Tag } from '../components/Tag';
import { useServices } from '../app/servicesContext';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { useRememberDocument } from '../data/recentDocuments';
import { usePurchaseInvoice, usePurchasingSettings } from '../data/purchaseInvoiceQueries';
import { entryPath } from '../entries/links';
import { compareDecimals, subtractDecimals } from '../format/decimalMath';
import { useFormat } from '../format/useFormat';
import { partyPath } from '../parties/links';
import { PurchaseAttachments } from './PurchaseAttachments';
import { DeletePurchaseDialog } from './DeletePurchaseDialog';
import { editPurchaseInvoicePath, navigationStateOf } from './links';
import { RegisterPurchaseDialog } from './RegisterPurchaseDialog';
import { ServerWarnings } from './ServerWarnings';
import styles from '../entries/Entries.module.css';

export interface PurchaseInvoicePanelProps {
  invoiceId: string;
  /** Cierra el panel (Esc, botón, fondo o tras borrar el borrador). */
  onClose: () => void;
  /** La fila de la lista que lo abrió, para devolverle el foco al cerrar. */
  returnFocus?: (() => HTMLElement | null | undefined) | undefined;
}

/**
 * Una factura de compra en el panel lateral sobre la lista: datos, líneas, adjuntos y,
 * en borrador, editar, registrar y borrar según el rol.
 */
export function PurchaseInvoicePanel(props: PurchaseInvoicePanelProps) {
  const company = useCompany();
  const { t } = useTranslation();
  if (!isPurchaseInvoiceId(props.invoiceId)) {
    return (
      <SidePanel
        title={t('purchases.detail.title')}
        closeLabel={t('purchases.panel.close')}
        onClose={props.onClose}
        returnFocus={props.returnFocus}
      >
        <Notice variant="error">{t('purchases.detail.notFound')}</Notice>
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
}: PurchaseInvoicePanelProps & { company: CompanyMembership }) {
  const { t } = useTranslation();
  const location = useLocation();
  const navigate = useNavigate();
  const format = useFormat();
  const query = usePurchaseInvoice(company.id, invoiceId);
  useRememberDocument('purchases', query.isSuccess ? query.data : undefined);
  const settingsQuery = usePurchasingSettings(company.id);
  const [dialog, setDialog] = useState<'register' | 'delete' | null>(null);
  const [registerWarnings, setRegisterWarnings] = useState<string[] | null>(null);
  const { client } = useServices();
  // Los avisos de «guardado» se leen una vez (solo si son de esta sesión y empresa) y se
  // quitan del historial: «Atrás» o recargar no los vuelve a mostrar.
  const [saved] = useState(() =>
    navigationStateOf(location.state, {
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
  const canManage = can(company.role, 'managePurchaseInvoice');
  const canRegister = can(company.role, 'registerPurchaseInvoice');

  const invoice = query.data;
  const draft = invoice?.status === 'draft';
  const title = !invoice
    ? t('purchases.detail.title')
    : invoice.number
      ? t('purchases.detail.titleNumber', { number: invoice.number })
      : t('purchases.detail.titleDraft');

  return (
    <SidePanel
      title={title}
      meta={invoice && <PanelMeta invoice={invoice} />}
      closeLabel={t('purchases.panel.close')}
      onClose={onClose}
      returnFocus={returnFocus}
      footer={
        invoice && draft && (canManage || canRegister) ? (
          <div className={actionsStyles.actions}>
            {canManage && (
              <Button className={actionsStyles.remove} onClick={() => setDialog('delete')}>
                <Icon name="delete" size={17} />
                {t('purchases.detail.delete')}
              </Button>
            )}
            {canManage && (
              <Button
                className={actionsStyles.edit}
                onClick={() => void navigate(editPurchaseInvoicePath(invoice.id))}
              >
                <Icon name="edit" size={17} />
                {t('purchases.detail.edit')}
              </Button>
            )}
            {canRegister && (
              <Button variant="primary" onClick={() => setDialog('register')}>
                <Icon name="issue" size={18} />
                {t('purchases.detail.register')}
              </Button>
            )}
          </div>
        ) : undefined
      }
    >
      <QueryBoundary
        query={query}
        loadingText={t('purchases.detail.loading')}
        errorTitle={t('purchases.detail.loadError')}
      >
        {(invoice) => {
          const draft = invoice.status === 'draft';
          const mismatch = compareDecimals(invoice.total, invoice.supplierTotal) !== 0;
          const settings = settingsQuery.data;
          return (
            <>
              {draft && settings && missingPurchasingSettings(settings) && (
                <Notice variant="warning">{t('purchases.missingSettings')}</Notice>
              )}
              {saved && registerWarnings === null && (
                <Notice variant="success">{t('purchases.detail.saved')}</Notice>
              )}
              {registerWarnings !== null && (
                <Notice variant="success">
                  {t('purchases.detail.registered', { number: invoice.number ?? '' })}
                </Notice>
              )}
              <ServerWarnings
                title={t('purchases.warningsTitle')}
                warnings={registerWarnings ?? invoice.draftWarnings ?? saved?.warnings ?? []}
              />
              {draft && <Notice variant="warning">{t('purchases.vatNotice')}</Notice>}
              {draft && mismatch && (
                <Notice variant="warning">
                  {t('purchases.detail.mismatch', {
                    base: format.amount(invoice.supplierTotal, { currency: invoice.currency }),
                    lines: format.amount(invoice.total, { currency: invoice.currency }),
                    difference: format.amount(
                      subtractDecimals(invoice.supplierTotal, invoice.total),
                      { currency: invoice.currency },
                    ),
                    currency: invoice.currency,
                  })}
                </Notice>
              )}
              <InvoiceHeader
                invoice={invoice}
                internal={can(company.role, 'viewPurchaseInternalData')}
              />
              <InvoiceLines invoice={invoice} />
              {canManage && <PurchaseAttachments companyId={company.id} invoiceId={invoice.id} />}
              {dialog === 'register' && (
                <RegisterPurchaseDialog
                  companyId={company.id}
                  invoice={invoice}
                  payableAccountCode={settings?.payableAccountCode ?? null}
                  onClose={() => setDialog(null)}
                  onRegistered={(warnings) => {
                    setDialog(null);
                    setRegisterWarnings(warnings);
                  }}
                />
              )}
              {dialog === 'delete' && (
                <DeletePurchaseDialog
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

/** Bajo el título: estado, número del proveedor y proveedor. */
function PanelMeta({ invoice }: { invoice: PurchaseInvoiceDetail }) {
  const { t } = useTranslation();
  return (
    <>
      <Tag tone={invoice.status === 'registered' ? 'positive' : 'pending'}>
        {t(`purchases.status.${invoice.status}`)}
      </Tag>
      <span className="num">
        <SafeText text={invoice.supplierInvoiceNumber} />
      </span>
      <span>
        <SafeText text={invoice.supplierName} />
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
  invoice: PurchaseInvoiceDetail;
  /** Solo administrador y contador ven dirección, emails y observaciones. */
  internal: boolean;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const notSet = <span className={styles.notSet}>{t('purchases.notSet')}</span>;
  const date = (value: string | null) =>
    value === null ? notSet : <span className="num">{format.date(value)}</span>;
  return (
    <div className={styles.document}>
      <dl className={styles.dataList}>
        <DataItem label={t('purchases.fields.number')}>
          {invoice.number ? <span className="num">{invoice.number}</span> : notSet}
        </DataItem>
        <DataItem label={t('purchases.fields.supplier')}>
          <Link to={partyPath(invoice.supplierId)}>
            <SafeText text={invoice.supplierName} />
          </Link>
          {invoice.supplierTaxId && (
            <span className={styles.secondary}>
              {t('purchases.fields.taxId')} <SafeText text={invoice.supplierTaxId} />
            </span>
          )}
        </DataItem>
        <DataItem label={t('purchases.fields.supplierNumber')}>
          <SafeText text={invoice.supplierInvoiceNumber} />
        </DataItem>
        <DataItem label={t('purchases.fields.supplierDate')}>
          {date(invoice.supplierInvoiceDate)}
        </DataItem>
        <DataItem label={t('purchases.fields.registrationDate')}>
          {date(invoice.registrationDate)}
        </DataItem>
        <DataItem label={t('purchases.fields.dueDate')}>{date(invoice.dueDate)}</DataItem>
        <DataItem label={t('purchases.fields.entry')}>
          {invoice.journalEntryId && invoice.journalEntryNumber ? (
            <Link to={entryPath(invoice.journalEntryId)} className="num">
              {invoice.journalEntryNumber}
            </Link>
          ) : (
            notSet
          )}
        </DataItem>
        {internal && invoice.supplierAddress !== null && (
          <DataItem label={t('purchases.fields.address')}>
            {invoice.supplierAddress === '' ? notSet : <SafeText text={invoice.supplierAddress} />}
          </DataItem>
        )}
        {internal && invoice.createdByEmail !== null && (
          <DataItem label={t('purchases.fields.createdBy')}>
            <SafeText text={invoice.createdByEmail} />
          </DataItem>
        )}
        {internal && invoice.registeredByEmail !== null && (
          <DataItem label={t('purchases.fields.registeredBy')}>
            <SafeText text={invoice.registeredByEmail} />
          </DataItem>
        )}
        {internal && invoice.notes !== null && (
          <div className={`${styles.dataItem} ${styles.wideItem}`}>
            <dt>{t('purchases.fields.notes')}</dt>
            <dd>{invoice.notes === '' ? notSet : <SafeText text={invoice.notes} />}</dd>
          </div>
        )}
      </dl>
      <p className={styles.note}>
        {invoice.supplierDataIsSnapshot
          ? t('purchases.detail.snapshot')
          : t('purchases.detail.liveSupplier')}
      </p>
    </div>
  );
}

function InvoiceLines({ invoice }: { invoice: PurchaseInvoiceDetail }) {
  const { t } = useTranslation();
  const format = useFormat();
  const amount = (value: string) => format.amount(value, { currency: invoice.currency });
  const number = (value: string) => format.amount(value);
  if (invoice.lines.length === 0) return <Notice>{t('purchases.detail.noLines')}</Notice>;
  const columns: TableColumn<PurchaseInvoiceLine>[] = [
    {
      key: 'no',
      header: t('purchases.form.lineNo'),
      render: (line) => <span className={styles.lineNo}>{String(line.lineNo)}</span>,
    },
    {
      key: 'account',
      header: t('purchases.form.account'),
      render: (line) => (
        <>
          <span className={`${styles.strong} num`}>{line.accountCode}</span>
          <span className={styles.secondary}>
            <SafeText text={line.accountName} />
          </span>
        </>
      ),
    },
    {
      key: 'description',
      header: t('purchases.form.description'),
      render: (line) => <SafeText text={line.description} />,
    },
    {
      key: 'quantity',
      header: t('purchases.form.quantity'),
      numeric: true,
      render: (line) => number(line.quantity),
    },
    {
      key: 'unitPrice',
      header: t('purchases.form.unitPrice'),
      numeric: true,
      render: (line) => number(line.unitPrice),
    },
    {
      key: 'discountPercent',
      header: t('purchases.form.discount'),
      numeric: true,
      render: (line) => number(line.discountPercent),
    },
    {
      key: 'amount',
      header: t('purchases.form.amount'),
      numeric: true,
      render: (line) => amount(line.amount),
    },
  ];
  return (
    <>
      <Table
        caption={t('purchases.form.linesTitle')}
        columns={columns}
        rows={invoice.lines}
        rowKey={(line) => String(line.lineNo)}
        totals={{
          label: t('purchases.detail.linesTotal'),
          values: { amount: amount(invoice.total) },
        }}
      />
      <p className={styles.strong}>
        {t('purchases.detail.supplierTotal', {
          amount: amount(invoice.supplierTotal),
          currency: invoice.currency,
        })}
      </p>
    </>
  );
}
