import { type ReactNode, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';
import { type CompanyMembership, LIST_PAGE_SIZE } from '../api/contract';
import { isApiError } from '../api/errors';
import {
  SALES_STATUSES,
  type SalesInvoiceListQuery,
  type SalesInvoiceSummary,
  type SalesStatusFilter,
} from '../api/salesInvoiceContract';
import { isSalesInvoiceId } from '../api/salesInvoices';
import { Button } from '../components/Button';
import { DocumentPanelLink } from '../components/DocumentPanelLink';
import { rowLinkOf } from '../components/documentPanel';
import { Notice } from '../components/Notice';
import { ListBar } from '../components/ListBar';
import { ListSearch } from '../components/ListSearch';
import { AddButton } from '../components/AddButton';
import { ListHeader } from '../components/PageHeader';
import { Pager } from '../components/Pager';
import { PeriodFilter } from '../components/PeriodFilter';
import { QueryBoundary } from '../components/QueryBoundary';
import { SafeText } from '../components/SafeText';
import { SelectField } from '../components/SelectField';
import { Table, type TableColumn } from '../components/Table';
import { useDebouncedValue } from '../components/useDebouncedValue';
import { useDocumentPanel } from '../components/useDocumentPanel';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { useSalesInvoices } from '../data/salesInvoiceQueries';
import { stripControlChars } from '../format/unicodeText';
import { useFormat } from '../format/useFormat';
import { PartyPicker } from '../parties/PartyPicker';
import { NEW_SALES_INVOICE_PATH } from './links';
import { SalesInvoicePanel } from './SalesInvoicePanel';
import { LedgerStatus } from '../components/LedgerStatus';
import styles from '../entries/Entries.module.css';

const STATUS_FILTERS: readonly SalesStatusFilter[] = ['all', ...SALES_STATUSES];

/**
 * Pantalla «Facturas de venta»: lista con filtros y paginación y, para quien puede,
 * «Nueva factura de venta». Cada factura se abre en un panel lateral sobre la lista
 * (`?invoice=<id>`), donde un borrador se edita, se borra o se emite.
 */
export function SalesInvoicesPage() {
  const company = useCompany();
  return <Sales key={company.id} company={company} />;
}

function Sales({ company }: { company: CompanyMembership }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const panel = useDocumentPanel();
  const sectionRef = useRef<HTMLElement>(null);
  const openId = panel.invoiceId;
  // Al cerrar, el foco vuelve al enlace de la fila de la factura (si sigue en la lista).
  const rowLink = () => rowLinkOf(sectionRef.current, openId, isSalesInvoiceId);
  return (
    <section className={styles.page} ref={sectionRef}>
      <ListHeader title={t('sales.title')} intro={t('sales.intro')} />
      <InvoiceList
        company={company}
        actions={
          can(company.role, 'manageSalesInvoice') ? (
            <AddButton
              label={t('sales.create')}
              onClick={() => void navigate(NEW_SALES_INVOICE_PATH)}
            />
          ) : undefined
        }
      />
      {openId !== null && (
        <SalesInvoicePanel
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
  const [status, setStatus] = useState<SalesStatusFilter>('all');
  const [customer, setCustomer] = useState({ id: '', text: '' });
  const [period, setPeriod] = useState({ dateFrom: '', dateTo: '' });
  const [page, setPage] = useState(1);
  const query: SalesInvoiceListQuery = { search, status, customerId: customer.id, ...period, page };
  const result = useSalesInvoices(company.id, query);
  const filtered =
    search !== '' ||
    status !== 'all' ||
    customer.id !== '' ||
    period.dateFrom !== '' ||
    period.dateTo !== '';

  if (page > 1 && isApiError(result.error) && result.error.kind === 'notFound') setPage(1);

  return (
    <div className={styles.invoiceList} data-wide-page="">
      <ListBar
        search={
          <ListSearch
            label={t('sales.filters.search')}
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
              ? t('sales.searching')
              : t('sales.count', { count: result.data.count })
            : undefined
        }
      >
        <SelectField
          label={t('sales.filters.status')}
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
            label: t(`sales.filters.statuses.${value}`),
          }))}
        />
        <div>
          <PartyPicker
            companyId={company.id}
            label={t('sales.filters.customer')}
            type="customers"
            status="all"
            texts={{
              loading: t('sales.customer.loading'),
              none: t('sales.customer.none'),
              error: t('sales.customer.error'),
            }}
            text={customer.text}
            onType={(text) => {
              // Al vaciar el campo se quita el filtro.
              if (text.trim() === '' && customer.id !== '') setPage(1);
              setCustomer({ id: text.trim() === '' ? '' : customer.id, text });
            }}
            onChoose={(party) => {
              setCustomer({ id: party.id, text: stripControlChars(party.name) });
              setPage(1);
            }}
          />
          {customer.id !== '' && (
            <Button
              onClick={() => {
                setCustomer({ id: '', text: '' });
                setPage(1);
              }}
            >
              {t('sales.filters.clearCustomer')}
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
        loadingText={t('sales.loading')}
        errorTitle={t('sales.loadError')}
      >
        {(data) => {
          if (data.count === 0 && !filtered) {
            return (
              <div className={styles.empty}>
                <h2>{t('sales.empty.title')}</h2>
                <p>{t('sales.empty.text')}</p>
              </div>
            );
          }
          const counted = Math.max(1, Math.ceil(data.count / LIST_PAGE_SIZE));
          const pages = data.hasNext ? Math.max(counted, page + 1) : Math.max(page, counted);
          return (
            <>
              {data.results.length === 0 ? (
                <Notice>{t('sales.noResults')}</Notice>
              ) : (
                <InvoicesTable invoices={data.results} />
              )}
              <Pager
                label={t('sales.pager')}
                page={page}
                pages={pages}
                busy={result.isPlaceholderData}
                onPage={setPage}
              />
            </>
          );
        }}
      </QueryBoundary>
      <p className={styles.note}>{t('sales.filters.periodNote')}</p>
    </div>
  );
}

function InvoicesTable({ invoices }: { invoices: readonly SalesInvoiceSummary[] }) {
  const { t } = useTranslation();
  const format = useFormat();
  const company = useCompany();
  const columns: TableColumn<SalesInvoiceSummary>[] = [
    {
      key: 'number',
      header: t('sales.fields.number'),
      render: (invoice) => (
        <DocumentPanelLink invoiceId={invoice.id} className={`${styles.strong} num`}>
          {invoice.number ?? t('sales.fields.draftNumber', { id: invoice.id })}
        </DocumentPanelLink>
      ),
    },
    {
      key: 'issueDate',
      header: t('sales.fields.issueDate'),
      render: (invoice) =>
        invoice.issueDate === null ? (
          <span className={styles.notSet}>{t('sales.notSet')}</span>
        ) : (
          <span className="num">{format.date(invoice.issueDate)}</span>
        ),
    },
    {
      key: 'recordedTime',
      header: t('invoiceEdit.time'),
      render: (invoice) => {
        const at = invoice.issuedAt ?? invoice.createdAt;
        return (
          <time dateTime={at} className="num" title={format.dateTime(at)}>
            {format.time(new Date(at))}
          </time>
        );
      },
    },
    {
      key: 'customer',
      header: t('sales.fields.customer'),
      render: (invoice) => <SafeText text={invoice.customerName} />,
    },
    {
      key: 'status',
      header: t('sales.fields.status'),
      render: (invoice) => (
        <LedgerStatus state={invoice.status}>{t(`sales.status.${invoice.status}`)}</LedgerStatus>
      ),
    },
    {
      key: 'total',
      header: t('sales.fields.total'),
      numeric: true,
      render: (invoice) => format.amount(invoice.total, { currency: invoice.currency }),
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
      caption={t('sales.tableCaption')}
      hideCaption
      columns={columns}
      rows={invoices}
      rowKey={(invoice) => invoice.id}
    />
  );
}
