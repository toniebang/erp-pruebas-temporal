import { SafeText } from '../components/SafeText';
import { type ReactNode, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation, useParams } from 'react-router';
import type { CompanyMembership } from '../api/contract';
import { isEntryId } from '../api/entries';
import type { EntryDetail } from '../api/entryContract';
import { ApiError } from '../api/errors';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Notice } from '../components/Notice';
import { PageHeader } from '../components/PageHeader';
import { QueryBoundary } from '../components/QueryBoundary';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { useRememberDocument } from '../data/recentDocuments';
import { useEntry, useJournals } from '../data/entryQueries';
import { useFiscalYearName } from '../fiscalYears/useFiscalYearName';
import { useFormat } from '../format/useFormat';
import { canOfferReversal } from './entryLabels';
import { EntryLinesTable } from './EntryLinesTable';
import { ENTRIES_PATH, entryPath, postedNumberOf } from './links';
import { ReverseEntryDialog } from './ReverseEntryDialog';
import type { IdempotencyMemory } from './useEntryDraft';
import styles from './Entries.module.css';

/** Detalle de un asiento: cabecera, líneas con totales y, si procede, «Revertir asiento». */
export function EntryDetailPage() {
  const company = useCompany();
  const { entryId = '' } = useParams();
  // Un id que no puede existir (texto, ceros a la izquierda...) no se pide al servidor.
  if (!isEntryId(entryId)) return <EntryNotFound />;
  return <Detail key={`${company.id}-${entryId}`} company={company} entryId={entryId} />;
}

function EntryNotFound() {
  const { t } = useTranslation();
  return (
    <section className={styles.page}>
      <Link to={ENTRIES_PATH} className={styles.back}>
        {t('entries.detail.back')}
      </Link>
      <PageHeader title={t('entries.detail.title')} />
      <ApiErrorNotice
        error={new ApiError('notFound', { status: 404 })}
        title={t('entries.detail.loadError')}
      />
    </section>
  );
}

function Detail({ company, entryId }: { company: CompanyMembership; entryId: string }) {
  const { t } = useTranslation();
  const location = useLocation();
  const query = useEntry(company.id, entryId);
  useRememberDocument('entries', query.isSuccess ? query.data : undefined);
  const [reversing, setReversing] = useState(false);
  const [reversal, setReversal] = useState<EntryDetail | null>(null);
  const [idempotencyKeys] = useState<IdempotencyMemory>(() => new Map());
  const posted = postedNumberOf(location.state);
  const entry = query.data;
  const canReverse =
    can(company.role, 'reverseEntry') && entry !== undefined && canOfferReversal(entry);

  return (
    <section className={styles.page}>
      <Link to={ENTRIES_PATH} className={styles.back}>
        {t('entries.detail.back')}
      </Link>
      <PageHeader
        title={
          entry
            ? t('entries.detail.titleNumber', { number: entry.number })
            : t('entries.detail.title')
        }
        actions={
          canReverse ? (
            <Button
              size="header"
              onClick={() => {
                setReversal(null);
                setReversing(true);
              }}
            >
              {t('entries.detail.reverse')}
            </Button>
          ) : undefined
        }
      />
      {posted && entry?.number === posted && !reversal && (
        <Notice variant="success">{t('entries.detail.posted', { number: posted })}</Notice>
      )}
      {reversal && entry && (
        <Notice variant="success">
          {t(reversal.partial ? 'storno.done' : 'entries.reverse.done', {
            number: entry.number,
            reversal: reversal.number,
          })}{' '}
          <Link to={entryPath(reversal.id)}>
            {t('entries.detail.openEntry', { number: reversal.number })}
          </Link>
        </Notice>
      )}
      <QueryBoundary
        query={query}
        loadingText={t('entries.detail.loading')}
        errorTitle={t('entries.detail.loadError')}
      >
        {(data) => (
          <>
            <ReversalNotices entry={data} />
            <EntryHeader companyId={company.id} role={company.role} entry={data} />
            <EntryLinesTable entry={data} currency={company.currency} />
          </>
        )}
      </QueryBoundary>

      {reversing && entry && (
        <ReverseEntryDialog
          companyId={company.id}
          entry={entry}
          idempotencyKeys={idempotencyKeys}
          onClose={() => setReversing(false)}
          onReversed={(created) => {
            setReversing(false);
            setReversal(created);
          }}
        />
      )}
    </section>
  );
}

function ReversalNotices({ entry }: { entry: EntryDetail }) {
  const format = useFormat();
  const { t } = useTranslation();
  return (
    <>
      {entry.corrections && (
        <Notice>
          <strong>{t('storno.history')}</strong>
          {entry.corrections.map((c) => (
            <p key={c.id}>
              {format.date(c.date)} · <Link to={entryPath(c.id)}>{c.number}</Link>
            </p>
          ))}
        </Notice>
      )}
      {entry.reversalOfId && entry.reversalOfNumber && (
        <Notice variant="warning">
          {entry.partial
            ? t('storno.of', { number: entry.reversalOfNumber })
            : entry.storno
              ? t('entries.detail.isStorno', { number: entry.reversalOfNumber })
              : t('entries.detail.isReversal', { number: entry.reversalOfNumber })}{' '}
          <Link to={entryPath(entry.reversalOfId)}>
            {t('entries.detail.openEntry', { number: entry.reversalOfNumber })}
          </Link>
        </Notice>
      )}
      {entry.reversedById && entry.reversedByNumber && (
        <Notice variant="warning">
          {t('entries.detail.isReversed', { number: entry.reversedByNumber })}{' '}
          <Link to={entryPath(entry.reversedById)}>
            {t('entries.detail.openEntry', { number: entry.reversedByNumber })}
          </Link>
        </Notice>
      )}
    </>
  );
}

/** Forma mínima de un email (sin espacios ni caracteres de control, con @ y dominio). */
const LOOKS_LIKE_EMAIL = /^[^\s@\p{C}]+@[^\s@\p{C}]+\.[^\s@\p{C}]+$/u;

function EntryHeader({
  companyId,
  role,
  entry,
}: {
  companyId: string;
  role: CompanyMembership['role'];
  entry: EntryDetail;
}) {
  const { t } = useTranslation();
  // El backend ya no se lo envía al lector; además, no se pinta si el rol no lo permite.
  const canSeeEmail = can(role, 'viewInternalUserEmail');
  const format = useFormat();
  // El nombre del diario viene de la lista de diarios (el asiento solo trae el código).
  const journals = useJournals(companyId);
  const journal = journals.data?.find((item) => item.id === entry.journalId);
  // El número de registro vuelve a 1 en cada ejercicio (0021): se muestra con el suyo.
  const fiscalYear = useFiscalYearName(companyId)(entry.fiscalYearId);
  const notSet = <span className={styles.notSet}>{t('entries.detail.notSet')}</span>;
  const item = (label: string, value: ReactNode, wide = false) => (
    <div className={wide ? `${styles.dataItem} ${styles.wideItem}` : styles.dataItem}>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
  return (
    <section className={styles.document} aria-label={t('entries.detail.header')}>
      <dl className={styles.dataList}>
        {item(t('entries.detail.number'), <span className="num">{entry.number}</span>)}
        {item(
          t('entries.detail.registration'),
          <span className="num">{String(entry.registrationNumber)}</span>,
        )}
        {fiscalYear !== null &&
          item(t('entries.detail.fiscalYear'), <span className="num">{fiscalYear}</span>)}
        {entry.operationDate &&
          item(
            t('lateEntry.operation'),
            <span className="num">{format.date(entry.operationDate)}</span>,
          )}
        {item(
          t(entry.operationDate ? 'lateEntry.posting' : 'entries.detail.date'),
          <span className="num">{format.date(entry.date)}</span>,
        )}
        {item(
          t('entries.detail.journal'),
          journal ? (
            <>
              {journal.code} — <SafeText text={journal.name} />
            </>
          ) : (
            entry.journalCode
          ),
        )}
        {item(t('entries.detail.reference'), <SafeText text={entry.documentReference} />)}
        {item(
          t('entries.detail.documentDate'),
          entry.documentDate ? (
            <span className="num">{format.date(entry.documentDate)}</span>
          ) : (
            notSet
          ),
        )}
        {item(t('entries.detail.description'), <SafeText text={entry.description} />, true)}
        {canSeeEmail &&
          entry.createdByEmail !== null &&
          LOOKS_LIKE_EMAIL.test(entry.createdByEmail) &&
          item(t('entries.detail.createdBy'), <bdi>{entry.createdByEmail}</bdi>)}
        {item(
          t('entries.detail.createdAt'),
          <span className="num">{format.dateTime(entry.createdAt)}</span>,
        )}
      </dl>
    </section>
  );
}
