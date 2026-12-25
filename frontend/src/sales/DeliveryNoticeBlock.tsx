import { useTranslation } from 'react-i18next';
import type { SalesInvoiceDetail } from '../api/salesInvoiceContract';
import { Notice } from '../components/Notice';
import { SafeText } from '../components/SafeText';
import { useFormat } from '../format/useFormat';

/**
 * Aviso de la fecha de entrega (P30; plazo POR VERIFICAR, pregunta 8.1 al contador): la
 * fecha falta o la factura llega más tarde del plazo. No bloquea nada, así que es un
 * aviso neutro (nunca en rojo). Un código que esta versión no conoce muestra el texto
 * del servidor.
 */
export function DeliveryNoticeBlock({ invoice }: { invoice: SalesInvoiceDetail }) {
  const { t } = useTranslation();
  const format = useFormat();
  const notice = invoice.deliveryNotice;
  if (notice === null) return null;
  let text;
  if (notice.code === 'delivery_date_missing') {
    text =
      invoice.status === 'draft'
        ? t('sales.delivery.missingDraft')
        : t('sales.delivery.missingIssued');
  } else if (notice.code === 'late_invoice' && invoice.deliveryDate !== null) {
    text = t('sales.delivery.late', {
      delivery: format.date(invoice.deliveryDate),
      days: notice.days ?? 0,
      maxDays: notice.maxDays,
    });
  } else {
    text = <SafeText text={notice.message} />;
  }
  return (
    <Notice>
      <strong>{t('sales.delivery.title')}</strong> {text}
    </Notice>
  );
}
