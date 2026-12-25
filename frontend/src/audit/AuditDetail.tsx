import { useTranslation } from 'react-i18next';
import type { AuditRecord } from '../api/audit';
import { SidePanel } from '../components/SidePanel';
import { Tag } from '../components/Tag';
import { useFormat } from '../format/useFormat';
import styles from './Audit.module.css';
import { type FieldValue, splitChanges } from './auditChanges';
import { useAuditText } from './useAuditText';

/** Un registro de la auditoría: quién, cuándo y cada campo antes y ahora. */
export function AuditDetail({ record, onClose }: { record: AuditRecord; onClose: () => void }) {
  const { t } = useTranslation();
  const format = useFormat();
  const text = useAuditText();
  const { changed, data, technical } = splitChanges(record, text.known);
  const reference = text.reference(record);

  const value = (key: string, content: unknown) => {
    const lines = text.lines(key, content, record.names);
    if (lines.length === 1) return <bdi>{lines[0]}</bdi>;
    return (
      <ol className={styles.lines}>
        {lines.map((line, index) => (
          <li key={index}>
            <bdi>{line}</bdi>
          </li>
        ))}
      </ol>
    );
  };
  const list = (items: readonly FieldValue[]) => (
    <dl className={styles.data}>
      {items.map((item) => (
        <div key={item.key}>
          <dt>{text.field(item.key)}</dt>
          <dd>{value(item.key, item.value)}</dd>
        </div>
      ))}
    </dl>
  );

  return (
    <SidePanel
      title={
        <>
          {text.kind(record)}
          {reference && (
            <>
              {' '}
              <bdi className={styles.titleReference}>{reference}</bdi>
            </>
          )}
        </>
      }
      meta={
        <>
          <Tag>{text.action(record)}</Tag>
          <time dateTime={record.createdAt}>{format.dateTime(record.createdAt)}</time>
        </>
      }
      closeLabel={t('audit.close')}
      onClose={onClose}
    >
      <dl className={styles.data}>
        <div>
          <dt>{t('audit.author')}</dt>
          <dd>
            <bdi>{text.person(record)}</bdi>
            {record.user?.email && record.user.fullName.trim() !== '' && (
              <small>{record.user.email}</small>
            )}
            {!record.user && <small>{t('audit.systemHint')}</small>}
          </dd>
        </div>
      </dl>
      {changed.length > 0 && (
        <section className={styles.block} aria-labelledby="audit-changed">
          <h3 id="audit-changed">{t('audit.changed')}</h3>
          <table className={styles.compare}>
            <thead>
              <tr>
                <th scope="col">{t('audit.field')}</th>
                <th scope="col">{t('audit.before')}</th>
                <th scope="col">{t('audit.after')}</th>
              </tr>
            </thead>
            <tbody>
              {changed.map((item) => (
                <tr key={item.key}>
                  <th scope="row">{text.field(item.key)}</th>
                  <td data-label={t('audit.before')}>{value(item.key, item.before)}</td>
                  <td data-label={t('audit.after')}>{value(item.key, item.after)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      {data.length > 0 && (
        <section className={styles.block} aria-labelledby="audit-data">
          <h3 id="audit-data">{t('audit.data')}</h3>
          {list(data)}
        </section>
      )}
      {changed.length === 0 && data.length === 0 && (
        <p className={styles.note}>{t('audit.noDetail')}</p>
      )}
      <details className={styles.technical}>
        <summary>{t('audit.technical')}</summary>
        {list([
          { key: 'record', value: record.id },
          { key: 'object', value: `${record.objectType} ${record.objectId}` },
          ...technical,
        ])}
      </details>
    </SidePanel>
  );
}
