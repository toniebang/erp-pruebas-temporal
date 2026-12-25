import {
  type KeyboardEvent,
  type ReactNode,
  type SyntheticEvent,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useParams } from 'react-router';
import type { CompanyMembership, ValidationErrorParser } from '../api/contract';
import { isVersionConflict } from '../api/documentVersion';
import { type ApiError, isApiError } from '../api/errors';
import {
  INVOICE_LANGUAGES,
  MAX_SALES_INVOICE_LINES,
  missingIssueSettings,
  parseSalesErrors,
  SALES_LINE_DESCRIPTION_MAX_LENGTH,
  SALES_NOTES_MAX_LENGTH,
  type SalesInvoiceDetail,
  type SalesWarning,
  salesInvoiceCreateBody,
  salesInvoiceEditBody,
} from '../api/salesInvoiceContract';
import { isSalesInvoiceId } from '../api/salesInvoices';
import { useServices } from '../app/servicesContext';
import { useDraftLock } from '../data/useDraftLock';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { DateField } from '../components/DateField';
import { Field } from '../components/Field';
import { Notice } from '../components/Notice';
import { PageHeader } from '../components/PageHeader';
import { QueryBoundary } from '../components/QueryBoundary';
import { SelectField } from '../components/SelectField';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { useAccounts } from '../data/accountingQueries';
import { useIsCurrentSession } from '../data/entryQueries';
import {
  useCreateSalesInvoice,
  useEditSalesInvoice,
  useInvoicingSettings,
  useSalesInvoice,
} from '../data/salesInvoiceQueries';
import { useOnline } from '../data/useOnline';
import { currencyFractionDigits } from '../format/amount';
import { htmlMaxLength, stripControlChars } from '../format/unicodeText';
import { useFormat } from '../format/useFormat';
import { serverForm } from '../i18n/serverMessages';
import { answeredWithoutWriting } from '../invoicing/draftConcurrency';
import { InvoiceLinesEditor } from '../invoicing/InvoiceLinesEditor';
import { VersionConflictNotice } from '../invoicing/VersionConflictNotice';
import { useShortcut } from '../layout/useShortcut';
import { newIdempotencyKey } from '../parties/partyForm';
import { PartyPicker } from '../parties/PartyPicker';
import { SALES_INVOICES_PATH, type SalesNavigationState, salesInvoicePath } from './links';
import {
  countSalesErrors,
  emptySalesLine,
  formToSalesInput,
  liveSalesTotal,
  mergeSalesErrors,
  NO_SALES_ERRORS,
  revenueAccounts,
  salesDetailToForm,
  type SalesFormErrors,
  type SalesFormValues,
  validateSalesForm,
} from './salesForm';
import { useSalesNewDraft } from './useSalesNewDraft';
import styles from '../entries/Entries.module.css';

/**
 * Alta (`/sales-invoices/new`) y edición (`/sales-invoices/:invoiceId/edit`) del borrador
 * de una factura de venta. Solo administrador y contador; una factura emitida no se edita.
 */
export function SalesInvoiceFormPage() {
  const company = useCompany();
  const { t } = useTranslation();
  const { invoiceId } = useParams();
  const title = invoiceId ? t('sales.form.editTitle') : t('sales.form.newTitle');
  if (!can(company.role, 'manageSalesInvoice')) {
    return (
      <Shell title={title}>
        <Notice variant="warning">{t('sales.form.noPermission')}</Notice>
      </Shell>
    );
  }
  if (invoiceId === undefined) return <NewSalesForm key={company.id} company={company} />;
  if (!isSalesInvoiceId(invoiceId)) {
    return (
      <Shell title={title}>
        <Notice variant="error">{t('sales.detail.notFound')}</Notice>
      </Shell>
    );
  }
  return <EditLoader key={`${company.id}-${invoiceId}`} company={company} invoiceId={invoiceId} />;
}

function Shell({ title, children }: { title: string; children: ReactNode }) {
  const { t } = useTranslation();
  return (
    <section className={styles.page}>
      <Link to={SALES_INVOICES_PATH} className={styles.back}>
        {t('sales.form.back')}
      </Link>
      <PageHeader title={title} />
      {children}
    </section>
  );
}

function EditLoader({ company, invoiceId }: { company: CompanyMembership; invoiceId: string }) {
  const { t } = useTranslation();
  const query = useSalesInvoice(company.id, invoiceId);
  return (
    <QueryBoundary
      query={query}
      loadingText={t('sales.detail.loading')}
      errorTitle={t('sales.detail.loadError')}
    >
      {(invoice) =>
        invoice.status === 'draft' ? (
          <EditSalesForm
            company={company}
            current={invoice}
            onReload={async () => {
              const result = await query.refetch();
              return result.status === 'success' ? result.data : null;
            }}
          />
        ) : (
          <Shell title={t('sales.form.editTitle')}>
            <Notice variant="warning">
              <p>{t('sales.form.alreadyIssued', { number: invoice.number ?? '' })}</p>
              <Link to={salesInvoicePath(invoice.id)}>{t('sales.form.openInvoice')}</Link>
            </Notice>
          </Shell>
        )
      }
    </QueryBoundary>
  );
}

/** Alta: lo escrito sigue en la sesión aunque se salga de la pantalla o falle la red. */
function NewSalesForm({ company }: { company: CompanyMembership }) {
  const draft = useSalesNewDraft(company.id);
  return (
    <SalesForm
      company={company}
      values={draft.values}
      setValues={draft.setValues}
      onCreated={draft.reset}
      restored={draft.restored}
      onDiscard={draft.reset}
      idempotencyKeys={draft.idempotencyKeys}
    />
  );
}

/**
 * Edición: parte del borrador guardado en el servidor. Se queda con la versión con la que
 * se abrió (aunque la consulta se refresque) y la envía al guardar: si otra persona lo
 * cambió entretanto, el servidor responde 409 y no se pisa nada. «Recargar» trae la
 * versión actual y sustituye lo escrito (el aviso lo dice antes).
 */
function EditSalesForm({
  company,
  current,
  onReload,
}: {
  company: CompanyMembership;
  current: SalesInvoiceDetail;
  /** Vuelve a pedir el borrador; null si no se ha podido. */
  onReload: () => Promise<SalesInvoiceDetail | null>;
}) {
  const [opened, setOpened] = useState(current);
  const [generation, setGeneration] = useState(0);
  const [values, setValues] = useState<SalesFormValues>(() => salesDetailToForm(current));
  const [keys] = useState(() => new Map<string, string>());
  const reload = async () => {
    const fresh = await onReload();
    if (fresh === null) return false;
    // Una factura ya emitida la muestra EditLoader («ya emitida»); aquí solo borradores.
    if (fresh.status === 'draft') {
      setOpened(fresh);
      setValues(salesDetailToForm(fresh));
      setGeneration((n) => n + 1);
    }
    return true;
  };
  return (
    <SalesForm
      key={generation}
      company={company}
      current={opened}
      values={values}
      setValues={setValues}
      idempotencyKeys={keys}
      onReload={reload}
    />
  );
}

function focusNext(form: HTMLFormElement, from: HTMLElement) {
  const fields = Array.from(
    form.querySelectorAll<HTMLElement>('input:not([disabled]), select:not([disabled])'),
  );
  fields[fields.indexOf(from) + 1]?.focus();
}

interface SalesFormProps {
  company: CompanyMembership;
  /** El borrador guardado (edición); sin él, alta. */
  current?: SalesInvoiceDetail;
  values: SalesFormValues;
  setValues: (next: SalesFormValues) => void;
  /** Alta: lo escrito se recuperó de esta sesión. */
  restored?: boolean;
  onDiscard?: () => void;
  onCreated?: () => void;
  /** `Idempotency-Key` por contenido enviado (alta): un reintento no duplica. */
  idempotencyKeys: Map<string, string>;
  /** Edición: recarga el borrador tras un 409 de versión (false si falla). */
  onReload?: () => Promise<boolean>;
}

function SalesForm({
  company,
  current,
  values,
  setValues,
  restored = false,
  onDiscard,
  onCreated,
  idempotencyKeys,
  onReload,
}: SalesFormProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const navigate = useNavigate();
  const { client } = useServices();
  const online = useOnline();
  const withNotes = can(company.role, 'viewSalesInternalData');
  const decimals = currencyFractionDigits(company.currency);
  const [dirty, setDirty] = useState(false);
  const [showRestored, setShowRestored] = useState(restored);
  const [attempted, setAttempted] = useState(false);
  const [serverErrors, setServerErrors] = useState<SalesFormErrors>(NO_SALES_ERRORS);
  const [focusError, setFocusError] = useState(0);
  const [focusLine, setFocusLine] = useState<string | null>(null);
  const [reloading, setReloading] = useState(false);
  const [reloadFailed, setReloadFailed] = useState(false);
  const formRef = useRef<HTMLFormElement>(null);
  const submitGuard = useSubmitGuard();
  const isCurrentSession = useIsCurrentSession(company.id);
  const create = useCreateSalesInvoice(company.id);
  const edit = useEditSalesInvoice(company.id);
  const lock = useDraftLock('sales', current?.id);
  const mutation = current ? edit : create;
  const conflict = current !== undefined && edit.isError && isVersionConflict(edit.error);
  const settingsQuery = useInvoicingSettings(company.id);
  const accountsQuery = useAccounts(company.id);
  const settings = settingsQuery.data;
  const accounts = useMemo(
    () => revenueAccounts(accountsQuery.data ?? [], settings?.extraRevenuePrefixes ?? []),
    [accountsQuery.data, settings],
  );

  const context = {
    t,
    locale: format.locale,
    decimals,
    hasDefaultAccount: settings?.defaultRevenueAccountId != null,
  };
  const clientErrors = attempted
    ? validateSalesForm(values, context, { withNotes })
    : NO_SALES_ERRORS;
  const errors = mergeSalesErrors(clientErrors, serverErrors);
  const errorCount = countSalesErrors(errors);
  const totals = liveSalesTotal(values, format.locale, decimals);

  const change = (next: SalesFormValues) => {
    setServerErrors(NO_SALES_ERRORS);
    setDirty(true);
    setShowRestored(false);
    setValues(next);
  };
  const set = (partial: Partial<SalesFormValues>) => change({ ...values, ...partial });

  useEffect(() => {
    if (focusError === 0) return;
    formRef.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
  }, [focusError]);

  useEffect(() => {
    if (focusLine === null) return;
    formRef.current?.querySelector<HTMLElement>(`[data-line-key="${focusLine}"] input`)?.focus();
  }, [focusLine]);

  const addLine = () => {
    if (values.lines.length >= MAX_SALES_INVOICE_LINES) return;
    const line = emptySalesLine();
    change({ ...values, lines: [...values.lines, line] });
    setFocusLine(line.key);
  };

  const lineLabel = (n: number) => t('sales.form.lineLabel', { number: n });
  const generalOnly: ValidationErrorParser = (body) => ({
    fields: {},
    general: generalMessages(parseSalesErrors(body), values.lines.length, lineLabel),
  });

  const goToPanel = (invoiceId: string, warnings: SalesWarning[]) => {
    const session = client.sessionMarker();
    if (session === null) return;
    const state: SalesNavigationState = {
      done: 'saved',
      warnings,
      session,
      companyId: company.id,
    };
    void navigate(salesInvoicePath(invoiceId), { state });
  };

  const onFailure = (error: unknown, body: string | null, ctx: unknown) => {
    if (!isApiError(error)) return;
    // El servidor respondió sin crear: la próxima vez, otra clave. Sin respuesta clara
    // (red, 409, 429, 5xx) se conserva: repetir no crea un segundo borrador.
    if (body !== null && answeredWithoutWriting(error)) idempotencyKeys.delete(body);
    // Los errores de otra sesión (cambio de usuario a mitad del envío) no se muestran.
    if (!isCurrentSession(ctx as Parameters<typeof isCurrentSession>[0])) return;
    if (error.kind === 'validation') {
      setServerErrors(serverForm(parseSalesErrors(error.body)));
      setFocusError((n) => n + 1);
    }
  };

  const save = () => {
    // Con el aviso de versión a la vista, guardar repetiría el mismo 409: hay que recargar antes.
    if (!lock.canSave() || conflict || mutation.isPending || !submitGuard.acquire()) return;
    setAttempted(true);
    if (countSalesErrors(validateSalesForm(values, context, { withNotes })) > 0) {
      submitGuard.release();
      setFocusError((n) => n + 1);
      return;
    }
    const input = formToSalesInput(values, format.locale, withNotes);
    if (current) {
      const changes = salesInvoiceEditBody(current, input);
      if (Object.keys(changes).length === 0) {
        submitGuard.release();
        goToPanel(current.id, []);
        return;
      }
      edit.reset();
      edit.mutate(
        {
          invoiceId: current.id,
          expectedVersion: current.version,
          changes,
          ...(lock.token ? { editToken: lock.token } : {}),
        },
        {
          onSettled: submitGuard.release,
          onSuccess: (result, _variables, ctx) => {
            if (isCurrentSession(ctx)) goToPanel(result.invoice.id, result.warnings);
          },
          onError: (error, _variables, ctx) => onFailure(error, null, ctx),
        },
      );
      return;
    }
    const body = JSON.stringify(salesInvoiceCreateBody(input));
    let key = idempotencyKeys.get(body);
    if (key === undefined) {
      key = newIdempotencyKey();
      idempotencyKeys.set(body, key);
    }
    create.reset();
    create.mutate(
      { input, idempotencyKey: key },
      {
        onSettled: submitGuard.release,
        onSuccess: (result, _variables, ctx) => {
          idempotencyKeys.delete(body);
          if (!isCurrentSession(ctx)) return;
          onCreated?.();
          goToPanel(result.invoice.id, result.warnings);
        },
        onError: (error, _variables, ctx) => onFailure(error, body, ctx),
      },
    );
  };

  useShortcut({ key: 's', ctrl: true }, save);

  /** Tras el 409 de versión, solo a petición del usuario (nunca se reintenta solo). */
  const reload = () => {
    if (!onReload || reloading) return;
    setReloading(true);
    setReloadFailed(false);
    void onReload().then((ok) => {
      // Si ha ido bien, el formulario se vuelve a montar con la versión nueva.
      setReloading(false);
      setReloadFailed(!ok);
    });
  };

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    save();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLFormElement>) => {
    if (event.defaultPrevented || event.key !== 'Enter' || event.altKey || event.shiftKey) return;
    if (event.ctrlKey || event.metaKey) {
      event.preventDefault();
      addLine();
      return;
    }
    const target = event.target as HTMLElement;
    if (target instanceof HTMLInputElement || target instanceof HTMLSelectElement) {
      event.preventDefault();
      if (formRef.current) focusNext(formRef.current, target);
    }
  };

  const status = mutation.isPending
    ? t('sales.form.saving')
    : !online
      ? t('sales.form.offline')
      : mutation.isError
        ? t('sales.form.notSavedError')
        : dirty
          ? t('sales.form.unsaved')
          : current
            ? t('sales.form.saved')
            : t('sales.form.notSavedYet');

  const title = current ? t('sales.form.editTitle') : t('sales.form.newTitle');
  if (current && lock.blocker) {
    return (
      <Shell title={title}>
        {lock.blocker}
        <Link to={salesInvoicePath(current.id)}>{t('invoiceEdit.view')}</Link>
      </Shell>
    );
  }

  return (
    <section className={styles.page}>
      <Link
        to={current ? salesInvoicePath(current.id) : SALES_INVOICES_PATH}
        className={styles.back}
      >
        {current ? t('sales.form.backToInvoice') : t('sales.form.back')}
      </Link>
      <PageHeader title={title} intro={t('sales.form.intro', { currency: company.currency })} />
      {showRestored && (
        <Notice>
          <p>{t('sales.form.restored')}</p>
          {onDiscard && (
            <Button
              onClick={() => {
                onDiscard();
                setShowRestored(false);
                setAttempted(false);
                setServerErrors(NO_SALES_ERRORS);
                setDirty(false);
              }}
            >
              {t('sales.form.discard')}
            </Button>
          )}
        </Notice>
      )}
      {settings && missingIssueSettings(settings) && (
        <Notice variant="warning">{t('sales.missingSettings')}</Notice>
      )}
      <Notice variant="warning">{t('sales.vatNotice')}</Notice>
      {settingsQuery.isError && (
        <ApiErrorNotice
          error={settingsQuery.error}
          title={t('sales.settingsError')}
          onRetry={() => void settingsQuery.refetch()}
        />
      )}
      {accountsQuery.isError && (
        <ApiErrorNotice
          error={accountsQuery.error}
          title={t('sales.form.accountsError')}
          onRetry={() => void accountsQuery.refetch()}
        />
      )}
      {conflict && (
        <VersionConflictNotice
          action="edit"
          onReload={reload}
          reloading={reloading}
          reloadFailed={reloadFailed}
        />
      )}
      {mutation.isError && !conflict && (
        <ApiErrorNotice
          error={mutation.error}
          title={t('sales.form.saveError')}
          parseErrors={generalOnly}
        />
      )}
      {mutation.isError && isApiError(mutation.error) && unanswered(mutation.error) && (
        <Notice>{current ? t('sales.form.unansweredEdit') : t('sales.form.unanswered')}</Notice>
      )}
      {errorCount > 0 && (
        <Notice variant="error">
          <p>{t('sales.form.errorsSummary', { count: errorCount })}</p>
        </Notice>
      )}
      <form
        ref={formRef}
        className={styles.form}
        onSubmit={onSubmit}
        onKeyDown={onKeyDown}
        noValidate
        aria-label={title}
      >
        <div className={`${styles.document} ${styles.headerFields}`}>
          <div className={styles.fullRow}>
            <PartyPicker
              companyId={company.id}
              label={t('sales.form.customer')}
              hint={t('sales.form.customerHint')}
              type="customers"
              status="active"
              texts={{
                loading: t('sales.customer.loading'),
                none: t('sales.customer.none'),
                error: t('sales.customer.error'),
              }}
              text={values.customerText}
              error={errors.header.customer}
              onType={(text) => set({ customerText: text, customerId: '' })}
              onChoose={(party) =>
                set({ customerId: party.id, customerText: stripControlChars(party.name) })
              }
            />
          </div>
          <DateField
            label={t('sales.form.issueDate')}
            hint={t('sales.form.issueDateHint')}
            value={values.issueDate}
            error={errors.header.issueDate}
            aria-invalid={errors.header.issueDate !== undefined || undefined}
            onChange={(date) => set({ issueDate: date })}
          />
          <DateField
            label={t('sales.form.dueDate')}
            hint={t('sales.form.dueDateHint')}
            value={values.dueDate}
            error={errors.header.dueDate}
            aria-invalid={errors.header.dueDate !== undefined || undefined}
            onChange={(date) => set({ dueDate: date })}
          />
          <DateField
            label={t('sales.form.deliveryDate')}
            hint={t('sales.form.deliveryDateHint')}
            value={values.deliveryDate}
            error={errors.header.deliveryDate}
            aria-invalid={errors.header.deliveryDate !== undefined || undefined}
            onChange={(date) => set({ deliveryDate: date })}
          />
          <SelectField
            label={t('sales.form.language')}
            hint={t('sales.form.languageHint')}
            value={values.language}
            error={errors.header.language}
            onChange={(event) => {
              const language = INVOICE_LANGUAGES.find((item) => item === event.target.value);
              if (language) set({ language });
            }}
            options={INVOICE_LANGUAGES.map((value) => ({
              value,
              label: t(`sales.languages.${value}`),
            }))}
          />
          {withNotes && (
            <div className={styles.fullRow}>
              <Field
                label={t('sales.form.notes')}
                hint={t('sales.form.notesHint')}
                maxLength={htmlMaxLength(SALES_NOTES_MAX_LENGTH)}
                value={values.notes}
                error={errors.header.notes}
                aria-invalid={errors.header.notes !== undefined || undefined}
                onChange={(event) => set({ notes: event.target.value })}
              />
            </div>
          )}
        </div>
        <InvoiceLinesEditor
          texts="sales.form"
          maxLines={MAX_SALES_INVOICE_LINES}
          descriptionMaxLength={SALES_LINE_DESCRIPTION_MAX_LENGTH}
          currency={company.currency}
          decimals={decimals}
          lines={values.lines}
          onChange={(lines) => set({ lines })}
          onAddLine={addLine}
          accounts={accounts}
          accountsLoading={accountsQuery.isPending || settingsQuery.isPending}
          accountsFailed={accountsQuery.isError || settingsQuery.isError}
          defaultAccountCode={settings?.defaultRevenueAccountCode ?? null}
          errors={errors.lines}
          linesTotal={totals.total}
        />
        {!totals.complete && <p className={styles.note}>{t('sales.form.totalIncomplete')}</p>}
        <div className={styles.actions}>
          <p role="status" className={styles.status}>
            {status}
          </p>
          <Button
            type="submit"
            variant="primary"
            size="header"
            disabled={mutation.isPending || conflict}
          >
            {mutation.isPending ? t('sales.form.saving') : t('sales.form.save')}
          </Button>
        </div>
      </form>
    </section>
  );
}

/**
 * Sin respuesta clara (red, 409 que no es de versión, 429, 5xx): puede que el borrador ya
 * esté guardado.
 */
function unanswered(error: ApiError): boolean {
  return !answeredWithoutWriting(error);
}

/** Mensajes que no van junto a un campo (las líneas fuera de rango, con su número). */
function generalMessages(
  errors: SalesFormErrors,
  lineCount: number,
  lineLabel: (n: number) => string,
): string[] {
  const out = [...errors.general];
  for (const [index, line] of Object.entries(errors.lines)) {
    if (Number(index) < lineCount) continue;
    for (const message of Object.values(line)) {
      out.push(`${lineLabel(Number(index) + 1)}: ${message}`);
    }
  }
  return out;
}
