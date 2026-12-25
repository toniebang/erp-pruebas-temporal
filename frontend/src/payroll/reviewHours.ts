import { lineAmount, subtractDecimals, sumDecimals } from '../format/decimalMath';
import type { Inputs, OvertimeItem, RateKey, Slip } from '../api/monthly';

/** Horas de un tipo que entran en el recibo: las ofrecidas menos las excluidas. */
export function includedHours(row: Slip, values: Inputs, kind: OvertimeItem['kind']) {
  if (!row.overtime) return kind === 'day_overtime' ? row.day : row.night; // antes de D-233
  const excluded = values.excluded_overtime ?? [];
  return sumDecimals(
    row.overtime
      .filter((o) => o.kind === kind && !excluded.includes(o.revision))
      .map((o) => o.hours),
  );
}

/** Ajustes que este recibo necesita y están sin configurar: cuentan 0 y solo se avisa. */
export function unsetRates(row: Slip, values: Inputs): RateKey[] {
  const rates = row.rates;
  if (!rates) return [];
  const needed: RateKey[] = [];
  if (includedHours(row, values, 'day_overtime') !== '0') needed.push('day_overtime_rate');
  if (includedHours(row, values, 'night_overtime') !== '0') needed.push('night_overtime_rate');
  needed.push('social_rate', 'fund_rate', 'employer_rate');
  return needed.filter((key) => rates[key] === null);
}

/** Importe de las horas extra de un tipo, redondeado como `monthly.overtime` del servidor. */
export function overtimePay(row: Slip, values: Inputs, kind: OvertimeItem['kind']) {
  const rate = kind === 'day_overtime' ? values.day_rate : values.night_rate;
  return lineAmount(includedHours(row, values, kind), rate, '0', 0);
}

/** Totales mientras se revisa, con la fórmula de `monthly.totals` del servidor. Un importe
 * a medio escribir cuenta 0. */
export function liveTotals(row: Slip, values: Inputs) {
  const typed = (value: string) => (/^\d+(\.\d+)?$/.test(value) ? value : '0');
  const gross = sumDecimals([
    values.salary,
    overtimePay(row, values, 'day_overtime'),
    overtimePay(row, values, 'night_overtime'),
    row.bonus,
    typed(values.extra),
    typed(values.exempt),
  ]);
  const deductions = sumDecimals([
    row.deduction,
    ...row.loans.filter((l) => values.loan_ids?.includes(l.id)).map((l) => l.due),
    typed(values.absence_cost),
    values.social,
    values.fund,
    typed(values.tax),
    typed(values.other),
  ]);
  return { gross, deductions, net: subtractDecimals(gross, deductions) };
}
