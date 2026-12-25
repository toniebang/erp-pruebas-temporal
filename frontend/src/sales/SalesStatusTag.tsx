import { useTranslation } from 'react-i18next';
import type { SalesStatus } from '../api/salesInvoiceContract';
import { Tag } from '../components/Tag';

/** Estado de una factura de venta: «Borrador» o «Emitida» (el texto da el significado). */
export function SalesStatusTag({ status }: { status: SalesStatus }) {
  const { t } = useTranslation();
  return (
    <Tag tone={status === 'issued' ? 'positive' : 'pending'}>{t(`sales.status.${status}`)}</Tag>
  );
}
