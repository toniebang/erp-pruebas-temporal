import { type ReactNode, type SyntheticEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { ReportPeriod } from '../api/contract';
import { isValidIsoDate } from '../format/today';
import { useBusinessToday } from '../format/useBusinessToday';
import { Button } from './Button';
import { DateField } from './DateField';
import { DatePair } from './DatePair';
import { useInListBar } from './listBarContext';
import { SelectField } from './SelectField';
import styles from './PeriodFilter.module.css';
import { PERIOD_PRESETS, type PeriodPreset, presetPeriod } from './periodPresets';

export interface PeriodFilterProps {
  children?: ReactNode;
  value: ReportPeriod;
  onApply: (period: ReportPeriod) => void;
  /** Las fechas se pueden dejar vacías (sin límite por ese lado). */
  optional?: boolean;
  /**
   * Muestra los periodos rápidos (este mes, mes pasado, este trimestre, ejercicio
   * completo). Su valor es el ejercicio que contiene hoy, o null si no se conoce (se
   * usa el año natural).
   */
  presets?: { fiscalYear: ReportPeriod | null };
}

interface PeriodErrors {
  dateFrom?: string;
  dateTo?: string;
}

/**
 * Periodo de un informe o de una lista (fechas incluidas). Se aplica al pulsar el botón,
 * no al teclear: cada petición cuenta en el límite del servidor. Un periodo rápido se
 * aplica al pulsarlo (una sola petición) y rellena las fechas.
 */
export function PeriodFilter({
  children,
  value,
  onApply,
  optional = false,
  presets,
}: PeriodFilterProps) {
  const { t } = useTranslation();
  const inListBar = useInListBar();
  const today = useBusinessToday();
  const [dateFrom, setDateFrom] = useState(value.dateFrom);
  const [dateTo, setDateTo] = useState(value.dateTo);
  const [errors, setErrors] = useState<PeriodErrors>({});

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    const found: PeriodErrors = {};
    // DateField entrega '' solo si el campo está vacío; un texto que no es una fecha llega
    // tal cual y aquí no pasa, así que nunca se aplica como «sin límite».
    const check = (date: string) => (optional && date === '') || isValidIsoDate(date);
    if (!check(dateFrom)) found.dateFrom = t('period.errors.invalid');
    if (!check(dateTo)) found.dateTo = t('period.errors.invalid');
    if (!found.dateFrom && !found.dateTo && dateFrom !== '' && dateTo !== '' && dateFrom > dateTo) {
      found.dateTo = t('period.errors.order');
    }
    setErrors(found);
    if (found.dateFrom || found.dateTo) return;
    onApply({ dateFrom, dateTo });
  };

  const rangeOf = (preset: PeriodPreset) =>
    presetPeriod(preset, today, presets?.fiscalYear ?? null);
  const isApplied = (range: ReportPeriod) =>
    range.dateFrom === value.dateFrom && range.dateTo === value.dateTo;
  const applyPreset = (range: ReportPeriod) => {
    setDateFrom(range.dateFrom);
    setDateTo(range.dateTo);
    setErrors({});
    onApply(range);
  };

  const hint = optional ? t('period.optionalHint') : undefined;
  return (
    // data-wide-page: la página toma el ancho de las listas aunque no haya tabla
    // (AppLayout.module.css).
    <div className={styles.wrapper} data-wide-page="">
      <form className={styles.period} onSubmit={onSubmit} noValidate aria-label={t('period.label')}>
        <DatePair>
          <DateField
            label={t('period.from')}
            name="date_from"
            value={dateFrom}
            hint={hint}
            error={errors.dateFrom}
            onChange={setDateFrom}
          />
          <DateField
            label={t('period.to')}
            name="date_to"
            value={dateTo}
            hint={hint}
            error={errors.dateTo}
            onChange={setDateTo}
          />
        </DatePair>
        {children}
        <Button type="submit" className={styles.submit}>
          {t('period.apply')}
        </Button>
      </form>
      {presets && inListBar && (
        <SelectField
          label={t('period.presets.label')}
          value={PERIOD_PRESETS.find((preset) => isApplied(rangeOf(preset))) ?? ''}
          options={[
            { value: '', label: t('period.presets.custom') },
            ...PERIOD_PRESETS.map((preset) => ({
              value: preset,
              label: t(`period.presets.${preset}`),
            })),
          ]}
          onChange={(event) => {
            const preset = PERIOD_PRESETS.find((item) => item === event.target.value);
            if (preset) applyPreset(rangeOf(preset));
          }}
        />
      )}
      {presets && !inListBar && (
        <div role="group" aria-label={t('period.presets.label')} className={styles.presets}>
          {PERIOD_PRESETS.map((preset) => {
            const range = rangeOf(preset);
            return (
              <button
                key={preset}
                type="button"
                className={styles.preset}
                aria-pressed={isApplied(range)}
                onClick={() => applyPreset(range)}
              >
                {t(`period.presets.${preset}`)}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
