import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { Attachment } from '../api/attachments';
import {
  downloadAttachment,
  listAttachments,
  MAX_FILES,
  removeAttachment,
  uploadAttachment,
} from '../api/purchaseAttachments';
import { useServices } from '../app/servicesContext';
import { Attachments } from '../components/Attachments';
import { QueryBoundary } from '../components/QueryBoundary';
import { queryKeys } from '../data/queryKeys';
import styles from './PurchaseAttachments.module.css';

type Props = { companyId: string; invoiceId: string };

export function PurchaseAttachments({ companyId, invoiceId }: Props) {
  const { t } = useTranslation(undefined, { keyPrefix: 'purchases.attachments' });
  const [open, setOpen] = useState(false);
  const { client } = useServices();
  const queryClient = useQueryClient();
  const queryKey = [...queryKeys.purchaseInvoice(companyId, invoiceId), 'attachments'];
  const query = useQuery({
    queryKey,
    enabled: open,
    gcTime: 0,
    staleTime: 0,
    queryFn: ({ signal }) => listAttachments(client, invoiceId, signal),
  });
  return (
    <details className={styles.panel} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        {t('title')} {query.data && <span>{t('count', { count: query.data.length })}</span>}
      </summary>
      {open && (
        <QueryBoundary query={query} loadingText={t('loading')} errorTitle={t('loadError')}>
          {(files) => (
            <div className={styles.body}>
              <Attachments
                companyId={companyId}
                files={files}
                max={MAX_FILES}
                uploads={[
                  { label: t('add'), send: (file) => uploadAttachment(client, invoiceId, file) },
                ]}
                download={(file) => downloadAttachment(client, invoiceId, file)}
                remove={(file) => removeAttachment(client, invoiceId, file)}
                onChange={(update) =>
                  queryClient.setQueryData<Attachment[]>(queryKey, (list) => list && update(list))
                }
                refresh={() => void queryClient.invalidateQueries({ queryKey })}
                texts={{
                  hint: t('hint'),
                  empty: t('empty'),
                  limit: t('limit'),
                  confirm: t('confirm'),
                  removed: t('removed'),
                }}
              />
            </div>
          )}
        </QueryBoundary>
      )}
    </details>
  );
}
