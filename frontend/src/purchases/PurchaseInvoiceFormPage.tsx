import { serverForm } from '../i18n/serverMessages';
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
  MAX_PURCHASE_INVOICE_LINES,
  missingPurchasingSettings,
  parsePurchaseErrors,
  PURCHASE_NOTES_MAX_LENGTH,
  type PurchaseInvoiceDetail,
  purchaseInvoiceCreateBody,
  purchaseInvoiceEditBody,
  SUPPLIER_NUMBER_MAX_LENGTH,
} from '../api/purchaseInvoiceContract';
import { isPurchaseInvoiceId } from '../api/purchaseInvoices';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Field } from '../components/Field';
import { DateField } from '../components/DateField';
import { Notice } from '../components/Notice';
import { PageHeader } from '../components/PageHeader';
import { QueryBoundary } from '../components/QueryBoundary';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { useServices } from '../app/servicesContext';
import { useDraftLock } from '../data/useDraftLock';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { useAccounts } from '../data/accountingQueries';
import { useIsCurrentSession } from '../data/entryQueries';
import {
  useCreatePurchaseInvoice,
  useEditPurchaseInvoice,
  usePurchaseInvoice,
  usePurchasingSettings,
} from '../data/purchaseInvoiceQueries';
import { useOnline } from '../data/useOnline';
import { AmountField } from '../entries/AmountField';
import { currencyFractionDigits } from '../format/amount';
import { htmlMaxLength } from '../format/unicodeText';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { answeredWithoutWriting } from '../invoicing/draftConcurrency';
import { VersionConflictNotice } from '../invoicing/VersionConflictNotice';
import { useShortcut } from '../layout/useShortcut';
import { newIdempotencyKey } from '../parties/partyForm';
import { PURCHASE_INVOICES_PATH, type PurchaseNavigationState, purchaseInvoicePath } from './links';
import { PurchaseLinesEditor } from './PurchaseLinesEditor';
import {
  countPurchaseErrors,
  detailToForm,
  emptyPurchaseForm,
  emptyPurchaseLine,
  expenseAccounts,
  formToPurchaseInput,
  liveTotals,
  mergePurchaseErrors,
  type PurchaseFormErrors,
  type PurchaseFormValues,
  validatePurchaseForm,
} from './purchaseForm';
import { SupplierPicker } from './SupplierPicker';
import styles from '../entries/Entries.module.css';
import { stripControlChars } from '../format/unicodeText';

const NO_ERRORS: PurchaseFormErrors = { header: {}, lines: {}, general: [] };

/** Alta (`/purchase-invoices/new`) y edición (`…/:invoiceId/edit`) del borrador. */
export function PurchaseInvoiceFormPage() {
  const company = useCompany();
  const { t } = useTranslation();
  const { invoiceId } = useParams();
  const title = invoiceId ? t('purchases.form.editTitle') : t('purchases.form.newTitle');
  if (!can(company.role, 'managePurchaseInvoice')) {
    return (
      <Shell title={title}>
        <Notice variant="warning">{t('purchases.form.noPermission')}</Notice>
      </Shell>
    );
  }
  if (invoiceId === undefined) return <PurchaseForm key={company.id} company={company} />;
  if (!isPurchaseInvoiceId(invoiceId)) {
    return (
      <Shell title={title}>
        <Notice variant="error">{t('purchases.detail.notFound')}</Notice>
      </Shell>
    );
  }
  return <EditLoader key={`${company.id}-${invoiceId}`} company={company} invoiceId={invoiceId} />;
}

function Shell({ title, children }: { title: string; children: ReactNode }) {
  const { t } = useTranslation();
  return (
    <section className={styles.page}>
      <Link to={PURCHASE_INVOICES_PATH} className={styles.back}>
        {t('purchases.back')}
      </Link>
      <PageHeader title={title} />
      {children}
    </section>
  );
}

function EditLoader({ company, invoiceId }: { company: CompanyMembership; invoiceId: string }) {
  const { t } = useTranslation();
  const query = usePurchaseInvoice(company.id, invoiceId);
  return (
    <QueryBoundary
      query={query}
      loadingText={t('purchases.detail.loading')}
      errorTitle={t('purchases.detail.loadError')}
    >
      {(invoice) =>
        invoice.status === 'draft' ? (
          <EditPurchaseForm
            company={company}
            current={invoice}
            onReload={async () => {
              const result = await query.refetch();
              return result.status === 'success' ? result.data : null;
            }}
          />
        ) : (
          <Shell title={t('purchases.form.editTitle')}>
            <Notice variant="warning">
              <p>{t('purchases.form.alreadyRegistered')}</p>
              <Link to={purchaseInvoicePath(invoice.id)}>{t('purchases.form.openInvoice')}</Link>
            </Notice>
          </Shell>
        )
      }
    </QueryBoundary>
  );
}

/**
 * Edición: se queda con la versión con la que se abrió el borrador (aunque la consulta se
 * refresque) y la envía al guardar: si otra persona lo cambió entretanto, el servidor
 * responde 409 y no se pisa nada. «Recargar» trae la versión actual y sustituye lo escrito
 * (el aviso lo dice antes).
 */
function EditPurchaseForm({
  company,
  current,
  onReload,
}: {
  company: CompanyMembership;
  current: PurchaseInvoiceDetail;
  /** Vuelve a pedir el borrador; null si no se ha podido. */
  onReload: () => Promise<PurchaseInvoiceDetail | null>;
}) {
  const [opened, setOpened] = useState(current);
  const [generation, setGeneration] = useState(0);
  const reload = async () => {
    const fresh = await onReload();
    if (fresh === null) return false;
    // Una factura ya registrada la muestra EditLoader; aquí solo borradores.
    if (fresh.status === 'draft') {
      setOpened(fresh);
      setGeneration((n) => n + 1);
    }
    return true;
  };
  return <PurchaseForm key={generation} company={company} current={opened} onReload={reload} />;
}

function focusNext(form: HTMLFormElement, from: HTMLElement) {
  const fields = Array.from(
    form.querySelectorAll<HTMLElement>('input:not([disabled]), select:not([disabled])'),
  );
  fields[fields.indexOf(from) + 1]?.focus();
}

function PurchaseForm({
  company,
  current,
  onReload,
}: {
  company: CompanyMembership;
  current?: PurchaseInvoiceDetail;
  /** Edición: recarga el borrador tras un 409 de versión (false si falla). */
  onReload?: () => Promise<boolean>;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const navigate = useNavigate();
  const { client } = useServices();
  const today = useBusinessToday();
  const online = useOnline();
  const withNotes = can(company.role, 'viewPurchaseInternalData');
  const decimals = currencyFractionDigits(company.currency);
  const [values, setValues] = useState<PurchaseFormValues>(() =>
    current ? detailToForm(current) : emptyPurchaseForm(),
  );
  const [dirty, setDirty] = useState(false);
  const [attempted, setAttempted] = useState(false);
  const [serverErrors, setServerErrors] = useState<PurchaseFormErrors>(NO_ERRORS);
  const [focusError, setFocusError] = useState(0);
  const [focusLine, setFocusLine] = useState<string | null>(null);
  const [reloading, setReloading] = useState(false);
  const [reloadFailed, setReloadFailed] = useState(false);
  /** Clave `Idempotency-Key` por contenido enviado (alta): un reintento no duplica. */
  const [idempotencyKeys] = useState(() => new Map<string, string>());
  const formRef = useRef<HTMLFormElement>(null);
  const submitGuard = useSubmitGuard();
  const isCurrentSession = useIsCurrentSession(company.id);
  const create = useCreatePurchaseInvoice(company.id);
  const edit = useEditPurchaseInvoice(company.id);
  const lock = useDraftLock('purchases', current?.id);
  const mutation = current ? edit : create;
  const conflict = current !== undefined && edit.isError && isVersionConflict(edit.error);
  const settingsQuery = usePurchasingSettings(company.id);
  const accountsQuery = useAccounts(company.id);
  const settings = settingsQuery.data;
  const accounts = useMemo(
    () =>
      expenseAccounts(
        accountsQuery.data ?? [],
        settings?.extraExpensePrefixes ?? [],
        settings?.rule,
      ),
    [accountsQuery.data, settings],
  );

  const context = {
    t,
    locale: format.locale,
    decimals,
    today,
    maxAmount: settings?.maxAmount,
    hasDefaultAccount: settings?.defaultExpenseAccountId != null,
  };
  const clientErrors = attempted ? validatePurchaseForm(values, context, { withNotes }) : NO_ERRORS;
  const errors = mergePurchaseErrors(clientErrors, serverErrors);
  const errorCount = countPurchaseErrors(errors);
  const totals = liveTotals(values, format.locale, decimals);
  const amount = (value: string) => format.amount(value, { currency: company.currency });

  const change = (next: PurchaseFormValues) => {
    setServerErrors(NO_ERRORS);
    setDirty(true);
    setValues(next);
  };
  const set = (partial: Partial<PurchaseFormValues>) => change({ ...values, ...partial });

  useEffect(() => {
    if (focusError === 0) return;
    formRef.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
  }, [focusError]);

  useEffect(() => {
    if (focusLine === null) return;
    formRef.current?.querySelector<HTMLElement>(`[data-line-key="${focusLine}"] input`)?.focus();
  }, [focusLine]);

  const addLine = () => {
    if (values.lines.length >= MAX_PURCHASE_INVOICE_LINES) return;
    const line = emptyPurchaseLine();
    change({ ...values, lines: [...values.lines, line] });
    setFocusLine(line.key);
  };

  const lineLabel = (n: number) => t('purchases.form.lineLabel', { number: n });
  const generalOnly: ValidationErrorParser = (body) => ({
    fields: {},
    general: generalMessages(parsePurchaseErrors(body), values.lines.length, lineLabel),
  });

  const goToDetail = (invoiceId: string, warnings: string[]) => {
    const session = client.sessionMarker();
    if (session === null) return;
    const state: PurchaseNavigationState = {
      done: 'saved',
      warnings,
      session,
      companyId: company.id,
    };
    void navigate(purchaseInvoicePath(invoiceId), { state });
  };

  const onFailure = (error: unknown, body: string | null, ctx: unknown) => {
    if (!isApiError(error)) return;
    if (body !== null && answeredWithoutWriting(error)) idempotencyKeys.delete(body);
    // Los errores de otra sesión (cambio de usuario a mitad del envío) no se muestran.
    if (!isCurrentSession(ctx as Parameters<typeof isCurrentSession>[0])) return;
    if (error.kind === 'validation') {
      setServerErrors(serverForm(parsePurchaseErrors(error.body)));
      setFocusError((n) => n + 1);
    }
  };

  const save = () => {
    // Con el aviso de versión a la vista, guardar repetiría el mismo 409: hay que recargar antes.
    if (!lock.canSave() || conflict || mutation.isPending || !submitGuard.acquire()) return;
    setAttempted(true);
    if (countPurchaseErrors(validatePurchaseForm(values, context, { withNotes })) > 0) {
      submitGuard.release();
      setFocusError((n) => n + 1);
      return;
    }
    const input = formToPurchaseInput(values, format.locale, decimals, withNotes);
    if (current) {
      const changes = purchaseInvoiceEditBody(current, input);
      if (Object.keys(changes).length === 0) {
        submitGuard.release();
        goToDetail(current.id, []);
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
            if (isCurrentSession(ctx)) goToDetail(result.invoice.id, result.warnings);
          },
          onError: (error, _variables, ctx) => onFailure(error, null, ctx),
        },
      );
      return;
    }
    const body = JSON.stringify(purchaseInvoiceCreateBody(input));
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
          if (isCurrentSession(ctx)) goToDetail(result.invoice.id, result.warnings);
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
    ? t('purchases.form.saving')
    : !online
      ? t('purchases.form.offline')
      : dirty
        ? t('purchases.form.unsaved')
        : current
          ? t('purchases.form.saved')
          : t('purchases.form.notSavedYet');

  const title = current ? t('purchases.form.editTitle') : t('purchases.form.newTitle');
  if (current && lock.blocker) {
    return (
      <Shell title={title}>
        {lock.blocker}
        <Link to={purchaseInvoicePath(current.id)}>{t('invoiceEdit.view')}</Link>
      </Shell>
    );
  }

  return (
    <section className={styles.page}>
      <Link
        to={current ? purchaseInvoicePath(current.id) : PURCHASE_INVOICES_PATH}
        className={styles.back}
      >
        {current ? t('purchases.form.backToInvoice') : t('purchases.back')}
      </Link>
      <PageHeader title={title} intro={t('purchases.form.intro', { currency: company.currency })} />
      {settings && missingPurchasingSettings(settings) && (
        <Notice variant="warning">{t('purchases.missingSettings')}</Notice>
      )}
      <Notice variant="warning">{t('purchases.vatNotice')}</Notice>
      {settingsQuery.isError && (
        <ApiErrorNotice
          error={settingsQuery.error}
          title={t('purchases.settingsError')}
          onRetry={() => void settingsQuery.refetch()}
        />
      )}
      {accountsQuery.isError && (
        <ApiErrorNotice
          error={accountsQuery.error}
          title={t('purchases.form.accountsError')}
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
          title={t('purchases.form.saveError')}
          parseErrors={generalOnly}
        />
      )}
      {mutation.isError && isApiError(mutation.error) && unanswered(mutation.error) && !current && (
        <Notice>{t('purchases.form.unanswered')}</Notice>
      )}
      {errorCount > 0 && (
        <Notice variant="error">
          <p>{t('purchases.form.errorsSummary', { count: errorCount })}</p>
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
            <SupplierPicker
              companyId={company.id}
              label={t('purchases.form.supplier')}
              hint={t('purchases.form.supplierHint')}
              status="active"
              text={values.supplierText}
              error={errors.header.supplier}
              onType={(text) => set({ supplierText: text, supplierId: '' })}
              onChoose={(party) =>
                set({ supplierId: party.id, supplierText: stripControlChars(party.name) })
              }
            />
          </div>
          <Field
            label={t('purchases.form.supplierNumber')}
            hint={t('purchases.form.supplierNumberHint')}
            maxLength={htmlMaxLength(SUPPLIER_NUMBER_MAX_LENGTH, 10)}
            value={values.supplierInvoiceNumber}
            error={errors.header.supplierInvoiceNumber}
            aria-invalid={errors.header.supplierInvoiceNumber !== undefined || undefined}
            onChange={(event) => set({ supplierInvoiceNumber: event.target.value })}
          />
          <DateField
            label={t('purchases.form.supplierDate')}
            max={today}
            value={values.supplierInvoiceDate}
            error={errors.header.supplierInvoiceDate}
            aria-invalid={errors.header.supplierInvoiceDate !== undefined || undefined}
            onChange={(date) => set({ supplierInvoiceDate: date })}
          />
          <DateField
            label={t('purchases.form.registrationDate')}
            hint={t('purchases.form.registrationDateHint')}
            max={today}
            value={values.registrationDate}
            error={errors.header.registrationDate}
            aria-invalid={errors.header.registrationDate !== undefined || undefined}
            onChange={(date) => set({ registrationDate: date })}
          />
          <DateField
            label={t('purchases.form.dueDate')}
            hint={t('purchases.form.dueDateHint')}
            value={values.dueDate}
            error={errors.header.dueDate}
            aria-invalid={errors.header.dueDate !== undefined || undefined}
            onChange={(date) => set({ dueDate: date })}
          />
          <div>
            <AmountField
              label={t('purchases.form.supplierTotal', { currency: company.currency })}
              hideLabel={false}
              hint={t('purchases.form.supplierTotalHint')}
              value={values.supplierTotal}
              locale={format.locale}
              decimals={decimals}
              currency={company.currency}
              error={errors.header.supplierTotal}
              invalid={errors.header.supplierTotal !== undefined}
              onChange={(stored) => set({ supplierTotal: stored })}
            />
          </div>
          {withNotes && (
            <div className={styles.fullRow}>
              <Field
                label={t('purchases.form.notes')}
                maxLength={htmlMaxLength(PURCHASE_NOTES_MAX_LENGTH)}
                value={values.notes}
                error={errors.header.notes}
                aria-invalid={errors.header.notes !== undefined || undefined}
                onChange={(event) => set({ notes: event.target.value })}
              />
            </div>
          )}
        </div>
        <PurchaseLinesEditor
          currency={company.currency}
          decimals={decimals}
          lines={values.lines}
          onChange={(lines) => set({ lines })}
          onAddLine={addLine}
          accounts={accounts}
          accountsLoading={accountsQuery.isPending || settingsQuery.isPending}
          accountsFailed={accountsQuery.isError || settingsQuery.isError}
          defaultAccountCode={settings?.defaultExpenseAccountCode ?? null}
          errors={errors.lines}
          linesTotal={totals.linesTotal}
        />
        {totals.mismatch && totals.supplierTotal !== null && (
          <p role="status" className={styles.unbalanced}>
            {t('purchases.form.mismatch', {
              base: amount(totals.supplierTotal),
              lines: amount(totals.linesTotal),
              currency: company.currency,
            })}
          </p>
        )}
        {!totals.mismatch && totals.complete && totals.supplierTotal !== null && (
          <p role="status" className={styles.balanced}>
            {t('purchases.form.matches')}
          </p>
        )}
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
            {mutation.isPending ? t('purchases.form.saving') : t('purchases.form.save')}
          </Button>
        </div>
      </form>
    </section>
  );
}

/** Sin respuesta clara (red, 409, 429, 5xx): puede que el borrador ya esté creado. */
function unanswered(error: ApiError): boolean {
  return !answeredWithoutWriting(error);
}

/** Mensajes que no van junto a un campo (las líneas fuera de rango, con su número). */
function generalMessages(
  errors: PurchaseFormErrors,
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
