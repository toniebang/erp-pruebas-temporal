import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { isApiError } from '../api/errors';
import {
  amountKeys,
  fetchPayrollSettings,
  savePayrollSettings,
  settingValues,
  type PayrollSettingsState,
  type SettingKey,
  type SettingValues,
} from '../api/payrollSettings';
import { useServices } from '../app/servicesContext';
import { useCompany } from '../company/useCompany';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { Notice } from '../components/Notice';
import { SidePanel } from '../components/SidePanel';
import { QueryBoundary } from '../components/QueryBoundary';
import { Table, type TableColumn } from '../components/Table';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import styles from './Employees.module.css';
import ui from './Payroll.module.css';
import {
  display,
  overWorkerCap,
  parseSetting,
  shiftMonth,
  WORKER_CAP,
  type ParsedSetting,
} from './payrollSettingsForm';

/** Primer mes admitido: el de hoy, o el siguiente al último aprobado si ya lo está. */
function firstAllowedMonth(state: PayrollSettingsState, thisMonth: string): string {
  const approved = state.lastApprovedMonth;
  return approved !== null && approved >= thisMonth ? shiftMonth(approved, 1) : thisMonth;
}

/** Ajustes de nómina en un panel lateral de Nómina mensual (sin entrada propia en el menú). */
export function PayrollSettingsPanel({ close }: { close: () => void }) {
  const { t } = useTranslation();
  const company = useCompany();
  const today = useBusinessToday();
  const thisMonth = today.slice(0, 7) + '-01';
  const { client } = useServices();
  const key = ['payroll', company.id, 'settings', thisMonth];
  const query = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => fetchPayrollSettings(client, thisMonth, signal),
    gcTime: 0,
  });
  return (
    <SidePanel
      title={t('payrollSettings.title')}
      meta={t('payrollSettings.intro')}
      closeLabel={t('payrollSettings.close')}
      onClose={close}
    >
      <Notice variant="warning">{t('payrollSettings.unverified')}</Notice>
      <QueryBoundary
        query={query}
        loadingText={t('payrollSettings.loading')}
        errorTitle={t('payrollSettings.loadError')}
      >
        {(state) => (
          <Settings
            key={state.version}
            state={state}
            thisMonth={thisMonth}
            admin={company.role === 'admin'}
            queryKey={key}
          />
        )}
      </QueryBoundary>
    </SidePanel>
  );
}

function Settings({
  state,
  thisMonth,
  admin,
  queryKey,
}: {
  state: PayrollSettingsState;
  thisMonth: string;
  admin: boolean;
  queryKey: string[];
}) {
  const { t } = useTranslation();
  const fmt = useFormat();
  const { client } = useServices();
  const cache = useQueryClient();
  const initial = state.current ?? state.suggested;
  const minMonth = firstAllowedMonth(state, thisMonth);
  const [month, setMonth] = useState(minMonth);
  const [texts, setTexts] = useState<Record<SettingKey, string>>(
    () =>
      Object.fromEntries(
        settingValues.map((k) => {
          const value = initial[k];
          return [k, value === null ? '' : display(k, value, fmt.locale)];
        }),
      ) as Record<SettingKey, string>,
  );
  const [touched, setTouched] = useState(false);
  const save = useMutation({
    mutationKey: queryKey,
    mutationFn: (body: SettingValues) =>
      savePayrollSettings(client, {
        ...body,
        effective_from: month,
        expected_version: state.version,
      }),
    gcTime: 0,
    retry: false,
    onSuccess: () => cache.invalidateQueries({ queryKey }),
  });
  const parsed = Object.fromEntries(
    settingValues.map((k) => [k, parseSetting(k, texts[k])]),
  ) as Record<SettingKey, ParsedSetting>;
  const invalid = settingValues.some((k) => !parsed[k].ok);
  const social = parsed.social_rate,
    fund = parsed.fund_rate;
  const overCap = social.ok && fund.ok && overWorkerCap(social.value, fund.value);
  const conflict = save.isError && isApiError(save.error) && save.error.status === 409;
  const period = (value: string) => fmt.month(value);

  const submit = () => {
    setTouched(true);
    if (invalid || save.isPending) return;
    const body = {} as SettingValues;
    for (const k of settingValues) {
      const item = parsed[k];
      body[k] = item.ok ? item.value : null;
    }
    save.mutate(body);
  };

  const columns: TableColumn<(typeof state.history)[number]>[] = [
    {
      key: 'from',
      header: t('payrollSettings.from'),
      render: (row) => period(row.effectiveFrom),
    },
    ...settingValues.map((k) => ({
      key: k,
      header: t(`payrollSettings.short.${k}`),
      numeric: true,
      render: (row: (typeof state.history)[number]) =>
        shown(k, row[k], fmt, t('payrollSettings.notSet')),
    })),
    {
      key: 'author',
      header: t('payrollSettings.author'),
      render: (row) => (
        <span>
          {row.author}
          <br />
          <span className="num">{fmt.dateTime(row.createdAt)}</span>
        </span>
      ),
    },
  ];

  return (
    <>
      <div className={ui.panel}>
        <h2>
          {state.current
            ? t('payrollSettings.current', { month: period(state.current.effectiveFrom) })
            : t('payrollSettings.none')}
        </h2>
        {state.current ? (
          <dl className={ui.values}>
            {settingValues.map((k) => (
              <span key={k}>
                <span>{t(`payrollSettings.fields.${k}`)}</span>
                <strong className="num">
                  {shown(k, state.current?.[k] ?? null, fmt, t('payrollSettings.notSet'))}
                </strong>
              </span>
            ))}
          </dl>
        ) : (
          <p>{t(admin ? 'payrollSettings.noneAdmin' : 'payrollSettings.noneReader')}</p>
        )}
      </div>

      {admin && (
        <form
          className={[styles.form, ui.panel].join(' ')}
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
          noValidate
        >
          <h2>{t('payrollSettings.newVersion')}</h2>
          {!state.current && <Notice>{t('payrollSettings.suggested')}</Notice>}
          <div className={ui.toolbar}>
            <span>{t('payrollSettings.from')}</span>
            <div className={ui.period}>
              <button
                type="button"
                className={styles.incidentAction}
                disabled={save.isPending || month <= minMonth}
                aria-label={t('payrollSettings.prev')}
                onClick={() => setMonth(shiftMonth(month, -1))}
              >
                <Icon name="chevronLeft" />
              </button>
              <strong>
                <Icon name="calendar" size={16} />
                {period(month)}
              </strong>
              <button
                type="button"
                className={styles.incidentAction}
                disabled={save.isPending || month.startsWith('9999-12')}
                aria-label={t('payrollSettings.next')}
                onClick={() => setMonth(shiftMonth(month, 1))}
              >
                <Icon name="chevronRight" />
              </button>
            </div>
          </div>
          {state.lastApprovedMonth && (
            <p className={ui.historyHeading}>
              {t('payrollSettings.approvedLimit', { month: period(state.lastApprovedMonth) })}
            </p>
          )}
          <div className={styles.grid}>
            {settingValues.map((k) => (
              <Field
                key={k}
                label={t(`payrollSettings.fields.${k}`)}
                suffix={amountKeys.includes(k) ? 'XAF' : '%'}
                inputMode={amountKeys.includes(k) ? 'numeric' : 'decimal'}
                maxLength={amountKeys.includes(k) ? 18 : 7}
                value={texts[k]}
                hint={t(`payrollSettings.hints.${k}`)}
                error={
                  touched && !parsed[k].ok
                    ? t(
                        amountKeys.includes(k)
                          ? 'payrollSettings.badAmount'
                          : 'payrollSettings.badRate',
                      )
                    : null
                }
                onChange={(e) => setTexts({ ...texts, [k]: e.target.value })}
              />
            ))}
          </div>
          {overCap && (
            <Notice variant="warning">
              {t('payrollSettings.workerCap', {
                cap: display('social_rate', WORKER_CAP, fmt.locale),
              })}
            </Notice>
          )}
          {conflict && <Notice variant="error">{t('payrollSettings.conflict')}</Notice>}
          {save.isError && !conflict && (
            <ApiErrorNotice error={save.error} title={t('payrollSettings.error')} />
          )}
          <div className={styles.actions}>
            {conflict ? (
              <Button onClick={() => void cache.invalidateQueries({ queryKey })}>
                <Icon name="refresh" size={16} />
                {t('payrollSettings.reload')}
              </Button>
            ) : (
              <Button type="submit" variant="primary" disabled={save.isPending}>
                {t(save.isPending ? 'payrollSettings.saving' : 'payrollSettings.save')}
              </Button>
            )}
          </div>
        </form>
      )}

      <div className={ui.panel}>
        <h2>{t('payrollSettings.history')}</h2>
        {state.history.length === 0 ? (
          <p>{t('payrollSettings.noHistory')}</p>
        ) : (
          <Table
            caption={t('payrollSettings.history')}
            hideCaption
            columns={columns}
            rows={state.history}
            rowKey={(row) => String(row.id)}
          />
        )}
      </div>
    </>
  );
}

function shown(
  key: SettingKey,
  value: string | null,
  fmt: ReturnType<typeof useFormat>,
  notSet: string,
): string {
  if (value === null) return notSet;
  if (amountKeys.includes(key)) return `${fmt.amount(value)} XAF`;
  return `${display(key, value, fmt.locale)} %`;
}
