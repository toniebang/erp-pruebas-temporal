import { useTranslation } from 'react-i18next';
import type { SalesInvoiceDetail, SalesWarning } from '../api/salesInvoiceContract';
import { Notice } from '../components/Notice';
import { SafeText } from '../components/SafeText';
import { useFormat } from '../format/useFormat';
import { stripControlChars } from '../format/unicodeText';
import { serverMessage } from '../i18n/serverMessages';
import styles from './Sales.module.css';

/**
 * Avisos que devuelve el servidor al guardar o al emitir (`warnings` y `warning_codes`).
 * No bloquean nada: van en tono neutro, nunca en rojo. Un código conocido se explica en
 * el idioma de la interfaz con los datos de la factura; uno desconocido, o uno cuyo dato
 * falta, muestra el texto del servidor.
 */
export function SalesWarnings({
  title,
  warnings,
  invoice,
}: {
  title: string;
  warnings: readonly SalesWarning[];
  invoice: SalesInvoiceDetail;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  if (warnings.length === 0) return null;
  const text = (warning: SalesWarning) => {
    switch (warning.code) {
      case 'vat_not_included':
        return t('sales.warnings.vat_not_included');
      case 'draft_due_date_past':
        if (invoice.dueDate === null) break;
        return t('sales.warnings.draft_due_date_past', { due: format.date(invoice.dueDate) });
      case 'missing_customer_tax_id':
        return t('sales.warnings.missing_customer_tax_id', {
          name: stripControlChars(invoice.customerName),
        });
      case 'delivery_date_missing':
        return t('sales.warnings.delivery_date_missing');
      case 'late_invoice': {
        const notice = invoice.deliveryNotice;
        if (
          notice?.code !== 'late_invoice' ||
          notice.days === null ||
          invoice.deliveryDate === null
        ) {
          break;
        }
        return t('sales.warnings.late_invoice', {
          delivery: format.date(invoice.deliveryDate),
          days: notice.days,
          maxDays: notice.maxDays,
        });
      }
      case null:
        break;
    }
    return <SafeText text={serverMessage(warning.message)} />;
  };
  return (
    <Notice>
      <p className={styles.warningsTitle}>{title}</p>
      <ul className={styles.warnings}>
        {warnings.map((warning, index) => (
          <li key={`${String(index)}-${warning.code ?? warning.message}`}>{text(warning)}</li>
        ))}
      </ul>
    </Notice>
  );
}
