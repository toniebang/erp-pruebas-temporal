import ui from './Payroll.module.css';
import { Method, Status } from './PayrollUI';
import { type ReactNode, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../components/Button';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { Notice } from '../components/Notice';
import { SidePanel } from '../components/SidePanel';
import { compareDecimals } from '../format/decimalMath';
import { includedHours, liveTotals, overtimePay, proposedTax, unsetRates } from './reviewHours';
import { display } from './payrollSettingsForm';
import { SlipChanges } from './SlipChanges';
import { useFormat } from '../format/useFormat';
import {
  manualFields,
  taxIsTyped,
  type Inputs,
  type OvertimeItem,
  type Slip,
} from '../api/monthly';

const percentOf = { social: 'social_rate', fund: 'fund_rate', employer: 'employer_rate' } as const;
const rateOf = {
  day_overtime: { input: 'day_rate', setting: 'day_overtime_rate' },
  night_overtime: { input: 'night_rate', setting: 'night_overtime_rate' },
} as const;
type Manual = (typeof manualFields)[number] | 'tax';

/** Avisa a quien revisa de lo que otros cambiaron (D-252). No bloquea. */
function ReviewNotices({ row }: { row: Slip }) {
  const { t } = useTranslation();
  const fmt = useFormat();
  const manual: Manual[] = manualFields.filter((k) => Number(row.inputs[k]) !== 0);
  // Un impuesto corregido a cero también se avisa: el calculado no era cero (D-311).
  if (row.inputs.tax_manual || (!row.taxScale && Number(row.inputs.tax) !== 0)) manual.push('tax');
  if (!row.changes.length && !row.manualBy) return null;
  return (
    <Notice variant="warning">
      {row.changes.length > 0 && (
        <>
          <strong>{t('monthlyPayroll.changesTitle')}</strong>
          <SlipChanges changes={row.changes} />
        </>
      )}
      {row.manualBy && (
        <p>
          {t('monthlyPayroll.manualBy', {
            author: row.manualBy.author,
            date: fmt.dateTime(row.manualBy.at),
            list: manual
              .map((k) => t(`monthlyPayroll.${k}`) + ' ' + fmt.amount(row.inputs[k]) + ' XAF')
              .join(', '),
          })}
        </p>
      )}
    </Notice>
  );
}

/** Una línea del recibo: concepto y explicación a la izquierda, importe a la derecha. */
function Line({ label, hint, amount }: { label: string; hint?: ReactNode; amount: string }) {
  return (
    <div className={ui.line}>
      <span>
        {label}
        {hint && <small>{hint}</small>}
      </span>
      <strong>{amount}</strong>
    </div>
  );
}

/** Apartado del recibo con su total. */
function Sheet({
  title,
  total,
  children,
}: {
  title: string;
  total?: { label: string; amount: string };
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section className={ui.sheet} aria-labelledby={id}>
      <header>
        <h3 id={id}>{title}</h3>
        <span>{'XAF'}</span>
      </header>
      {children}
      {total && (
        <div className={ui.sheetTotal}>
          <span>{total.label}</span>
          <strong>{total.amount}</strong>
        </div>
      )}
    </section>
  );
}

/**
 * Revisión de un recibo en el panel derecho. Se lee como el propio recibo; el neto, la
 * forma de pago y «Guardar» van en el pie, siempre a la vista. Los totales en vivo son
 * orientativos: los que cuentan los calcula el servidor al guardar.
 */
export function Review({
  row,
  period,
  locked,
  pending,
  close,
  submit,
  children,
}: {
  row: Slip;
  period: string;
  locked: boolean;
  pending: boolean;
  close: () => void;
  submit: (data: Inputs) => void;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const fmt = useFormat();
  const formId = useId();
  // Sin forma de pago guardada se propone la habitual de la ficha (D-281).
  const [initial] = useState<Inputs>(() =>
    !locked && !row.inputs.method && row.usualMethod
      ? { ...row.inputs, method: row.usualMethod }
      : row.inputs,
  );
  const [values, set] = useState(initial);
  // Al cambiar entre calculado y a mano, el foco sigue en la misma línea.
  const [taxSwitched, setTaxSwitched] = useState(false);
  function switchTax(tax: string, byHand: boolean) {
    setTaxSwitched(true);
    set({ ...values, tax, tax_manual: byHand });
  }
  const unset = unsetRates(row, values);
  const totals = locked ? row : liveTotals(row, values);
  const xaf = (value: string) => fmt.amount(value) + ' XAF';
  const some = (value: string) => compareDecimals(value, '0') !== 0;

  const salaryHint = row.segments
    ? t('monthlyPayroll.segmentsHint', {
        list: row.segments.map((s) => xaf(s.base) + ' × ' + String(s.days) + '/30').join(' + '),
      })
    : t('monthlyPayroll.salaryHint', { days: row.days, base: xaf(row.base) });

  function percentHint(key: keyof typeof percentOf) {
    const rate = row.rates?.[percentOf[key]];
    if (rate === null) return t('monthlyPayroll.notSet');
    if (rate === undefined) return undefined;
    return t('monthlyPayroll.percentHint', { rate: display(percentOf[key], rate, fmt.locale) });
  }

  const manual = (key: Manual, hint?: string) =>
    locked ? (
      some(values[key]) && (
        <Line label={t(`monthlyPayroll.${key}`)} hint={hint} amount={fmt.amount(values[key])} />
      )
    ) : (
      <Field
        className={ui.lineField}
        label={t(`monthlyPayroll.${key}`)}
        hint={hint}
        required
        inputMode="numeric"
        pattern="[0-9]{1,14}"
        maxLength={14}
        value={values[key]}
        autoFocus={key === 'tax' && taxSwitched}
        onFocus={(e) => e.target.select()}
        onChange={(e) => set({ ...values, [key]: e.target.value })}
      />
    );

  /** El impuesto calculado con la tabla, o el campo para escribirlo a mano (D-311). */
  function incomeTax() {
    const proposal = proposedTax(row, values);
    if (!proposal || !row.taxScale)
      return manual('tax', locked ? undefined : t('monthlyPayroll.taxHint'));
    const calculated = xaf(proposal.tax);
    if (locked)
      return (
        <Line
          label={t('monthlyPayroll.tax')}
          hint={
            values.tax_manual
              ? t('monthlyPayroll.taxCorrected', { amount: calculated })
              : t('monthlyPayroll.taxBase', { law: row.taxScale.law, base: xaf(proposal.base) })
          }
          amount={fmt.amount(values.tax)}
        />
      );
    if (taxIsTyped(row, values))
      return (
        <>
          {manual('tax', t('monthlyPayroll.taxCorrected', { amount: calculated }))}
          <p className={ui.sheetNote}>
            <button
              type="button"
              className={ui.textButton}
              onClick={() => {
                switchTax(values.tax, false);
              }}
            >
              {t('monthlyPayroll.taxUseCalculated')}
            </button>
          </p>
        </>
      );
    return (
      <>
        <Line
          label={t('monthlyPayroll.tax')}
          hint={t('monthlyPayroll.taxBase', { law: row.taxScale.law, base: xaf(proposal.base) })}
          amount={fmt.amount(proposal.tax)}
        />
        <p className={ui.sheetNote}>
          {t('monthlyPayroll.taxNote')}{' '}
          <button
            type="button"
            className={ui.textButton}
            autoFocus={taxSwitched}
            onClick={() => {
              switchTax(proposal.tax, true);
            }}
          >
            {t('monthlyPayroll.taxCorrect')}
          </button>
        </p>
      </>
    );
  }

  function overtime(kind: OvertimeItem['kind']) {
    const items = row.overtime?.filter((o) => o.kind === kind) ?? [];
    const hours = includedHours(row, values, kind);
    if (!items.length && !some(hours)) return null;
    const excluded = values.excluded_overtime ?? [];
    const { input, setting } = rateOf[kind];
    return (
      <>
        <Line
          label={t(`monthlyPayroll.${kind}`)}
          hint={t('monthlyPayroll.overtimeHint', {
            hours,
            rate:
              row.rates?.[setting] === null
                ? t('monthlyPayroll.notSet')
                : t('monthlyPayroll.perHour', { amount: xaf(values[input]) }),
          })}
          amount={fmt.amount(overtimePay(row, values, kind))}
        />
        {items.map((o) => (
          <label className={ui.pick} key={o.revision}>
            <input
              type="checkbox"
              checked={!excluded.includes(o.revision)}
              onChange={(e) =>
                set({
                  ...values,
                  excluded_overtime: e.target.checked
                    ? excluded.filter((id) => id !== o.revision)
                    : [...excluded, o.revision],
                })
              }
            />
            <span>
              {fmt.date(o.date)}
              <small>
                {t('monthlyPayroll.incident')} #{o.incident}
              </small>
            </span>
            <strong>
              {o.hours} {'h'}
            </strong>
          </label>
        ))}
      </>
    );
  }

  return (
    <SidePanel
      title={
        <>
          {t('monthlyPayroll.reviewTitle', { period })}{' '}
          <span className={ui.reviewName}>{row.name}</span>
        </>
      }
      meta={
        <>
          <span>{row.code}</span>
          {(locked || !row.reviewedBy) && (
            <Status
              state={row.reviewed ? 'paid' : 'pending'}
              label={t(
                locked
                  ? 'monthlyPayroll.approved'
                  : row.reviewed
                    ? 'payrollUI.checked'
                    : 'monthlyPayroll.pending',
              )}
            />
          )}
          {row.reviewedBy && (
            <Status
              state="paid"
              label={t(row.reviewedBy.own ? 'payrollUI.checkedByYou' : 'payrollUI.checkedBy', {
                name: row.reviewedBy.author,
                date: fmt.dateTime(row.reviewedBy.at),
              })}
            />
          )}
          <span>
            {row.registered ? t('payroll.contract.title') : t('monthlyPayroll.unregistered')} ·{' '}
            {fmt.date(row.start)}
            {row.end && ' – ' + fmt.date(row.end)}
          </span>
        </>
      }
      closeLabel={t('monthlyPayroll.closeReview')}
      busy={pending}
      onClose={close}
      footer={
        <div className={ui.reviewFooter}>
          {children}
          <div className={ui.reviewNet} data-negative={compareDecimals(totals.net, '0') < 0}>
            <span>{t('monthlyPayroll.net')}</span>
            <strong>{xaf(totals.net)}</strong>
          </div>
          {locked ? (
            <Method method={values.method} />
          ) : (
            <>
              <fieldset className={ui.methodPicker} disabled={pending}>
                <legend>
                  {t('monthlyPayroll.method')} <span aria-hidden="true">*</span>
                </legend>
                {(['cash', 'transfer'] as const).map((method) => (
                  <button
                    key={method}
                    type="button"
                    aria-pressed={values.method === method}
                    onClick={() => set({ ...values, method })}
                  >
                    <Method method={method} />
                  </button>
                ))}
              </fieldset>
              <Button
                type="submit"
                form={formId}
                variant="primary"
                disabled={!values.method || pending}
              >
                <Icon name="check" size={16} />
                {t('monthlyPayroll.save')}
              </Button>
            </>
          )}
        </div>
      }
    >
      <form
        id={formId}
        className={ui.review}
        onSubmit={(e) => {
          e.preventDefault();
          if (!locked && !pending && values.method) submit(values);
        }}
      >
        {!locked && <ReviewNotices row={row} />}
        {!locked && unset.length > 0 && (
          <Notice variant="warning">
            {t('monthlyPayroll.unset', {
              list: unset.map((key) => t(`payrollSettings.short.${key}`)).join(', '),
            })}
          </Notice>
        )}
        <fieldset disabled={pending || locked}>
          <Sheet
            title={t('payrollUI.income')}
            total={{ label: t('monthlyPayroll.gross'), amount: fmt.amount(totals.gross) }}
          >
            <Line
              label={t('monthlyPayroll.salary')}
              hint={salaryHint}
              amount={fmt.amount(values.salary)}
            />
            {overtime('day_overtime')}
            {overtime('night_overtime')}
            {!locked && row.overtime && row.overtime.length > 0 && (
              <p className={ui.sheetNote}>
                {row.period &&
                  t('monthlyPayroll.overtimePeriod', {
                    since: fmt.date(row.period[0]),
                    until: fmt.date(row.period[1]),
                  })}{' '}
                {t('monthlyPayroll.excludedHint')}
              </p>
            )}
            {some(row.bonus) && (
              <Line
                label={t('monthlyPayroll.bonus')}
                hint={t('monthlyPayroll.fromIncidents')}
                amount={fmt.amount(row.bonus)}
              />
            )}
            {manual('extra', t('monthlyPayroll.extraHint'))}
            {manual('exempt', t('monthlyPayroll.exemptHint'))}
          </Sheet>
          <Sheet
            title={t('payrollUI.deductions')}
            total={{
              label: t('monthlyPayroll.totalDeductions'),
              amount: fmt.amount(totals.deductions),
            }}
          >
            {(['social', 'fund'] as const).map((key) => (
              <Line
                key={key}
                label={t(`monthlyPayroll.${key}`)}
                hint={percentHint(key)}
                amount={fmt.amount(values[key])}
              />
            ))}
            {some(row.deduction) && (
              <Line
                label={t('monthlyPayroll.deduction')}
                hint={t('monthlyPayroll.fromIncidents')}
                amount={fmt.amount(row.deduction)}
              />
            )}
            {row.loans.map((l) => (
              <label className={ui.pick} data-line key={l.id}>
                <input
                  type="checkbox"
                  checked={values.loan_ids?.includes(l.id) ?? false}
                  onChange={(e) => {
                    const ids = values.loan_ids ?? [];
                    set({
                      ...values,
                      loan_ids: e.target.checked ? [...ids, l.id] : ids.filter((id) => id !== l.id),
                    });
                  }}
                />
                <span>
                  {t('loans.loan')} #{l.id}
                  <small>
                    {t('loans.balance')} · {xaf(l.remaining)}
                  </small>
                </span>
                <strong>{fmt.amount(l.due)}</strong>
              </label>
            ))}
            {!locked && row.loans.length > 0 && <p className={ui.sheetNote}>{t('loans.defer')}</p>}
            {manual(
              'absence_cost',
              some(row.absence) || some(row.late)
                ? t('monthlyPayroll.absenceHint', { absence: row.absence, late: row.late })
                : undefined,
            )}
            {incomeTax()}
            {manual('other')}
          </Sheet>
          <Sheet title={t('payrollUI.employer')}>
            <Line
              label={t('monthlyPayroll.employer')}
              hint={percentHint('employer')}
              amount={fmt.amount(values.employer)}
            />
          </Sheet>
        </fieldset>
        {!locked && (
          <p className={ui.sheetNote}>
            {t('monthlyPayroll.verify')} {t('monthlyPayroll.computedNote')}
          </p>
        )}
      </form>
    </SidePanel>
  );
}
