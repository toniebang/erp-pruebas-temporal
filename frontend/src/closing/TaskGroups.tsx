import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import type { FiscalYear } from '../api/contract';
import { useCompany } from '../company/useCompany';
import { Button } from '../components/Button';
import { stripControlChars } from '../format/unicodeText';
import { useFormat } from '../format/useFormat';
import { purchaseInvoicePath } from '../purchases/links';
import { salesInvoicePath } from '../sales/links';
import type { Selection, Status, Task } from './closeStatus';
import styles from './Closing.module.css';

const groups = [
  { title: 'billing', keys: ['sales', 'purchases'] },
  { title: 'calendar', keys: ['periods'] },
  { title: 'checks', keys: ['issued', 'received', 'parties', 'chronology'] },
  { title: 'review', keys: ['depreciation', 'accruals', 'closingEntries', 'statements'] },
] as const;

interface Props {
  year: FiscalYear;
  onClose: (() => void) | undefined;
  select: (selection: Selection) => void;
}

export function TaskGroups({ data, ...props }: Props & { data: Status }) {
  const { t } = useTranslation();
  if (props.onClose && data.pending === 0) return <p>{t('closing.clear')}</p>;
  return (
    <div className={styles.groups}>
      {groups.map((group) => {
        const rows = data.tasks.filter(
          (task) =>
            group.keys.some((k) => k === task.key) && (!props.onClose || task.status === 'pending'),
        );
        if (!rows.length) return null;
        return (
          <section className={styles.card} key={group.title}>
            <h3>{t(`closing.${group.title}`)}</h3>
            {group.title === 'review' && <p>{t('closing.note')}</p>}
            <ul>
              {rows.map((task) => (
                <TaskRow key={task.key} task={task} {...props} />
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}

function TaskRow({ task, year, onClose, select }: Props & { task: Task }) {
  const { t } = useTranslation();
  const format = useFormat();
  const company = useCompany();
  const dates = new URLSearchParams({
    date_from: year.startDate,
    date_to: year.endDate,
  }).toString();
  const { key, status, count, items, page, pages } = task;
  const title = t(`closing.${key}`);
  const destination =
    key === 'periods'
      ? '/periods?year=' + encodeURIComponent(year.id)
      : key === 'received'
        ? '/purchase-invoices?tab=book&' + dates
        : key === 'issued'
          ? '/ledger?account_code=41&' + dates
          : key === 'statements'
            ? '/financial-statements?fiscal_year=' + encodeURIComponent(year.id)
            : null;
  return (
    <li className={styles.row}>
      <div className={styles.head}>
        {destination && status !== 'done' ? (
          <Link to={destination} onClick={onClose}>
            {title} →
          </Link>
        ) : (
          <span>{title}</span>
        )}
        <span className={styles.pill} data-status={status}>
          {status === 'done' && '✓ '}
          {t(`closing.${status}`)}
          {count > 0 && task.difference === undefined && ' · ' + String(count)}
        </span>
      </div>
      {status === 'pending' && (
        <>
          {task.available !== undefined && (
            <small>{t('closing.elapsed', { value: task.available })}</small>
          )}
          {task.difference !== undefined && (
            <small>
              {t('closing.difference', {
                amount: format.amount(task.difference) + ' ' + company.currency,
              })}
            </small>
          )}
          {items.length > 0 && (
            <div className={styles.links}>
              {items.map(({ id, label }) => {
                const path =
                  key === 'parties'
                    ? '/ledger?account_code=' + encodeURIComponent(label) + '&' + dates
                    : key === 'sales'
                      ? salesInvoicePath(id)
                      : purchaseInvoicePath(id);
                return (
                  <Link key={id} to={path} onClick={onClose}>
                    {(key === 'sales' || key === 'purchases') && t('closing.draft', { id }) + ' · '}
                    <bdi>{stripControlChars(label)}</bdi> →
                  </Link>
                );
              })}
            </div>
          )}
          {pages > 1 && (
            <div className={styles.paging}>
              <Button
                aria-label={t('closing.before')}
                disabled={page === 1}
                onClick={() => select({ task: key, page: page - 1 })}
              >
                ←
              </Button>
              {page} / {pages}
              <Button
                aria-label={t('closing.after')}
                disabled={page === pages}
                onClick={() => select({ task: key, page: page + 1 })}
              >
                →
              </Button>
            </div>
          )}
        </>
      )}
    </li>
  );
}
