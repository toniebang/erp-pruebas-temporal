/**
 * Pruebas de ataque de las tarjetas de cifras (commit 1cfdfae): importes enormes,
 * negativos y con muchos decimales se muestran exactos (sin pasar por `number`).
 */
import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { parseLedger, parseTrialBalance } from '../api/accountReports';
import '../i18n';
import { balance, ledger } from './reportFixtures';
import { BalanceKpis, LedgerKpis } from './ReportKpis';

const period = { dateFrom: '2026-01-01', dateTo: '2026-06-30' };
const filters = { ...period, includeZero: false, maxLevel: null };
const LEDGER_QUERY = { ...period, code: '5', page: 1 };

function card(list: HTMLElement, label: string) {
  const item = within(list)
    .getAllByRole('listitem')
    .find((li) => li.textContent.startsWith(label));
  if (!item) throw new Error(`Sin tarjeta «${label}»`);
  return item;
}

// Más cifras de las que un `number` representa sin perder (2^53 ≈ 9,007e15).
const HUGE = '123456789012345678901234567';
const HUGE_ES = '123.456.789.012.345.678.901.234.567';

describe('tarjetas del balance: importes extremos', () => {
  const base = parseTrialBalance(balance, filters, 'XAF');

  it('totales enormes iguales: exactos y «Cuadrado»', () => {
    render(
      <BalanceKpis
        report={{
          ...base,
          accountsWithMovement: Number.MAX_SAFE_INTEGER,
          totals: {
            ...base.totals,
            closingDebit: HUGE,
            closingCredit: HUGE,
            periodDebit: HUGE,
            periodCredit: HUGE,
          },
        }}
      />,
    );
    const list = screen.getByRole('list', { name: 'Resumen del balance' });
    expect(card(list, 'Cuentas con movimiento')).toHaveTextContent('9.007.199.254.740.991');
    expect(card(list, 'Total deudor')).toHaveTextContent(`${HUGE_ES} XAF`);
    expect(card(list, 'Total acreedor')).toHaveTextContent(`${HUGE_ES} XAF`);
    expect(card(list, 'Cuadre del balance')).toHaveTextContent('Cuadrado');
  });

  it('una diferencia de una unidad entre importes enormes se ve (no se redondea a 0)', () => {
    render(
      <BalanceKpis
        report={{
          ...base,
          totals: {
            ...base.totals,
            closingDebit: '9007199254740993',
            closingCredit: '9007199254740992',
          },
        }}
      />,
    );
    expect(screen.getByText('Descuadre: 1 XAF')).toBeVisible();
  });

  it('diferencia de céntimos en EUR con importes enormes', () => {
    render(
      <BalanceKpis
        report={{
          ...base,
          currency: 'EUR',
          totals: {
            ...base.totals,
            closingDebit: '99999999999999999999.01',
            closingCredit: '99999999999999999999.00',
            periodDebit: '0',
            periodCredit: '0',
          },
        }}
      />,
    );
    const list = screen.getByRole('list', { name: 'Resumen del balance' });
    expect(card(list, 'Total deudor')).toHaveTextContent('99.999.999.999.999.999.999,01');
    expect(screen.getByText('Descuadre: 0,01 EUR')).toBeVisible();
  });

  it('totales negativos (periodo con solo stornos) llevan su signo', () => {
    render(
      <BalanceKpis
        report={{
          ...base,
          totals: {
            ...base.totals,
            periodDebit: '-500',
            periodCredit: '-500',
            closingDebit: '-1234567890123456789',
            closingCredit: '-1234567890123456789',
          },
        }}
      />,
    );
    const list = screen.getByRole('list', { name: 'Resumen del balance' });
    expect(card(list, 'Total deudor')).toHaveTextContent(/[-−]1\.234\.567\.890\.123\.456\.789 XAF/);
    expect(card(list, 'Cuadre del balance')).toHaveTextContent('Cuadrado');
  });

  it('el contrato rechaza un recuento que no es un entero seguro', () => {
    for (const value of [2 ** 53, 1e21, 1.5, Number.NaN, '7', null]) {
      expect(() =>
        parseTrialBalance({ ...balance, accounts_with_movement: value }, filters, 'XAF'),
      ).toThrow();
    }
  });
});

describe('tarjetas del mayor: importes extremos', () => {
  it('Debe, Haber y saldo final enormes y negativos, exactos', () => {
    const base = parseLedger(ledger, LEDGER_QUERY, 'XAF');
    render(
      <LedgerKpis
        ledger={{
          ...base,
          totals: { debit: HUGE, credit: '123456789012345678901234568' },
          closingBalance: '-1',
        }}
      />,
    );
    const list = screen.getByRole('list', { name: 'Resumen del mayor' });
    expect(card(list, 'Total Debe')).toHaveTextContent(`${HUGE_ES} XAF`);
    expect(card(list, 'Total Haber')).toHaveTextContent('123.456.789.012.345.678.901.234.568 XAF');
    expect(card(list, 'Saldo final')).toHaveTextContent(/[-−]1 XAF$/);
  });

  it('saldo final negativo enorme con decimales en EUR', () => {
    const base = parseLedger(ledger, LEDGER_QUERY, 'XAF');
    render(
      <LedgerKpis
        ledger={{
          ...base,
          currency: 'EUR',
          totals: { debit: '0.01', credit: '0' },
          closingBalance: '-98765432109876543210.99',
        }}
      />,
    );
    const list = screen.getByRole('list', { name: 'Resumen del mayor' });
    expect(card(list, 'Total Debe')).toHaveTextContent('0,01 EUR');
    expect(card(list, 'Saldo final')).toHaveTextContent(
      /[-−]98\.765\.432\.109\.876\.543\.210,99 EUR$/,
    );
  });
});
