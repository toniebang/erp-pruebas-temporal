import { useTranslation } from 'react-i18next';
import type { GeneralLedger, TrialBalance } from '../api/accountReports';
import { KpiCard, KpiGroup, KpiSeal } from '../components/KpiCard';
import { absDecimal, compareDecimals, subtractDecimals } from '../format/decimalMath';
import { useFormat } from '../format/useFormat';

/**
 * Cifras del balance de comprobación, todas del servidor: cuentas con movimiento,
 * totales de saldos finales y el sello de cuadre. `report` es `undefined` mientras carga.
 */
export function BalanceKpis({ report }: { report: TrialBalance | undefined }) {
  const { t } = useTranslation();
  const format = useFormat();
  const amount = (value: string) =>
    report ? format.amount(value, { currency: report.currency }) : null;
  let seal: { text: string; tone: 'ok' | 'error' } | null = null;
  if (report) {
    const { periodDebit, periodCredit, closingDebit, closingCredit } = report.totals;
    const closingDiff = subtractDecimals(closingDebit, closingCredit);
    const periodDiff = subtractDecimals(periodDebit, periodCredit);
    const balanced =
      compareDecimals(closingDiff, '0') === 0 && compareDecimals(periodDiff, '0') === 0;
    // La diferencia que se enseña es la de los saldos finales; si esos cuadran y lo que
    // falla son los movimientos, la de los movimientos (nunca «Descuadre: 0»).
    const diff = compareDecimals(closingDiff, '0') !== 0 ? closingDiff : periodDiff;
    seal = balanced
      ? { text: t('reports.kpi.balanced'), tone: 'ok' }
      : {
          text: t('reports.kpi.unbalanced', {
            diff: format.amount(absDecimal(diff), {
              currency: report.currency,
              withCurrencyCode: true,
            }),
          }),
          tone: 'error',
        };
  }
  return (
    <KpiGroup label={t('reports.kpi.balanceSummary')} busy={!report}>
      <KpiCard
        label={t('reports.kpi.accounts')}
        value={report ? format.amount(String(report.accountsWithMovement)) : null}
      />
      <KpiCard
        label={t('reports.kpi.debitBalance')}
        value={report ? amount(report.totals.closingDebit) : null}
        unit={report?.currency}
      />
      <KpiCard
        label={t('reports.kpi.creditBalance')}
        value={report ? amount(report.totals.closingCredit) : null}
        unit={report?.currency}
      />
      <KpiSeal label={t('reports.kpi.check')} text={seal?.text ?? null} tone={seal?.tone ?? 'ok'} />
    </KpiGroup>
  );
}

/**
 * Cifras del mayor de una cuenta, de todo el periodo (no de la página): número de
 * líneas, Debe, Haber y saldo final con signo (positivo deudor, negativo acreedor).
 */
export function LedgerKpis({ ledger }: { ledger: GeneralLedger | undefined }) {
  const { t } = useTranslation();
  const format = useFormat();
  const amount = (value: string) =>
    ledger ? format.amount(value, { currency: ledger.currency }) : null;
  return (
    <KpiGroup label={t('reports.kpi.ledgerSummary')} busy={!ledger}>
      <KpiCard
        label={t('reports.kpi.entries')}
        value={ledger ? format.amount(String(ledger.page.count)) : null}
      />
      <KpiCard
        label={t('reports.kpi.debit')}
        value={ledger ? amount(ledger.totals.debit) : null}
        unit={ledger?.currency}
      />
      <KpiCard
        label={t('reports.kpi.credit')}
        value={ledger ? amount(ledger.totals.credit) : null}
        unit={ledger?.currency}
      />
      <KpiCard
        label={t('reports.kpi.closing')}
        value={ledger ? amount(ledger.closingBalance) : null}
        unit={ledger?.currency}
        accent
      />
    </KpiGroup>
  );
}
