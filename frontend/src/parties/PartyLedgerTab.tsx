import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { ReportPeriod } from '../api/contract';
import { Pager } from '../components/Pager';
import { QueryBoundary } from '../components/QueryBoundary';
import { usePartyLedger } from '../data/partyQueries';
import { LedgerTable } from '../journalReports/LedgerTable';

export interface PartyLedgerTabProps {
  companyId: string;
  partyId: string;
  partyName: string;
  period: ReportPeriod;
}

/**
 * Mayor del tercero (Grand-livre des tiers): sus movimientos en todas las cuentas del
 * periodo, con el saldo acumulado que calcula el servidor. Los totales son del periodo
 * entero (todas las páginas), también del servidor.
 */
export function PartyLedgerTab({ companyId, partyId, partyName, period }: PartyLedgerTabProps) {
  const { t } = useTranslation();
  const [page, setPage] = useState(1);
  const query = usePartyLedger(companyId, partyId, { ...period, page });
  return (
    <QueryBoundary
      query={query}
      loadingText={t('parties.ledger.loading')}
      errorTitle={t('parties.ledger.loadError')}
    >
      {(ledger) => (
        <>
          <LedgerTable ledger={ledger} name={partyName} />
          <Pager
            label={t('parties.ledger.pager')}
            page={ledger.page.page}
            pages={ledger.page.numPages}
            busy={query.isPlaceholderData}
            onPage={setPage}
          />
        </>
      )}
    </QueryBoundary>
  );
}
