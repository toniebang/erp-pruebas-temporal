import { type ReactNode, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate, useSearchParams } from 'react-router';
import { type CompanyMembership, LIST_PAGE_SIZE } from '../api/contract';
import { isApiError } from '../api/errors';
import {
  PURCHASE_STATUSES,
  type PurchaseInvoiceListQuery,
  type PurchaseInvoiceSummary,
  type PurchaseStatusFilter,
} from '../api/purchaseInvoiceContract';
import { Button } from '../components/Button';
import { Notice } from '../components/Notice';
import { ListBar } from '../components/ListBar';
import { ListSearch } from '../components/ListSearch';
import { AddButton } from '../components/AddButton';
import { ListHeader } from '../components/PageHeader';
import { Pager } from '../components/Pager';
import { PeriodFilter } from '../components/PeriodFilter';
import { QueryBoundary } from '../components/QueryBoundary';
import { SafeText } from '../components/SafeText';
import { useDebouncedValue } from '../components/useDebouncedValue';
import { SelectField } from '../components/SelectField';
import { Table, type TableColumn } from '../components/Table';
import { type TabItem, Tabs } from '../components/Tabs';
import { LedgerStatus } from '../components/LedgerStatus';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { usePurchaseInvoices } from '../data/purchaseInvoiceQueries';
import { useFormat } from '../format/useFormat';
import { stripControlChars } from '../format/unicodeText';
import { isPurchaseInvoiceId } from '../api/purchaseInvoices';
import { DocumentPanelLink } from '../components/DocumentPanelLink';
import { rowLinkOf } from '../components/documentPanel';
import { useDocumentPanel } from '../components/useDocumentPanel';
import { NEW_PURCHASE_INVOICE_PATH } from './links';
import { PurchaseInvoicePanel } from './PurchaseInvoicePanel';
import { ReceivedInvoicesBookTab } from './ReceivedInvoicesBookTab';
import { SupplierPicker } from './SupplierPicker';
import styles from '../entries/Entries.module.css';

const TAB_IDS = ['invoices', 'book'] as const;
type TabId = (typeof TAB_IDS)[number];
const TAB_PARAM = 'tab';
const STATUS_FILTERS: readonly PurchaseStatusFilter[] = ['all', ...PURCHASE_STATUSES];

/**
 * Pantalla «Facturas de compra»: lista con filtros y libro de facturas recibidas. Cada
 * factura se abre en un panel lateral sobre la lista (`?invoice=<id>`), sin salir de ella.
 */
export function PurchaseInvoicesPage() {
  const company = useCompany();
  return <Purchases key={company.id} company={company} />;
}

function Purchases({ company }: { company: CompanyMembership }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const tab: TabId = TAB_IDS.find((id) => id === params.get(TAB_PARAM)) ?? 'invoices';
  const canManage = can(company.role, 'managePurchaseInvoice');
  const panel = useDocumentPanel();
  const sectionRef = useRef<HTMLElement>(null);
  const openId = panel.invoiceId;
  // Al cerrar, el foco vuelve al enlace de la fila de la factura (si sigue en la lista).
  const rowLink = () => rowLinkOf(sectionRef.current, openId, isPurchaseInvoiceId);
  const tabs: TabItem<TabId>[] = [
    { id: 'invoices', label: t('purchases.tabs.invoices') },
    { id: 'book', label: t('purchases.tabs.book') },
  ];
  return (
    <section className={styles.page} ref={sectionRef}>
      <ListHeader title={t('purchases.title')} intro={t('purchases.intro')} />
      <Tabs
        label={t('purchases.tabs.label')}
        tabs={tabs}
        selected={tab}
        onSelect={(id) => {
          setParams(
            (current) => {
              const next = new URLSearchParams(current);
              if (id === 'invoices') next.delete(TAB_PARAM);
              else next.set(TAB_PARAM, id);
              return next;
            },
            { replace: true },
          );
        }}
      >
        {tab === 'invoices' ? (
          <InvoiceList
            company={company}
            actions={
              canManage ? (
                <AddButton
                  label={t('purchases.create')}
                  onClick={() => void navigate(NEW_PURCHASE_INVOICE_PATH)}
                />
              ) : undefined
            }
          />
        ) : (
          <ReceivedInvoicesBookTab companyId={company.id} />
        )}
      </Tabs>
      {openId !== null && (
        <PurchaseInvoicePanel
          key={openId}
          invoiceId={openId}
          onClose={panel.close}
          returnFocus={rowLink}
        />
      )}
    </section>
  );
}

function InvoiceList({ company, actions }: { company: CompanyMembership; actions: ReactNode }) {
  const { t } = useTranslation();
  const [text, setText] = useState('');
  const search = useDebouncedValue(text.trim(), 300);
  const [status, setStatus] = useState<PurchaseStatusFilter>('all');
  const [supplier, setSupplier] = useState({ id: '', text: '' });
  const [period, setPeriod] = useState({ dateFrom: '', dateTo: '' });
  const [page, setPage] = useState(1);
  const query: PurchaseInvoiceListQuery = {
    status,
    search,
    supplierId: supplier.id,
    ...period,
    page,
  };
  const result = usePurchaseInvoices(company.id, query);
  const filtered =
    search !== '' ||
    status !== 'all' ||
    supplier.id !== '' ||
    period.dateFrom !== '' ||
    period.dateTo !== '';

  if (page > 1 && isApiError(result.error) && result.error.kind === 'notFound') setPage(1);

  return (
    <div className={styles.invoiceList} data-wide-page="">
      <ListBar
        search={
          <ListSearch
            label={t('purchases.filters.search')}
            maxLength={200}
            value={text}
            onChange={(event) => {
              setText(event.target.value);
              setPage(1);
            }}
          />
        }

        actions={actions}
        status={
          result.data && (result.data.count > 0 || filtered)
            ? result.isPlaceholderData
              ? t('purchases.searching')
              : t('purchases.count', { count: result.data.count })
            : undefined
        }
      >
        <SelectField
          label={t('purchases.filters.status')}
          value={status}
          onChange={(event) => {
            const value = STATUS_FILTERS.find((item) => item === event.target.value);
            if (value) {
              setStatus(value);
              setPage(1);
            }
          }}
          options={STATUS_FILTERS.map((value) => ({
            value,
            label: t(`purchases.filters.statuses.${value}`),
          }))}
        />
        <div>
          <SupplierPicker
            companyId={company.id}
            label={t('purchases.filters.supplier')}
            status="all"
            text={supplier.text}
            onType={(text) => {
              // Al vaciar el campo se quita el filtro.
              if (text.trim() === '' && supplier.id !== '') setPage(1);
              setSupplier({ id: text.trim() === '' ? '' : supplier.id, text });
            }}
            onChoose={(party) => {
              setSupplier({ id: party.id, text: stripControlChars(party.name) });
              setPage(1);
            }}
          />
          {supplier.id !== '' && (
            <Button
              onClick={() => {
                setSupplier({ id: '', text: '' });
                setPage(1);
              }}
            >
              {t('purchases.filters.clearSupplier')}
            </Button>
          )}
        </div>
        <PeriodFilter
          value={period}
          optional
          onApply={(next) => {
            setPeriod(next);
            setPage(1);
          }}
        />
      </ListBar>
      <QueryBoundary
        query={result}
        loadingText={t('purchases.loading')}
        errorTitle={t('purchases.loadError')}
      >
        {(data) => {
          if (data.count === 0 && !filtered) {
            return (
              <div className={styles.empty}>
                <h2>{t('purchases.empty.title')}</h2>
                <p>
                  {can(company.role, 'managePurchaseInvoice')
                    ? t('purchases.empty.text')
                    : t('purchases.empty.readOnly')}
                </p>
              </div>
            );
          }
          const counted = Math.max(1, Math.ceil(data.count / LIST_PAGE_SIZE));
          const pages = data.hasNext ? Math.max(counted, page + 1) : Math.max(page, counted);
          return (
            <>
              {data.results.length === 0 ? (
                <Notice>{t('purchases.noResults')}</Notice>
              ) : (
                <InvoicesTable invoices={data.results} />
              )}
              <Pager
                label={t('purchases.pager')}
                page={page}
                pages={pages}
                busy={result.isPlaceholderData}
                onPage={setPage}
              />
            </>
          );
        }}
      </QueryBoundary>
      <p className={styles.note}>{t('purchases.filters.periodNote')}</p>
    </div>
  );
}

function InvoicesTable({ invoices }: { invoices: readonly PurchaseInvoiceSummary[] }) {
  const { t } = useTranslation();
  const format = useFormat();
  const date = (value: string | null) =>
    value === null ? '' : <span className="num">{format.date(value)}</span>;
  const company = useCompany();
  const columns: TableColumn<PurchaseInvoiceSummary>[] = [
    {
      key: 'supplierNumber',
      header: t('purchases.fields.supplierNumber'),
      render: (invoice) => (
        <DocumentPanelLink invoiceId={invoice.id} className={styles.strong}>
          <SafeText text={invoice.supplierInvoiceNumber} />
        </DocumentPanelLink>
      ),
    },
    {
      key: 'supplier',
      header: t('purchases.fields.supplier'),
      render: (invoice) => <SafeText text={invoice.supplierName} />,
    },
    {
      key: 'supplierDate',
      header: t('purchases.fields.supplierDate'),
      render: (invoice) => date(invoice.supplierInvoiceDate),
    },
    {
      key: 'number',
      header: t('purchases.fields.number'),
      render: (invoice) => <span className="num ledger-code">{invoice.number ?? ''}</span>,
    },
    {
      key: 'registrationDate',
      header: t('purchases.fields.registrationDate'),
      render: (invoice) => date(invoice.registrationDate),
    },
    {
      key: 'recordedTime',
      header: t('invoiceEdit.time'),
      render: (invoice) => {
        const at = invoice.registeredAt ?? invoice.createdAt;
        return (
          <time dateTime={at} className="num" title={format.dateTime(at)}>
            {format.time(new Date(at))}
          </time>
        );
      },
    },
    {
      key: 'status',
      header: t('purchases.fields.status'),
      render: (invoice) => (
        <LedgerStatus state={invoice.status}>
          {t(`purchases.status.${invoice.status}`)}
        </LedgerStatus>
      ),
    },
    {
      key: 'total',
      header: t('purchases.fields.base'),
      numeric: true,
      render: (invoice) => format.amount(invoice.supplierTotal, { currency: invoice.currency }),
    },
  ];
  if (can(company.role, 'viewInternalUserEmail')) {
    columns.push({
      key: 'recordedBy',
      header: t('invoiceEdit.actor'),
      render: (invoice) => <SafeText text={invoice.recordedBy ?? '—'} />,
    });
  }
  return (
    <Table
      className={styles.invoiceTable}
      caption={t('purchases.tableCaption')}
      hideCaption
      columns={columns}
      rows={invoices}
      rowKey={(invoice) => invoice.id}
    />
  );
}
