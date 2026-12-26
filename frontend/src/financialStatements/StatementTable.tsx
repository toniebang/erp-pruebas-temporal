import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import type {
  FinancialStatements,
  StatementAccount,
  StatementAmounts,
  StatementLine,
} from '../api/financialStatements';
import { Icon } from '../components/Icon';
import { Notice } from '../components/Notice';
import { SafeText } from '../components/SafeText';
import { Table, type TableColumn } from '../components/Table';
import { isZeroAmount } from '../format/decimalText';
import { useFormat } from '../format/useFormat';
import { ledgerPath } from './links';
import styles from './FinancialStatements.module.css';

interface Row {
  key: string;
  line: StatementLine;
  /** Cuenta de una línea abierta; sin ella, la fila es la propia línea. */
  account?: StatementAccount;
}

const FIELDS = ['gross', 'depreciation', 'amount', 'previous'] as const;

function isEmpty(amounts: StatementAmounts): boolean {
  return FIELDS.every((field) => isZeroAmount(amounts[field] ?? '0'));
}

export interface StatementTableProps {
  report: FinancialStatements;
  name: string;
  lines: readonly StatementLine[];
  /** El activo lleva además bruto y amortización. */
  asset?: boolean;
  showZero: boolean;
  open: ReadonlySet<string>;
  onToggle: (ref: string) => void;
}

/** Un estado con las líneas oficiales. Cada línea se abre para ver sus cuentas. */
export function StatementTable({
  report,
  name,
  lines,
  asset = false,
  showZero,
  open,
  onToggle,
}: StatementTableProps) {
  const { t } = useTranslation();
  const format = useFormat();
  if (!showZero && lines.every(isEmpty)) return <Notice>{t('statements.empty')}</Notice>;

  // Las líneas sin importe se pueden suprimir (SYSCOHADA, p. 967); las sumas, no.
  const isSum = (line: StatementLine) => line.kind === 'total' || line.kind === 'grand_total';
  const rows = lines
    .filter((line) => showZero || isSum(line) || !isEmpty(line))
    .flatMap<Row>((line) => [
      { key: line.ref, line },
      ...(open.has(line.ref)
        ? line.accounts.map((account) => ({ key: `${line.ref}-${account.id}`, line, account }))
        : []),
    ]);
  // Los flujos no se abren por cuentas: sin flechas, el texto empieza con el encabezado.
  const expandable = lines.some((line) => line.accounts.length > 0);
  const cell = (row: Row, field: (typeof FIELDS)[number]) => {
    const value = (row.account ?? row.line)[field];
    if (value === null || (isZeroAmount(value) && !isSum(row.line))) return '';
    return format.amount(value, { currency: report.currency });
  };
  const amountColumn = (key: (typeof FIELDS)[number], header: string): TableColumn<Row> => ({
    key,
    header,
    numeric: true,
    render: (row) => cell(row, key),
  });

  const columns: TableColumn<Row>[] = [
    {
      key: 'ref',
      header: t('statements.ref'),
      render: (row) => !row.account && <span className={`num ${styles.ref}`}>{row.line.ref}</span>,
    },
    {
      key: 'line',
      header: name,
      render: (row) =>
        row.account ? (
          <Link className={styles.account} to={ledgerPath(row.account.code, report.period)}>
            <span className="num">{row.account.code}</span> <SafeText text={row.account.name} />
          </Link>
        ) : !expandable ? (
          row.line.label
        ) : (
          <LineName line={row.line} open={open.has(row.line.ref)} onToggle={onToggle} />
        ),
    },
    ...(asset
      ? [
          amountColumn('gross', t('statements.gross')),
          amountColumn('depreciation', t('statements.depreciation')),
        ]
      : []),
    amountColumn('amount', format.date(report.year.dateTo)),
    ...(report.previousYear
      ? [amountColumn('previous', format.date(report.previousYear.dateTo))]
      : []),
  ];
  return (
    <div className={styles.statement}>
      <Table
        caption={t('statements.caption', {
          name,
          date: format.date(report.year.dateTo),
          currency: report.currency,
        })}
        hideCaption
        columns={columns}
        rows={rows}
        rowKey={(row) => row.key}
        rowClassName={(row) => (row.account ? styles.accountRow : styles[row.line.kind])}
      />
    </div>
  );
}

/** Nombre de una línea, con la flecha que enseña sus cuentas si las tiene. */
export function LineName({
  line,
  open,
  onToggle,
}: {
  line: { ref: string; label: string; accounts: readonly unknown[] };
  open: boolean;
  onToggle: (ref: string) => void;
}) {
  const { t } = useTranslation();
  if (line.accounts.length === 0) return <span className={styles.plain}>{line.label}</span>;
  return (
    <button
      type="button"
      className={styles.toggle}
      aria-expanded={open}
      aria-label={t('statements.accounts', { name: line.label })}
      onClick={() => onToggle(line.ref)}
    >
      <Icon name="chevronRight" size={16} />
      {line.label}
    </button>
  );
}
