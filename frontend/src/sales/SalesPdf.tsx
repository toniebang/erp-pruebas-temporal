import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import { isApiError } from '../api/errors';
import type { SalesInvoiceDetail } from '../api/salesInvoiceContract';
import type { SalesInvoicePdf } from '../api/salesInvoices';
import { Button } from '../components/Button';
import { Icon } from '../components/Icon';
import { Notice } from '../components/Notice';
import { describeApiError } from '../data/apiErrorMessage';
import { useFormat } from '../format/useFormat';
import styles from './Sales.module.css';
import type { SalesPdfState } from './useSalesPdf';

/**
 * Pie del panel: idioma del documento y «Descargar PDF» (la acción principal, salvo en
 * un borrador que se puede emitir: entonces la principal es «Emitir factura»).
 */
export function SalesPdfActions({
  invoice,
  pdf,
  primary = true,
}: {
  invoice: SalesInvoiceDetail;
  pdf: SalesPdfState;
  primary?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div className={styles.pdfActions}>
      <p className={styles.pdfLanguage}>
        <Icon name="language" size={16} />
        {t('sales.pdf.language', { language: t(`sales.languages.${invoice.language}`) })}
      </p>
      <Button
        variant={primary ? 'primary' : 'secondary'}
        onClick={pdf.download}
        disabled={pdf.busy}
        aria-busy={pdf.busy}
      >
        <Icon
          name={pdf.busy ? 'loading' : 'download'}
          size={17}
          className={pdf.busy ? styles.spin : undefined}
        />
        {pdf.busy ? t('sales.pdf.busy') : t('sales.pdf.download')}
      </Button>
    </div>
  );
}

/**
 * Resultado de la descarga, al principio del contenido del panel: PDF descargado, datos
 * del cliente o del emisor que faltan en él (el PDF se descarga igual) o el error.
 */
export function SalesPdfNotices({
  invoice,
  pdf,
}: {
  invoice: SalesInvoiceDetail;
  pdf: SalesPdfState;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const { result, error, busy } = pdf;
  const list = (labels: string[], unknown: boolean) =>
    new Intl.ListFormat(format.locale, { type: 'conjunction' }).format([
      ...labels,
      ...(unknown ? [t('sales.pdf.otherFields')] : []),
    ]);
  const customerFields = (missing: SalesInvoicePdf['missingCustomer']) =>
    list(
      missing.codes.map((code) => t(`sales.pdf.customerFields.${code}`)),
      missing.unknown,
    );
  const issuerFields = (missing: SalesInvoicePdf['missingIssuer']) =>
    list(
      missing.codes.map((code) => t(`sales.pdf.issuerFields.${code}`)),
      missing.unknown,
    );
  const has = (missing: { codes: readonly string[]; unknown: boolean }) =>
    missing.codes.length > 0 || missing.unknown;
  return (
    <>
      <p role="status" className={result ? styles.pdfDone : 'visually-hidden'}>
        {busy && t('sales.pdf.busy')}
        {result && t('sales.pdf.done', { name: result.filename })}
      </p>
      {result && has(result.missingCustomer) && (
        <Notice variant="warning">
          {t(
            invoice.status === 'draft'
              ? 'sales.pdf.missingCustomerDraft'
              : 'sales.pdf.missingCustomerIssued',
            { fields: customerFields(result.missingCustomer) },
          )}
        </Notice>
      )}
      {result && has(result.missingIssuer) && (
        <Notice variant="warning">
          {t('sales.pdf.missingIssuer', { fields: issuerFields(result.missingIssuer) })}
        </Notice>
      )}
      {error !== null && <Notice variant="error">{pdfErrorMessage(error, t)}</Notice>}
    </>
  );
}

function pdfErrorMessage(error: unknown, t: TFunction): string {
  if (isApiError(error) && error.kind === 'rateLimited') return t('sales.pdf.rateLimited');
  return `${t('sales.pdf.error')} ${describeApiError(error, t).message}`;
}
