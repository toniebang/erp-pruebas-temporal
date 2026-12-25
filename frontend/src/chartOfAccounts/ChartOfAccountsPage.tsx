import { type ReactNode, useCallback, useDeferredValue, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { Account, CompanyMembership } from '../api/contract';
import { Notice } from '../components/Notice';
import { ListBar } from '../components/ListBar';
import { ListSearch } from '../components/ListSearch';
import { AddButton } from '../components/AddButton';
import { Button } from '../components/Button';
import { ListHeader } from '../components/PageHeader';
import { QueryBoundary } from '../components/QueryBoundary';
import { SelectField } from '../components/SelectField';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { useAccounts, useChartCompletion } from '../data/accountingQueries';
import { asLanguage } from '../i18n/languages';
import { AccountActiveDialog } from './AccountActiveDialog';
import { type AccountFormValues, EMPTY_ACCOUNT_FORM } from './accountForm';
import { AccountsTable } from './AccountsTable';
import {
  type ActiveFilter,
  type BranchState,
  buildChartRows,
  type ChartRow,
  FOLD_FROM,
  isBranchOpen,
  matchesActiveFilter,
  matchesSearch,
  openBranchesTo,
  visibleTree,
} from './chart';
import styles from './ChartOfAccounts.module.css';
import { CompleteChartDialog } from './CompleteChartDialog';
import { CreateAccountDialog } from './CreateAccountDialog';
import { EditAccountDialog } from './EditAccountDialog';
import { EmptyChart } from './EmptyChart';
import { LoadTemplateDialog } from './LoadTemplateDialog';

/** Pantalla «Plan de cuentas» de la empresa de la sesión. */
export function ChartOfAccountsPage() {
  const company = useCompany();
  // `key`: si la sesión pasa a otra empresa (otro usuario en la misma pestaña), se
  // descarta todo el estado de la pantalla: nada de una empresa se ve en otra.
  return <ChartOfAccounts key={company.id} company={company} />;
}

type OpenDialog =
  | { kind: 'create' }
  | { kind: 'edit'; account: Account }
  | { kind: 'active'; account: Account }
  | { kind: 'template' }
  | { kind: 'complete' }
  | null;

function ChartOfAccounts({ company }: { company: CompanyMembership }) {
  const { t, i18n } = useTranslation();
  const query = useAccounts(company.id);
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<ActiveFilter>('all');
  const [dialog, setDialog] = useState<OpenDialog>(null);
  const [draft, setDraft] = useState<AccountFormValues>(EMPTY_ACCOUNT_FORM);
  const [message, setMessage] = useState<string | null>(null);
  const [branches, setBranches] = useState<BranchState>(new Map());
  const canCreate = can(company.role, 'createAccount');
  const accounts = query.data;
  const hasAccounts = accounts !== undefined && accounts.length > 0;

  const completion = useChartCompletion(
    company.id,
    asLanguage(i18n.language),
    hasAccounts && can(company.role, 'loadChartTemplate'),
  ).data;

  const openCreate = () => {
    setMessage(null);
    setDialog({ kind: 'create' });
  };
  const close = () => setDialog(null);
  // Estables: la tabla (memo) no se repinta mientras se escribe en el buscador.
  const openEdit = useCallback((account: Account) => {
    setMessage(null);
    setDialog({ kind: 'edit', account });
  }, []);
  const openActive = useCallback((account: Account) => {
    setMessage(null);
    setDialog({ kind: 'active', account });
  }, []);

  return (
    <section className={styles.page}>
      <ListHeader title={t('chart.title')} intro={t('chart.intro')} />
      {message && <Notice variant="success">{message}</Notice>}
      <QueryBoundary
        query={query}
        loadingText={t('chart.loading')}
        errorTitle={t('chart.loadError')}
      >
        {(data) =>
          data.length === 0 ? (
            <EmptyChart
              role={company.role}
              onLoadTemplate={() => {
                setMessage(null);
                setDialog({ kind: 'template' });
              }}
              onCreate={openCreate}
            />
          ) : (
            <ChartList
              accounts={data}
              actions={
                canCreate && hasAccounts ? (
                  <>
                    {completion && completion.missing > 0 && (
                      <Button
                        onClick={() => {
                          setMessage(null);
                          setDialog({ kind: 'complete' });
                        }}
                      >
                        {t('chart.complete.open')}
                      </Button>
                    )}
                    <AddButton label={t('chart.create')} onClick={openCreate} />
                  </>
                ) : undefined
              }
              role={company.role}
              search={search}
              onSearch={setSearch}
              filter={filter}
              onFilter={setFilter}
              branches={branches}
              onBranches={setBranches}
              onEdit={openEdit}
              onToggleActive={openActive}
            />
          )
        }
      </QueryBoundary>

      {dialog?.kind === 'create' && (
        <CreateAccountDialog
          companyId={company.id}
          role={company.role}
          accounts={accounts ?? []}
          values={draft}
          onChange={setDraft}
          onClose={close}
          onCreated={(account) => {
            setDraft(EMPTY_ACCOUNT_FORM);
            setBranches((current) => openBranchesTo(accounts ?? [], account.code, current));
            setDialog(null);
            setMessage(t('chart.createDialog.done', { code: account.code }));
          }}
        />
      )}
      {dialog?.kind === 'edit' && (
        <EditAccountDialog
          companyId={company.id}
          role={company.role}
          account={dialog.account}
          onClose={close}
          onSaved={(account) => {
            setDialog(null);
            setMessage(t('chart.editDialog.done', { code: account.code }));
          }}
        />
      )}
      {dialog?.kind === 'active' && (
        <AccountActiveDialog
          companyId={company.id}
          account={dialog.account}
          onClose={close}
          onDone={(account, active) => {
            setDialog(null);
            setMessage(
              active
                ? t('chart.activeDialog.activated', { code: account.code })
                : t('chart.activeDialog.deactivated', { code: account.code }),
            );
          }}
        />
      )}
      {dialog?.kind === 'template' && (
        <LoadTemplateDialog
          companyId={company.id}
          onClose={close}
          onLoaded={(count) => {
            setDialog(null);
            setMessage(t('chart.template.done', { count }));
          }}
        />
      )}
      {dialog?.kind === 'complete' && completion && (
        <CompleteChartDialog
          companyId={company.id}
          completion={completion}
          onClose={close}
          onDone={(count) => {
            setDialog(null);
            setMessage(t('chart.complete.done', { count }));
          }}
        />
      )}
    </section>
  );
}

interface ChartListProps {
  actions: ReactNode;
  accounts: readonly Account[];
  role: CompanyMembership['role'];
  search: string;
  onSearch: (value: string) => void;
  filter: ActiveFilter;
  onFilter: (value: ActiveFilter) => void;
  branches: BranchState;
  onBranches: (value: BranchState) => void;
  onEdit: (account: Account) => void;
  onToggleActive: (account: Account) => void;
}

/** Filas de una búsqueda que se pintan de una vez; el resto, con «Ver más». */
const MATCHES_STEP = 100;

const FILTERS: readonly ActiveFilter[] = ['all', 'active', 'inactive'];

function isActiveFilter(value: string): value is ActiveFilter {
  return (FILTERS as readonly string[]).includes(value);
}

/**
 * Búsqueda, filtro de estado, recuento y tabla. Un plan largo se ve plegado por ramas; al
 * buscar o filtrar, se listan todas las cuentas que coinciden.
 */
function ChartList({
  accounts,
  actions,
  role,
  search,
  onSearch,
  filter,
  onFilter,
  branches,
  onBranches,
  onEdit,
  onToggleActive,
}: ChartListProps) {
  const { t } = useTranslation();
  const rows = useMemo(() => buildChartRows(accounts), [accounts]);
  // Con más de mil cuentas, pintar la tabla no debe frenar lo que se escribe.
  const query = useDeferredValue(search);
  const folded = rows.length > FOLD_FROM && query.trim() === '' && filter === 'all';
  const visible = useMemo(
    () =>
      folded
        ? visibleTree(rows, branches)
        : rows.filter(
            (row) => matchesActiveFilter(row.account, filter) && matchesSearch(row.account, query),
          ),
    [rows, filter, query, folded, branches],
  );
  // «Ver más» vale para esta búsqueda; al cambiarla se empieza otra vez por el principio.
  const [more, setMore] = useState({ key: '', limit: MATCHES_STEP });
  const key = `${filter}:${query}`;
  const limit = more.key === key ? more.limit : MATCHES_STEP;
  const shown = useMemo(
    () => (folded ? visible : visible.slice(0, limit)),
    [folded, visible, limit],
  );
  const folding = useMemo(
    () => ({
      isOpen: (row: ChartRow) => isBranchOpen(row, branches),
      onToggle: (row: ChartRow) =>
        onBranches(new Map(branches).set(row.account.id, !isBranchOpen(row, branches))),
    }),
    [branches, onBranches],
  );

  return (
    <>
      <ListBar
        search={
          <ListSearch
            label={t('chart.search.label')}
            value={search}
            onChange={(event) => onSearch(event.target.value)}
          />
        }

        status={t('chart.count', { count: rows.length, shown: shown.length })}
        actions={actions}
      >
        <SelectField
          label={t('chart.filter.label')}
          value={filter}
          onChange={(event) => {
            if (isActiveFilter(event.target.value)) onFilter(event.target.value);
          }}
          options={FILTERS.map((value) => ({ value, label: t(`chart.filter.${value}`) }))}
        />
      </ListBar>
      {visible.length === 0 ? (
        <Notice>{t('chart.noResults')}</Notice>
      ) : (
        <>
          <AccountsTable
            rows={shown}
            role={role}
            onEdit={onEdit}
            onToggleActive={onToggleActive}
            {...(folded ? { folding } : {})}
          />
          {shown.length < visible.length && (
            <Button
              className={styles.more}
              onClick={() => setMore({ key, limit: limit + MATCHES_STEP })}
            >
              {t('chart.more', { count: visible.length - shown.length })}
            </Button>
          )}
        </>
      )}
    </>
  );
}
