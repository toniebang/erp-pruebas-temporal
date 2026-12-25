import { fireEvent, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect } from 'vitest';
import { parseLedger, parseTrialBalance } from '../api/accountReports';
import { ContractError } from '../api/contract';
import { formatDate } from '../format/date';
import { json, ME_BODY } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';
import { period, balance, line, ledger, row, totals } from './reportFixtures';

const routes = {
  '/auth/refresh/': () => json({ access: 'R1' }),
  '/me/': () => json({ ...ME_BODY, today: period.dateTo, role: 'viewer' }),
  '/accounting/fiscal-years/': () => json({ count: 0, next: null, results: [] }),
};
const ledgerPath = '/accounting/reports/ledger/';
const balancePath = '/accounting/reports/trial-balance/';

describe('informes por cuenta', () => {
  it('el lector pasa del balance al mayor y al asiento con el periodo del servidor', async () => {
    const user = userEvent.setup();
    const { requests } = renderApp(
      { ...routes, [balancePath]: () => json(balance), [ledgerPath]: () => json(ledger) },
      '/trial-balance',
    );
    const table = await screen.findByRole('table');
    expect(screen.getByLabelText('Hasta')).toHaveValue(formatDate(period.dateTo, 'es-GQ'));
    const total = within(table).getByRole('row', { name: /Total general/ });
    expect(within(total).getAllByText('75.000')).toHaveLength(4);
    expect(within(table).getByText('Desactivada')).toBeVisible();
    await user.click(within(table).getByRole('link', { name: '5 Tesorería' }));
    const entry = await screen.findByRole('link', { name: line.entry_number });
    expect(entry).toHaveAttribute('href', '/entries/4');
    expect(
      requests.some((r) =>
        r.url.includes('date_from=2026-01-01&date_to=2026-06-30&account_code=5&page=1'),
      ),
    ).toBe(true);
    expect(screen.getByText('Incluye las subcuentas.')).toBeVisible();
  });
  it('aplica filtros juntos y muestra la advertencia de ejercicios pendientes', async () => {
    const user = userEvent.setup();
    const { requests } = renderApp(
      {
        ...routes,
        [balancePath]: (r) =>
          json(
            r.url.includes('max_level=1')
              ? {
                  ...balance,
                  max_level: 1,
                  include_zero: true,
                  rows: balance.rows.slice(0, 2),
                  warning: 'Aviso',
                  prior_year_result_balance: '-3500',
                }
              : balance,
          ),
      },
      '/trial-balance',
    );
    await screen.findByRole('table');
    await user.selectOptions(
      screen.getByRole('combobox', { name: 'Máximo de dígitos del código' }),
      '1',
    );
    await user.click(screen.getByRole('checkbox'));
    expect(requests.filter((r) => r.url.includes(balancePath))).toHaveLength(1);
    await user.click(screen.getByText('Ver periodo'));
    expect(await screen.findByText(/ejercicios anteriores sin cerrar/)).toHaveTextContent(
      '-3.500 XAF',
    );
    expect(screen.queryByText('Caja')).not.toBeInTheDocument();
  });
  it('evita enviar filtros inválidos y permite consultar una cuenta sin movimientos', async () => {
    const { requests } = renderApp(
      {
        ...routes,
        [ledgerPath]: () =>
          json({
            ...ledger,
            results: [],
            count: 0,
            opening_balance: '75000',
            totals: { debit: '0', credit: '0' },
          }),
      },
      '/ledger',
    );
    const input = await screen.findByRole('combobox', { name: 'Cuenta del mayor' });
    fireEvent.click(screen.getByText('Ver periodo'));
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(requests.some((r) => r.url.includes(ledgerPath))).toBe(false);
    fireEvent.change(input, { target: { value: '5' } });
    fireEvent.click(screen.getByText('Ver periodo'));
    expect(await screen.findByText('Saldo anterior')).toBeVisible();
    expect(within(screen.getByRole('table')).getAllByText('75.000')).toHaveLength(2);
  });
  it('la página siguiente conserva los totales y el saldo acumulado del servidor', async () => {
    const user = userEvent.setup();
    const data = {
      ...ledger,
      count: 2,
      page_size: 1,
      num_pages: 2,
      totals: { debit: '75000', credit: '15000' },
      closing_balance: '60000',
    };
    renderApp(
      {
        ...routes,
        [ledgerPath]: (r) =>
          json(
            r.url.includes('page=2')
              ? {
                  ...data,
                  page: 2,
                  results: [
                    { ...line, debit: '0', credit: '15000', balance: '60000', description: 'Pago' },
                  ],
                }
              : data,
          ),
      },
      '/ledger?account_code=5',
    );
    await user.click(await screen.findByRole('button', { name: 'Página siguiente' }));
    expect(await screen.findByText('Pago')).toBeVisible();
    expect(screen.queryByText('Saldo anterior')).not.toBeInTheDocument();
    const table = screen.getByRole('table');
    expect(within(table).getAllByText('60.000')).toHaveLength(2);
    expect(within(table).getByText('75.000')).toBeVisible();
  });
  it('rechaza respuestas de otro periodo, cuenta, moneda o con saldos incoherentes', () => {
    const q = { ...period, code: '5', page: 1 };
    for (const change of [
      { currency: 'EUR' },
      { date_to: '2026-01-01' },
      { closing_balance: '1' },
      { page: 2 },
      { results: [{ ...line, account_code: '41' }] },
      { results: [{ ...line, balance: '12' }] },
    ])
      expect(() => parseLedger({ ...ledger, ...change }, q, 'XAF')).toThrow(ContractError);
    const filters = { ...period, includeZero: false, maxLevel: null };
    for (const change of [
      { max_level: 3 },
      { rows: [row, row] },
      { totals: { ...totals, closing_credit: '0' } },
      { rows: [{ ...row, opening_credit: 1 }] },
    ])
      expect(() => parseTrialBalance({ ...balance, ...change }, filters, 'XAF')).toThrow(
        ContractError,
      );
  });
});

it('destaca las cuentas de tesorería sin recortar el balance', async () => {
  renderApp({ ...routes, [balancePath]: () => json(balance) }, '/trial-balance?kpi=treasury');
  const table = await screen.findByRole('table');
  expect(within(table).getByText('Caja').closest('[data-focused]')).not.toBeNull();
  expect(within(table).getByText('Terceros').closest('[data-focused]')).toBeNull();
  expect(within(table).getByRole('row', { name: /Total general/ })).toBeVisible();
});
