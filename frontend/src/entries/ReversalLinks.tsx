import { useTranslation } from 'react-i18next';
import { LedgerStatus } from '../components/LedgerStatus';
import { Link } from 'react-router';
import type { EntrySummary } from '../api/entryContract';
import { entryPath } from './links';
import styles from './Entries.module.css';

/** «Reversión de X» (o «Corrección (storno) de X») y «Revertido por Y», con enlace a cada asiento. */
export function ReversalLinks({
  entry,
}: {
  entry: Pick<
    EntrySummary,
    'reversalOfId' | 'reversalOfNumber' | 'reversedById' | 'reversedByNumber' | 'storno' | 'partial'
  >;
}) {
  const { t } = useTranslation();
  return (
    <>
      {entry.reversalOfId && entry.reversalOfNumber && (
        <Link to={entryPath(entry.reversalOfId)} className={styles.reversalLink}>
          <LedgerStatus state="reversal">
            {t(
              entry.partial
                ? 'storno.of'
                : entry.storno
                  ? 'entries.stornoOf'
                  : 'entries.reversalOf',
              {
                number: entry.reversalOfNumber,
              },
            )}
          </LedgerStatus>
        </Link>
      )}
      {entry.reversedById && entry.reversedByNumber && (
        <Link to={entryPath(entry.reversedById)} className={styles.reversalLink}>
          <LedgerStatus state="reversal">
            {t('entries.reversedBy', { number: entry.reversedByNumber })}
          </LedgerStatus>
        </Link>
      )}
    </>
  );
}
