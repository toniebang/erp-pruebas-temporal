import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import {
  DECLARATION,
  type FinancialStatements,
  MANDATORY_NOTE,
  type NoteAccount,
  type NoteDeclaration,
  type NoteRow,
  type NoteStatus,
  type NoteText,
  type StatementNote,
} from '../api/financialStatements';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { Button } from '../components/Button';
import { Icon } from '../components/Icon';
import { IconButton } from '../components/IconButton';
import { SafeText } from '../components/SafeText';
import { Table, type TableColumn } from '../components/Table';
import { Tag } from '../components/Tag';
import { isZeroAmount } from '../format/decimalText';
import { useFormat } from '../format/useFormat';
import { ledgerPath } from './links';
import { declarationAction, pendingItems } from './declaration';
import { DeclarationDialog, type NoteDraft, NoteDialog } from './NoteDialogs';
import { LineName } from './StatementTable';
import styles from './FinancialStatements.module.css';

interface OpenProps {
  showZero: boolean;
  open: ReadonlySet<string>;
  onToggle: (ref: string) => void;
}

const TONES: Record<NoteStatus, 'neutral' | 'positive' | 'pending'> = {
  included: 'positive',
  text_only: 'positive',
  separate: 'pending',
  missing: 'pending',
  empty: 'neutral',
  unknown: 'neutral',
};

/** Notas anexas: la nota 2, las que se aplican con su comentario y la ficha R4. */
export function StatementNotes({ report, ...rest }: { report: FinancialStatements } & OpenProps) {
  const { t } = useTranslation();
  const { role } = useCompany();
  const [draft, setDraft] = useState<NoteDraft | null>(null);
  const [declaring, setDeclaring] = useState<Declaring | null>(null);
  const canWrite = can(role, 'writeNotes');
  const canDeclare = can(role, 'declareNotes');
  const shown = report.notes.filter(
    (note) =>
      note.code !== MANDATORY_NOTE && (note.status === 'included' || note.status === 'text_only'),
  );
  const pick = (note: StatementNote) =>
    setDraft({
      section: note.code,
      title: `${t('statements.notes.note', { code: note.code })} · ${note.label}`,
      saved: note.text,
      // Las sumas repiten lo que ya dicen sus líneas.
      notable: note.tables
        .flatMap((table) => table.rows)
        .filter((row) => row.notable && row.kind === 'line')
        .map((row) => row.label),
    });
  const mandatory = report.notes.find((note) => note.code === MANDATORY_NOTE);

  return (
    <div className={styles.notes}>
      <section className={styles.noteBlock} aria-labelledby="note-2">
        <h2 id="note-2">
          <span className="num">{t('statements.notes.note', { code: MANDATORY_NOTE })}</span> ·{' '}
          {mandatory?.label}
        </h2>
        <dl className={styles.parts}>
          {report.mandatory.map((part) => (
            <div key={part.section} className={styles.part}>
              <dt>{part.label}</dt>
              <dd>
                {part.section === DECLARATION ? (
                  <Declaration
                    saved={part}
                    state={report.declaration}
                    onChange={
                      canDeclare
                        ? () => setDeclaring({ saved: part, state: report.declaration })
                        : undefined
                    }
                  />
                ) : part.text ? (
                  <Written saved={part} />
                ) : (
                  <p className={styles.note}>{t('statements.notes.blank')}</p>
                )}
              </dd>
              {canWrite && part.section !== DECLARATION && (
                <IconButton
                  icon="edit"
                  label={t('statements.notes.edit', { name: part.label })}
                  onClick={() =>
                    setDraft({ section: part.section, title: part.label, saved: part, notable: [] })
                  }
                />
              )}
            </div>
          ))}
        </dl>
      </section>

      {report.previousYear && <p className={styles.note}>{t('statements.notes.legend')}</p>}
      {shown.map((note) => (
        <section key={note.code} className={styles.noteBlock} aria-labelledby={`note-${note.code}`}>
          <div className={styles.noteTitle}>
            <h2 id={`note-${note.code}`}>
              <span className="num">{t('statements.notes.note', { code: note.code })}</span> ·{' '}
              {note.label}
            </h2>
            {canWrite && (
              <IconButton
                icon="edit"
                label={t('statements.notes.comment', { code: note.code })}
                onClick={() => pick(note)}
              />
            )}
          </div>
          {note.tables.map((table, index) => (
            <NoteTable
              key={index}
              id={`${note.code}-${index}`}
              report={report}
              note={note}
              title={table.title}
              rows={table.rows}
              {...rest}
            />
          ))}
          {note.text.text && <Written saved={note.text} />}
        </section>
      ))}

      <Applicable notes={report.notes} onWrite={canWrite ? pick : undefined} />

      {draft && (
        <NoteDialog
          key={draft.section}
          fiscalYearId={report.year.id}
          draft={draft}
          close={() => setDraft(null)}
        />
      )}
      {declaring && (
        <DeclarationDialog
          fiscalYearId={report.year.id}
          {...declaring}
          pending={pendingItems(report)}
          close={() => setDeclaring(null)}
        />
      )}
    </div>
  );
}

/** Un texto guardado, con sus saltos de línea, y quién lo escribió. */
function Written({ saved }: { saved: NoteText }) {
  return (
    <div className={styles.written}>
      {saved.text.split('\n').map((line, index) => (
        <p key={index}>
          <SafeText text={line} />
        </p>
      ))}
      <Signature saved={saved} />
    </div>
  );
}

function Signature({ saved }: { saved: NoteText }) {
  const { t } = useTranslation();
  const format = useFormat();
  if (!saved.savedAt) return null;
  const date = format.dateTime(saved.savedAt);
  return (
    <p className={styles.note}>
      {saved.author ? (
        <>
          <SafeText text={saved.author} /> · {date}
        </>
      ) : (
        t('statements.notes.savedAt', { date })
      )}
    </p>
  );
}

interface Declaring {
  saved: NoteText;
  state: NoteDeclaration;
}

function Declaration({
  saved,
  state,
  onChange,
}: {
  saved: NoteText;
  state: NoteDeclaration;
  onChange?: (() => void) | undefined;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  // El sello se estampa al declarar; si ya estaba puesto al abrir la pantalla, no se mueve.
  const [stamping, setStamping] = useState(false);
  if (!state.valid && !stamping) setStamping(true);
  return (
    <div className={styles.declaration}>
      <div className={styles.written}>
        <p>
          {t(
            state.valid
              ? 'statements.notes.declared'
              : state.expired
                ? 'statements.notes.expired'
                : 'statements.notes.notDeclared',
          )}
        </p>
        {saved.declared && <Signature saved={saved} />}
        {onChange ? (
          <Button
            variant={state.valid ? 'secondary' : 'primary'}
            className={state.valid ? undefined : styles.stampButton}
            onClick={onChange}
          >
            {!state.valid && <Icon name="stamp" size={20} />}
            {t(declarationAction(state))}
          </Button>
        ) : (
          !state.valid && <p className={styles.note}>{t('statements.notes.onlyAdmin')}</p>
        )}
      </div>
      {/* Repite lo que ya dice el texto de al lado. */}
      {state.valid && saved.savedAt && (
        <p className={styles.seal} data-stamping={stamping} aria-hidden="true">
          <span>{t('statements.notes.seal')}</span>
          <span className="num">{format.instantDate(saved.savedAt)}</span>
        </p>
      )}
    </div>
  );
}

interface Row {
  key: string;
  row: NoteRow;
  /** Cuenta de una línea abierta; sin ella, la fila es la propia línea. */
  account?: NoteAccount;
}

function NoteTable({
  id,
  report,
  note,
  title,
  rows,
  showZero,
  open,
  onToggle,
}: {
  id: string;
  report: FinancialStatements;
  note: StatementNote;
  title: string;
  rows: readonly NoteRow[];
} & OpenProps) {
  const { t } = useTranslation();
  const format = useFormat();
  // Una línea a cero con cuentas (se compensan entre sí) se enseña igual.
  const used = (row: NoteRow) =>
    !isZeroAmount(row.amount) || !isZeroAmount(row.previous ?? '0') || row.accounts.length > 0;
  if (!showZero && !rows.some(used)) return null;

  const visible = rows.flatMap<Row>((row, index) => {
    if (!showZero && row.kind === 'line' && !used(row)) return [];
    const key = `${id}-${index}`;
    return [
      { key, row },
      ...(open.has(key)
        ? row.accounts.map((account) => ({ key: `${key}-${account.id}`, row, account }))
        : []),
    ];
  });
  const amount = (item: Row, value: string | null) =>
    value === null || (isZeroAmount(value) && item.row.kind === 'line')
      ? ''
      : format.amount(value, { currency: report.currency });
  const variation = ({ row, account }: Row) => {
    if (account) return '';
    if (row.variation === null) {
      if (!row.notable) return '';
    } else if (isZeroAmount(row.variation)) return '';
    const text =
      row.variation === null
        ? t('statements.notes.new')
        : note.percent
          ? `${format.amount(row.variation)}\u00a0%`
          : format.amount(row.variation, { currency: report.currency });
    return row.notable && row.kind === 'line' ? (
      <span className={styles.notable}>
        {text}
        <span className="visually-hidden"> ({t('statements.notes.notable')})</span>
      </span>
    ) : (
      text
    );
  };
  const name = title || t('statements.notes.concept');
  const columns: TableColumn<Row>[] = [
    {
      key: 'line',
      header: name,
      render: ({ key, row, account }) =>
        account ? (
          <Link className={styles.account} to={ledgerPath(account.code, report.period)}>
            <span className="num">{account.code}</span> <SafeText text={account.name} />
          </Link>
        ) : (
          <LineName
            line={{ ref: key, label: row.label, accounts: row.accounts }}
            open={open.has(key)}
            onToggle={onToggle}
          />
        ),
    },
    {
      key: 'amount',
      header: format.date(report.year.dateTo),
      numeric: true,
      render: (item) => amount(item, (item.account ?? item.row).amount),
    },
    ...(report.previousYear
      ? [
          {
            key: 'previous',
            header: format.date(report.previousYear.dateTo),
            numeric: true,
            render: (item: Row) => amount(item, (item.account ?? item.row).previous),
          },
          {
            key: 'variation',
            header: t('statements.notes.variation'),
            numeric: true,
            render: variation,
          },
        ]
      : []),
  ];
  return (
    <div className={styles.noteTable}>
      <Table
        caption={t('statements.caption', {
          name: `${t('statements.notes.note', { code: note.code })}, ${title || note.label}`,
          date: format.date(report.year.dateTo),
          currency: report.currency,
        })}
        hideCaption
        columns={columns}
        rows={visible}
        rowKey={(item) => item.key}
        rowClassName={(item) => (item.account ? styles.accountRow : styles[item.row.kind])}
      />
    </div>
  );
}

/** Ficha R4 (p. 1000): todas las notas del modelo y cuáles se aplican. */
function Applicable({
  notes,
  onWrite,
}: {
  notes: readonly StatementNote[];
  onWrite?: ((note: StatementNote) => void) | undefined;
}) {
  const { t } = useTranslation();
  const columns: TableColumn<StatementNote>[] = [
    {
      key: 'code',
      header: t('statements.notes.code'),
      render: (note) => <span className={`num ${styles.ref}`}>{note.code}</span>,
    },
    { key: 'label', header: t('statements.notes.name'), render: (note) => note.label },
    {
      key: 'status',
      header: t('statements.notes.status'),
      render: (note) => (
        <Tag tone={TONES[note.status]}>{t(`statements.notes.statuses.${note.status}`)}</Tag>
      ),
    },
    ...(onWrite
      ? [
          {
            key: 'write',
            header: t('statements.notes.text'),
            // Las que se aplican ya tienen su lápiz arriba.
            render: (note: StatementNote) =>
              (note.status === 'separate' ||
                note.status === 'empty' ||
                note.status === 'unknown') && (
                <IconButton
                  icon="edit"
                  label={t('statements.notes.write', { code: note.code })}
                  onClick={() => onWrite(note)}
                />
              ),
          },
        ]
      : []),
  ];
  return (
    <section className={styles.noteBlock} aria-labelledby="notes-r4">
      <h2 id="notes-r4">{t('statements.notes.sheet')}</h2>
      <p className={styles.note}>{t('statements.notes.sheetHint')}</p>
      <div className={styles.sheet}>
        <Table
          caption={t('statements.notes.sheet')}
          hideCaption
          columns={columns}
          rows={notes}
          rowKey={(note) => note.code}
        />
      </div>
    </section>
  );
}
