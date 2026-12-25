import { serverForm, serverMessage } from '../i18n/serverMessages';
import {
  type KeyboardEvent,
  type SyntheticEvent,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router';
import type { Account, CompanyMembership, ValidationErrorParser } from '../api/contract';
import { entryCreateBody, MAX_ENTRY_LINES, parseEntryErrors } from '../api/entryContract';
import { type ApiError, isApiError } from '../api/errors';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { Notice } from '../components/Notice';
import { PageHeader } from '../components/PageHeader';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { postingDate } from './postingDate';
import { useAccounts, useFiscalYears } from '../data/accountingQueries';
import { useCreateEntry, useIsCurrentSession, useJournals } from '../data/entryQueries';
import { useOnline } from '../data/useOnline';
import { currencyFractionDigits } from '../format/amount';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { useShortcut } from '../layout/useShortcut';
import { newIdempotencyKey } from '../parties/partyForm';
import { ConfirmPostDialog } from './ConfirmPostDialog';
import { EntryHeaderFields } from './EntryHeaderFields';
import { EntryLinesEditor } from './EntryLinesEditor';
import {
  countErrors,
  emptyLine,
  type EntryFormContext,
  type EntryFormErrors,
  type EntryFormValues,
  entryTotals,
  formToEntryInput,
  placeServerErrors,
  validateEntryForm,
} from './entryForm';
import { ENTRIES_PATH, type EntryNavigationState, entryPath } from './links';
import { answeredWithoutPosting, useEntryDraft } from './useEntryDraft';
import styles from './Entries.module.css';

const NO_ERRORS: EntryFormErrors = { header: {}, lines: {}, general: [] };

/** Pantalla «Nuevo asiento» (admin y contador). */
export function NewEntryPage() {
  const company = useCompany();
  const { t } = useTranslation();
  if (!can(company.role, 'postEntry')) {
    return (
      <section className={styles.page}>
        <Link to={ENTRIES_PATH} className={styles.back}>
          {t('entries.form.back')}
        </Link>
        <PageHeader title={t('entries.form.title')} />
        <Notice variant="warning">{t('entries.form.noPermission')}</Notice>
      </section>
    );
  }
  return <NewEntry key={company.id} company={company} />;
}

/** Siguiente campo del formulario (Intro): campos y desplegables, sin botones. */
function focusNext(form: HTMLFormElement, from: HTMLElement) {
  const fields = Array.from(
    form.querySelectorAll<HTMLElement>('input:not([disabled]), select:not([disabled])'),
  );
  const next = fields[fields.indexOf(from) + 1];
  next?.focus();
}

function NewEntry({ company }: { company: CompanyMembership }) {
  const { t } = useTranslation();
  const format = useFormat();
  const navigate = useNavigate();
  const today = useBusinessToday();
  const online = useOnline();
  const draft = useEntryDraft(company.id, today);
  const { values, setValues } = draft;
  const accountsQuery = useAccounts(company.id);
  const journalsQuery = useJournals(company.id);
  const mutation = useCreateEntry(company.id);
  const isCurrentSession = useIsCurrentSession(company.id);
  const formRef = useRef<HTMLFormElement>(null);
  const [attempted, setAttempted] = useState(false);
  const [serverErrors, setServerErrors] = useState<EntryFormErrors>(NO_ERRORS);
  const fiscalYears = useFiscalYears(company.id);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [focusLine, setFocusLine] = useState<string | null>(null);
  const [focusError, setFocusError] = useState(0);
  /** Tras un 422 de idempotencia: la clave de ese contenido se ha cambiado. */
  const [keyRenewed, setKeyRenewed] = useState(false);
  const submitGuard = useSubmitGuard();

  const decimals = currencyFractionDigits(company.currency);
  const accounts = useMemo(() => accountsQuery.data ?? [], [accountsQuery.data]);
  const accountsById = useMemo(
    () => new Map<string, Account>(accounts.map((account) => [account.id, account])),
    [accounts],
  );
  const activeJournals = (journalsQuery.data ?? []).filter((journal) => journal.isActive);
  const lineLabel = (number: number) => t('entries.form.lineLabel', { number });
  /** En el aviso: los mensajes del servidor que no van junto a un campo o una línea. */
  const generalOnly: ValidationErrorParser = (body) => ({
    fields: {},
    general: placeServerErrors(parseEntryErrors(body), values.lines.length, lineLabel).general,
  });
  const context: EntryFormContext = {
    t,
    locale: format.locale,
    currency: company.currency,
    decimals,
    today,
    accounts: accountsById,
    activeJournalIds: journalsQuery.data
      ? new Set(activeJournals.map((journal) => journal.id))
      : null,
  };
  const totals = entryTotals(values.lines, format.locale, decimals);
  // Tras el primer intento, los errores se recalculan al escribir (desaparecen al
  // corregirlos); los del servidor se quitan en cuanto se cambia algo.
  const clientErrors = attempted ? validateEntryForm(values, context) : NO_ERRORS;
  const errors: EntryFormErrors = {
    header: { ...clientErrors.header, ...serverErrors.header },
    lines: mergeLines(clientErrors.lines, serverErrors.lines),
    general: clientErrors.general,
  };
  const errorCount = countErrors(errors);

  const change = (next: EntryFormValues) => {
    setServerErrors(NO_ERRORS);
    setKeyRenewed(false);
    setValues(next);
  };

  /** Cuerpo que se enviaría con lo escrito ahora (clave de `idempotencyKeys`). */
  const inputFor = (current: EntryFormValues, confirmed?: string) => {
    const input = formToEntryInput(current, format.locale, decimals, accountsById);
    const date =
      confirmed ?? postingDate(input, fiscalYears.data ?? [], today, draft.idempotencyKeys);
    return date === current.date ? input : { ...input, operationDate: current.date, date };
  };
  const bodyOf = (current: EntryFormValues) => JSON.stringify(entryCreateBody(inputFor(current)));
  // Un envío de este mismo contenido quedó sin respuesta (corte de red, 409, 503): se
  // avisa de que puede estar contabilizado y de que repetirlo no lo duplica.
  const unanswered = !mutation.isPending && draft.idempotencyKeys.has(bodyOf(values));

  // Tras validar: el foco va al primer campo con error.
  useEffect(() => {
    if (focusError === 0) return;
    formRef.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
  }, [focusError]);

  // Tras añadir una línea: el foco va a su cuenta.
  useEffect(() => {
    if (focusLine === null) return;
    formRef.current?.querySelector<HTMLElement>(`[data-line-key="${focusLine}"] input`)?.focus();
  }, [focusLine]);

  const addLine = () => {
    // También con Ctrl Intro: nunca más de las líneas que admite un asiento.
    if (values.lines.length >= MAX_ENTRY_LINES) return;
    const line = emptyLine();
    change({ ...values, lines: [...values.lines, line] });
    setFocusLine(line.key);
  };

  /** Botón «Contabilizar asiento» y Ctrl S: valida y abre la confirmación. */
  const requestPost = () => {
    if (mutation.isPending || confirming) return;
    setAttempted(true);
    if (countErrors(validateEntryForm(values, context)) > 0) {
      setFocusError((value) => value + 1);
      return;
    }
    setConfirming(inputFor(values).date);
  };

  useShortcut({ key: 's', ctrl: true }, requestPost);

  const post = () => {
    // Guarda síncrona: dos clics seguidos en «Contabilizar» mandan un solo POST.
    if (!confirming || mutation.isPending || !submitGuard.acquire()) return;
    const input = inputFor(values, confirming);
    const body = JSON.stringify(entryCreateBody(input));
    let key = draft.idempotencyKeys.get(body);
    if (key === undefined) {
      key = newIdempotencyKey();
      draft.idempotencyKeys.set(body, key);
    }
    mutation.reset();
    mutation.mutate(
      { input, idempotencyKey: key },
      {
        onSettled: submitGuard.release,
        onSuccess: (entry, _variables, context) => {
          if (!isCurrentSession(context)) {
            // La sesión cambió con el envío en camino: no se toca el borrador (podría ser
            // el de otra sesión); solo se olvida la clave ya gastada en el servidor.
            draft.idempotencyKeys.delete(body);
            return;
          }
          // El borrador y la clave ya los ha vaciado la escritura (useCreateEntry); aquí
          // solo se pone la pantalla en blanco.
          draft.reset(today);
          const state: EntryNavigationState = { postedNumber: entry.number };
          void navigate(entryPath(entry.id), { state });
        },
        onError: (error) => {
          setConfirming(null);
          if (!isApiError(error)) return;
          if (answeredWithoutPosting(error)) draft.idempotencyKeys.delete(body);
          if (error.status === 422) {
            // La clave ya se usó con otro contenido: la siguiente vez, una clave nueva.
            setKeyRenewed(true);
          }
          if (error.kind === 'validation') {
            void fiscalYears.refetch();
            setServerErrors(
              placeServerErrors(
                serverForm(parseEntryErrors(error.body)),
                values.lines.length,
                lineLabel,
              ),
            );
            setFocusError((value) => value + 1);
          }
        },
      },
    );
  };

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    requestPost();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLFormElement>) => {
    if (event.defaultPrevented || event.key !== 'Enter' || event.altKey || event.shiftKey) return;
    const target = event.target as HTMLElement;
    if (event.ctrlKey || event.metaKey) {
      // Ctrl Intro: nueva línea.
      event.preventDefault();
      addLine();
      return;
    }
    // Intro en un campo: al siguiente (no envía el formulario).
    if (target instanceof HTMLInputElement || target instanceof HTMLSelectElement) {
      event.preventDefault();
      if (formRef.current) focusNext(formRef.current, target);
    }
  };

  const journal = activeJournals.find((item) => item.id === values.journalId);
  const status = mutation.isPending
    ? t('entries.form.submitting')
    : online
      ? t('entries.form.draft')
      : t('entries.form.offline');

  return (
    <section className={styles.page}>
      <Link to={ENTRIES_PATH} className={styles.back}>
        {t('entries.form.back')}
      </Link>
      <PageHeader
        title={t('entries.form.title')}
        intro={t('entries.form.intro', { currency: company.currency })}
      />
      {journalsQuery.isSuccess && activeJournals.length === 0 && (
        <Notice variant="warning">{t('entries.form.noJournals')}</Notice>
      )}
      {journalsQuery.isError && (
        <ApiErrorNotice error={journalsQuery.error} onRetry={() => void journalsQuery.refetch()} />
      )}
      {accountsQuery.isError && (
        <ApiErrorNotice
          error={accountsQuery.error}
          title={t('entries.form.accountsError')}
          onRetry={() => void accountsQuery.refetch()}
        />
      )}
      {mutation.isError &&
        (isApiError(mutation.error) && mutation.error.kind === 'conflict' ? (
          // 409: otra petición con la misma clave sigue en curso. Puede estar
          // contabilizándose: no se recarga ni se cambia el borrador (se perdería la clave).
          <Notice variant="warning">
            <p>{t('entries.form.postError')}</p>
            <p>{t('entries.form.inProgress')}</p>
            {serverDetail(mutation.error) && (
              <p>{t('errors.serverSays', { message: serverDetail(mutation.error) })}</p>
            )}
          </Notice>
        ) : (
          <ApiErrorNotice
            error={mutation.error}
            title={t('entries.form.postError')}
            parseErrors={generalOnly}
          />
        ))}
      {keyRenewed && <Notice>{t('entries.form.keyRenewed')}</Notice>}
      {unanswered && !mutation.isError && <Notice>{t('entries.form.unanswered')}</Notice>}
      {errorCount > 0 && (
        <Notice variant="error">
          <p>{t('entries.form.errorsSummary', { count: errorCount })}</p>
          {errors.general.map((message) => (
            <p key={message}>{message}</p>
          ))}
        </Notice>
      )}
      <form
        ref={formRef}
        className={styles.form}
        onSubmit={onSubmit}
        onKeyDown={onKeyDown}
        noValidate
        aria-label={t('entries.form.title')}
      >
        <EntryHeaderFields
          values={values}
          onChange={(partial) => change({ ...values, ...partial })}
          journals={activeJournals}
          today={today}
          errors={errors.header}
        />
        <EntryLinesEditor
          companyId={company.id}
          currency={company.currency}
          decimals={decimals}
          lines={values.lines}
          onChange={(lines) => change({ ...values, lines })}
          onAddLine={addLine}
          accounts={accounts}
          accountsById={accountsById}
          accountsLoading={accountsQuery.isPending}
          accountsFailed={accountsQuery.isError}
          errors={errors.lines}
          totals={totals}
        />
        <div className={styles.actions}>
          <p role="status" className={styles.status}>
            {status}
          </p>
          <Button
            onClick={() => {
              setAttempted(false);
              setServerErrors(NO_ERRORS);
              mutation.reset();
              draft.reset(today);
            }}
            disabled={mutation.isPending}
          >
            {t('entries.form.discard')}
          </Button>
          <Button type="submit" variant="primary" size="header" disabled={mutation.isPending}>
            {t('entries.form.submit')}
          </Button>
        </div>
      </form>

      {confirming && (
        <ConfirmPostDialog
          journal={journal ? journal.code : ''}
          date={format.date(confirming)}
          operationDate={confirming !== values.date ? format.date(values.date) : undefined}
          lines={values.lines.length}
          total={format.amount(totals.debit, { currency: company.currency })}
          currency={company.currency}
          busy={mutation.isPending}
          onConfirm={post}
          onClose={() => setConfirming(null)}
        />
      )}
    </section>
  );
}

function mergeLines(
  a: EntryFormErrors['lines'],
  b: EntryFormErrors['lines'],
): EntryFormErrors['lines'] {
  const merged: EntryFormErrors['lines'] = { ...a };
  for (const [index, line] of Object.entries(b)) {
    merged[Number(index)] = { ...merged[Number(index)], ...line };
  }
  return merged;
}

function serverDetail(error: ApiError): string | null {
  const body: unknown = error.body;
  if (typeof body !== 'object' || body === null || !('detail' in body)) return null;
  return typeof body.detail === 'string' ? serverMessage(body.detail) : null;
}
