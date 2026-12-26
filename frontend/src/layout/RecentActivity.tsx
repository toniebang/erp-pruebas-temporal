import { History } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { SafeText } from '../components/SafeText';
import { useRecentDocuments } from '../data/recentDocuments';
import { entryPath } from '../entries/links';
import { purchaseInvoicePath } from '../purchases/links';
import { salesInvoicePath } from '../sales/links';
import { TopBarMenu } from './TopBarMenu';
import { TopBarOption } from './TopBarOption';

const paths = { entries: entryPath, purchases: purchaseInvoicePath, sales: salesInvoicePath };

export function RecentActivity() {
  const { t } = useTranslation();
  const { documents, clear } = useRecentDocuments();
  return (
    <TopBarMenu
      title={t('recent.title')}
      icon={<History size={22} aria-hidden="true" />}
      caption={
        <>
          {t('recent.first')}
          <strong>{t('recent.second')}</strong>
        </>
      }
      action={documents.length > 0 ? { label: t('recent.clear'), onClick: clear } : undefined}
    >
      {(close) => (
        <>
          {documents.length === 0 && <p>{t('recent.empty')}</p>}
          {documents.map(({ kind, id, number }) => (
            <TopBarOption
              key={kind + id}
              to={paths[kind](id)}
              icon={kind}
              text={t(`recent.${kind}`)}
              title={<SafeText text={number ?? t('recent.draft', { id })} />}
              onClick={close}
            />
          ))}
        </>
      )}
    </TopBarMenu>
  );
}
