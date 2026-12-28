import {
  compareDecimals,
  lineAmount,
  monthlyBracketTax,
  subtractDecimals,
  sumDecimals,
} from '../format/decimalMath';
import {
  taxIsTyped,
  type Inputs,
  type OvertimeItem,
  type RateKey,
  type Slip,
} from '../api/monthly';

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

/** Un importe a medio escribir cuenta 0. */
const typed = (value: string) => (/^\d+(\.\d+)?$/.test(value) ? value : '0');

/** Ingresos sujetos a impuesto, como `monthly.taxable_income` del servidor. */
function taxableIncome(row: Slip, values: Inputs) {
  return sumDecimals([
    values.salary,
    overtimePay(row, values, 'day_overtime'),
    overtimePay(row, values, 'night_overtime'),
    row.bonus,
    typed(values.extra),
  ]);
}

/** Base e impuesto con la tabla del recibo, como `monthly.proposed_tax` del servidor.
 * Sin tabla no hay propuesta. */
export function proposedTax(row: Slip, values: Inputs) {
  if (!row.taxScale) return null;
  const net = subtractDecimals(
    taxableIncome(row, values),
    sumDecimals([typed(values.absence_cost), values.social, values.fund]),
  );
  const base = compareDecimals(net, '0') < 0 ? '0' : net;
  return { base, tax: monthlyBracketTax(base, row.taxScale.brackets) };
}

/** Totales mientras se revisa, con la fórmula de `monthly.totals` del servidor. */
export function liveTotals(row: Slip, values: Inputs) {
  const gross = sumDecimals([taxableIncome(row, values), typed(values.exempt)]);
  const tax = taxIsTyped(row, values) ? typed(values.tax) : (proposedTax(row, values)?.tax ?? '0');
  const deductions = sumDecimals([
    row.deduction,
    ...row.loans.filter((l) => values.loan_ids?.includes(l.id)).map((l) => l.due),
    typed(values.absence_cost),
    values.social,
    values.fund,
    tax,
    typed(values.other),
  ]);
  return { gross, deductions, net: subtractDecimals(gross, deductions) };
}
