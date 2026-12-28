import { cleanup, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { Inputs, Slip } from '../api/monthly';
import { monthlyBracketTax } from '../format/decimalMath';
import { json, meFor } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';
import { liveTotals, proposedTax } from './reviewHours';

const brackets = [
  ['1400000', '10'],
  ['5000000', '15'],
  ['12500000', '20'],
  ['20000000', '25'],
] as const;
const taxScale = { law: '1/2024', brackets: brackets.map(([from, rate]) => ({ from, rate })) };

/** [base del mes, impuesto según `income_tax.monthly_tax` redondeado en Python]. */
const PYTHON_VECTORS = [
  ['0', '0'],
  ['116666', '0'],
  ['116667', '0'],
  ['116672', '1'],
  ['285000', '16833'],
  ['310000', '19333'],
  ['416666', '30000'],
  ['416667', '30000'],
  ['1041666', '123750'],
  ['1041667', '123750'],
  ['1666666', '248750'],
  ['1666667', '248750'],
  ['1766667', '273750'],
  ['99999999999999', '24999999832083'],
  ['1458253', '207067'],
  ['732707', '77406'],
  ['1756009', '271086'],
  ['2830217', '539638'],
  ['302527', '18586'],
  ['403819', '28715'],
  ['416670', '30001'], // 30.000,50: la mitad sube
] as const;

describe('impuesto por tramos (Ley 1/2024)', () => {
  it.each(PYTHON_VECTORS)('con una base de %s da %s, como el servidor', (base, tax) => {
    expect(monthlyBracketTax(base, taxScale.brackets)).toBe(tax);
  });

  const slip = { bonus: '0', deduction: '0', loans: [], overtime: [], taxScale } as unknown as Slip;
  const inputs = (extra: Partial<Inputs> = {}) =>
    ({
      salary: '300000',
      day_rate: '0',
      night_rate: '0',
      extra: '0',
      exempt: '0',
      absence_cost: '0',
      social: '13500',
      fund: '1500',
      tax: '0',
      other: '0',
      ...extra,
    }) as Inputs;

  it('lo exento no entra en la base; lo sujeto sí, y las ausencias la reducen', () => {
    expect(proposedTax(slip, inputs({ exempt: '25000' }))).toEqual({
      base: '285000',
      tax: '16833',
    });
    expect(proposedTax(slip, inputs({ extra: '25000' }))?.tax).toBe('19333');
    expect(proposedTax(slip, inputs({ absence_cost: '30000' }))?.tax).toBe('13833');
    expect(proposedTax(slip, inputs({ absence_cost: '400000' }))).toEqual({ base: '0', tax: '0' });
  });

  it('los totales usan el calculado, salvo corrección a mano', () => {
    expect(liveTotals(slip, inputs({ exempt: '25000' })).net).toBe('293167');
    expect(liveTotals(slip, inputs({ tax: '30000', tax_manual: true })).net).toBe('255000');
  });

  it('un recibo sin tabla no propone nada y usa lo escrito', () => {
    const old = { ...slip, taxScale: null };
    expect(proposedTax(old, inputs())).toBeNull();
    expect(liveTotals(old, inputs({ tax: '5000' })).net).toBe('280000');
  });
});

const row = {
  id: 1,
  changes: [],
  manual_by: null,
  reviewed_by: null,
  paid: '0',
  payment_version: 0,
  reviewed: false,
  inputs: { salary: '300000', social: '13500', fund: '1500', tax: '16833', method: 'cash' },
  source: {
    name: 'Persona ficticia',
    code: 'EM1',
    base: '300000',
    start: '2025-01-01',
    end: '',
    registered: false,
    day_overtime: '0',
    night_overtime: '0',
    absence: '0',
    late: '0',
    bonus: '0',
    deduction: '0',
    tax_scale: { law: '1/2024', brackets },
  },
  gross: '300000',
  deductions: '31833',
  net: '268167',
};

async function openReview(slip: object = row, approved = false) {
  const user = userEvent.setup();
  const sent: Record<string, unknown>[] = [];
  const totals = { gross: '300000', deductions: '31833', net: '268167' };
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json({ ...meFor('1'), role: 'hr' }),
      '/payroll/monthly/': () =>
        json({
          count: 1,
          employees: 1,
          paid: '0',
          results: [slip],
          next: null,
          previous: null,
          approved,
          reviewed: approved ? 1 : 0,
          own_reviews: 0,
          version: 1,
          totals,
        }),
      '/payroll/monthly/1/review/': (req) => {
        sent.push(JSON.parse(req.body ?? 'null') as Record<string, unknown>);
        return json(row);
      },
    },
    '/payroll/monthly',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: row.source.name }));
  return { user, sent, dialog: within(screen.getByRole('dialog')) };
}

describe('impuesto en la revisión del recibo', () => {
  it('lo propone, se actualiza con los importes y no se envía', async () => {
    const { user, sent, dialog } = await openReview();
    expect(dialog.getByText(/Ley 1\/2024 · Base del mes: 285.000 XAF/)).toBeInTheDocument();
    expect(dialog.queryByLabelText('Impuesto sobre la renta')).not.toBeInTheDocument();
    const extra = dialog.getByLabelText('Otros ingresos');
    await user.clear(extra);
    await user.type(extra, '25000');
    expect(dialog.getByText('19.333')).toBeInTheDocument();
    expect(dialog.getByText('290.667 XAF')).toBeInTheDocument();
    await user.click(dialog.getByRole('button', { name: 'Guardar revisión' }));
    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]).toMatchObject({ extra: '25000', method: 'cash' });
    expect(sent[0]).not.toHaveProperty('tax');
  });

  it('se corrige a mano con el teclado en el campo, y se puede volver al calculado', async () => {
    const { user, sent, dialog } = await openReview();
    await user.click(dialog.getByRole('button', { name: 'Corregir a mano' }));
    const field = dialog.getByLabelText('Impuesto sobre la renta');
    expect(field).toHaveFocus();
    expect(field).toHaveValue('16833');
    await user.clear(field);
    await user.type(field, '30000');
    expect(dialog.getByText('Corregido a mano. El calculado es 16.833 XAF.')).toBeInTheDocument();
    expect(dialog.getByText('255.000 XAF')).toBeInTheDocument();
    await user.click(dialog.getByRole('button', { name: 'Usar el impuesto calculado' }));
    expect(dialog.getByRole('button', { name: 'Corregir a mano' })).toHaveFocus();
    expect(dialog.getByText('268.167 XAF')).toBeInTheDocument();
    await user.click(dialog.getByRole('button', { name: 'Corregir a mano' }));
    await user.click(dialog.getByRole('button', { name: 'Guardar revisión' }));
    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]).toMatchObject({ tax: '16833' });
    expect(sent[0]).not.toHaveProperty('tax_manual');
  });

  it('la lista señala el impuesto corregido, y solo ese', async () => {
    const corrected = { ...row, inputs: { ...row.inputs, tax: '0', tax_manual: true } };
    await openReview(corrected);
    expect(screen.getByText('Impuesto corregido a mano')).toBeInTheDocument();
    cleanup();
    await openReview();
    expect(screen.queryByText('Impuesto corregido a mano')).not.toBeInTheDocument();
  });

  it('avisa de un impuesto corregido a cero en una revisión anterior', async () => {
    const { dialog } = await openReview({
      ...row,
      inputs: { ...row.inputs, tax: '0', tax_manual: true },
      manual_by: { author: 'ana@example.com', at: '2026-12-26T05:40:00Z' },
    });
    expect(dialog.getByText(/ana@example.com.*Impuesto sobre la renta 0 XAF/)).toBeInTheDocument();
  });

  it('un recibo sin tabla se rellena a mano e indica cómo tener el cálculo', async () => {
    const source: Record<string, unknown> = { ...row.source };
    delete source['tax_scale'];
    const { user, sent, dialog } = await openReview({ ...row, source });
    expect(dialog.getByLabelText('Impuesto sobre la renta')).toHaveValue('16833');
    expect(dialog.getByText(/pulsa «Recalcular»/)).toBeInTheDocument();
    await user.click(dialog.getByRole('button', { name: 'Guardar revisión' }));
    await waitFor(() => {
      expect(sent[0]).toMatchObject({ tax: '16833' });
    });
  });

  it('en un mes aprobado se lee cómo se calculó, sin poder cambiarlo', async () => {
    const zeros = { day_rate: '0', night_rate: '0', extra: '0', exempt: '0', absence_cost: '0' };
    const inputs = { ...zeros, ...row.inputs, other: '0', employer: '67500' };
    const { dialog } = await openReview({ ...row, inputs, reviewed: true }, true);
    expect(dialog.getByText('16.833')).toBeInTheDocument();
    expect(dialog.getByText(/Por tramos, Ley 1\/2024/)).toBeInTheDocument();
    expect(dialog.queryByRole('button', { name: 'Corregir a mano' })).not.toBeInTheDocument();
  });
});
