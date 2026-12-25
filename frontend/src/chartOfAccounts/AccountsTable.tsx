import { memo } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import type { Account, Role } from '../api/contract';
import { Button } from '../components/Button';
import { Icon } from '../components/Icon';
import { Table, type TableColumn } from '../components/Table';
import { LedgerStatus } from '../components/LedgerStatus';
import { can } from '../company/permissions';
import { type ChartRow, MAX_INDENT_DEPTH, postingState } from './chart';
import styles from './ChartOfAccounts.module.css';

export interface AccountsTableProps {
  rows: readonly ChartRow[];
  role: Role;
  onEdit: (account: Account) => void;
  onToggleActive: (account: Account) => void;
  /** Plan plegable: qué ramas están abiertas y cómo abrirlas. Sin él, la lista es plana. */
  folding?: {
    isOpen: (row: ChartRow) => boolean;
    onToggle: (row: ChartRow) => void;
  };
}

/**
 * Tabla del plan: código sangrado según la jerarquía y acciones según el rol. Con `memo`:
 * al escribir en el buscador no se repinta hasta que cambian las filas.
 */
export const AccountsTable = memo(function AccountsTable({
  rows,
  role,
  onEdit,
  onToggleActive,
  folding,
}: AccountsTableProps) {
  const { t } = useTranslation();
  const canEdit =
    can(role, 'renameAccount') || can(role, 'setAccountPosting') || can(role, 'setAccountParty');
  const canToggle = can(role, 'setAccountActive');

  const columns: TableColumn<ChartRow>[] = [
    {
      key: 'code',
      header: t('chart.table.code'),
      render: (row) => (
        <span className={`${styles.code} num`} data-depth={Math.min(row.depth, MAX_INDENT_DEPTH)}>
          {folding && <BranchToggle row={row} {...folding} />}
          <Link to={`/ledger?account_code=${row.account.code}`}>{row.account.code}</Link>
        </span>
      ),
    },
    {
      key: 'name',
      header: t('chart.table.name'),
      render: (row) => (
        <span className={row.depth === 0 ? styles.className : undefined}>{row.account.name}</span>
      ),
    },
    {
      key: 'class',
      header: t('chart.table.class'),
      render: (row) => <span className="num">{row.classAccount?.code ?? ''}</span>,
    },
    {
      key: 'posting',
      header: t('chart.table.posting'),
      render: (row) => t(`chart.posting.${postingState(row)}`),
    },
    {
      key: 'party',
      header: t('chart.table.party'),
      render: (row) => (row.account.requiresParty ? t('common.yes') : t('common.no')),
    },
    {
      key: 'status',
      header: t('chart.table.status'),
      render: (row) => (
        <LedgerStatus state={row.account.isActive ? 'active' : 'inactive'}>
          {row.account.isActive ? t('chart.status.active') : t('chart.status.inactive')}
        </LedgerStatus>
      ),
    },
  ];

  if (canEdit || canToggle) {
    columns.push({
      key: 'actions',
      header: t('chart.table.actions'),
      render: (row) => {
        const params = { code: row.account.code, name: row.account.name };
        return (
          <span className={styles.rowActions}>
            {canEdit && (role === 'admin' || !row.account.hasEntries) && (
              <Button
                className={styles.rowButton}
                aria-label={t('chart.actions.editLabel', params)}
                onClick={() => onEdit(row.account)}
              >
                {t('chart.actions.edit')}
              </Button>
            )}
            {canToggle && (
              <Button
                className={styles.rowButton}
                aria-label={
                  row.account.isActive
                    ? t('chart.actions.deactivateLabel', params)
                    : t('chart.actions.activateLabel', params)
                }
                onClick={() => onToggleActive(row.account)}
              >
                {row.account.isActive ? t('chart.actions.deactivate') : t('chart.actions.activate')}
              </Button>
            )}
          </span>
        );
      },
    });
  }

  return (
    <Table
      caption={t('chart.table.caption')}
      hideCaption
      columns={columns}
      rows={rows}
      rowKey={(row) => row.account.id}
    />
  );
});

/** Flecha que abre o cierra las subcuentas. Las cuentas sin subcuentas dejan el hueco. */
function BranchToggle({
  row,
  isOpen,
  onToggle,
}: { row: ChartRow } & NonNullable<AccountsTableProps['folding']>) {
  const { t } = useTranslation();
  if (!row.hasChildren) return <span className={styles.branchGap} />;
  const open = isOpen(row);
  const { code, name } = row.account;
  return (
    <button
      type="button"
      className={styles.branch}
      aria-expanded={open}
      aria-label={t('chart.actions.branch', { code, name })}
      onClick={() => onToggle(row)}
    >
      <Icon name="chevronRight" size={16} />
    </button>
  );
}
