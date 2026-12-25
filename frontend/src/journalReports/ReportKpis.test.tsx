/**
 * Tarjetas de cifras del balance de comprobación y del libro mayor: valores del
 * servidor (no sumas de la tabla), sello de cuadre, paginación, vacío, carga e idiomas.
 */
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { parseTrialBalance } from '../api/accountReports';
import { ContractError } from '../api/contract';
import i18n from '../i18n';
import { json, ME_BODY } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';
import { balance, ledger, line, period } from './reportFixtures';
import { BalanceKpis } from './ReportKpis';

const routes = {
  '/auth/refresh/': () => json({ access: 'R1' }),
  '/me/': () => json({ ...ME_BODY, today: period.dateTo, role: 'viewer' }),
  '/accounting/fiscal-years/': () => json({ count: 0, next: null, results: [] }),
};
const ledgerPath = '/accounting/reports/ledger/';
const balancePath = '/accounting/reports/trial-balance/';
const filters = { ...period, includeZero: false, maxLevel: null };
const zeroTotals = {
  opening_debit: '0',
  opening_credit: '0',
  period_debit: '0',
  period_credit: '0',
  closing_debit: '0',
  closing_credit: '0',
};

function card(list: HTMLElement, label: string | RegExp) {
  const item = within(list)
    .getAllByRole('listitem')
    .find((li) => li.textContent && new RegExp(label).test(li.textContent));
  if (!item) throw new Error(`Sin tarjeta «${String(label)}»`);
  return item;
}

describe('tarjetas del balance de comprobación', () => {
  it('muestra cuentas con movimiento, totales deudor y acreedor del servidor y «Cuadrado»', async () => {
    renderApp(
      { ...routes, [balancePath]: () => json({ ...balance, accounts_with_movement: 1234 }) },
      '/trial-balance',
    );
    await screen.findByRole('table');
    const list = screen.getByRole('list', { name: 'Resumen del balance' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(4);
    // 1.234 viene de accounts_with_movement, no del número de filas (3).
    expect(card(list, 'Cuentas con movimiento')).toHaveTextContent('Cuentas con movimiento1.234');
    expect(card(list, 'Total deudor')).toHaveTextContent('Total deudor75.000 XAF');
    expect(card(list, 'Total acreedor')).toHaveTextContent('Total acreedor75.000 XAF');
    expect(card(list, 'Cuadrado')).toHaveTextContent('Cuadre del balance: Cuadrado');
  });

  it('con la tabla vacía las tarjetas siguen a la vista con 0', async () => {
    renderApp(
      {
        ...routes,
        [balancePath]: () =>
          json({ ...balance, rows: [], totals: zeroTotals, accounts_with_movement: 0 }),
      },
      '/trial-balance',
    );
    expect(
      await screen.findByText('No hay cuentas para este periodo y estos filtros.'),
    ).toBeVisible();
    const list = screen.getByRole('list', { name: 'Resumen del balance' });
    expect(card(list, 'Cuentas con movimiento')).toHaveTextContent(/movimiento0$/);
    expect(card(list, 'Total deudor')).toHaveTextContent('Total deudor0 XAF');
    expect(card(list, 'Total acreedor')).toHaveTextContent('Total acreedor0 XAF');
    expect(card(list, 'Cuadrado')).toBeVisible();
  });

  it('en francés y en inglés', async () => {
    await i18n.changeLanguage('fr');
    try {
      const view = renderApp({ ...routes, [balancePath]: () => json(balance) }, '/trial-balance');
      await screen.findByRole('table');
      const list = screen.getByRole('list', { name: 'Synthèse de la balance' });
      expect(card(list, 'Comptes mouvementés')).toHaveTextContent(/2$/);
      expect(card(list, 'Total débiteur')).toHaveTextContent(/75\s000\sXAF$/);
      expect(card(list, 'Total créditeur')).toBeVisible();
      expect(card(list, 'Équilibré')).toHaveTextContent('Équilibre de la balance: Équilibré');
      view.unmount();
      await i18n.changeLanguage('en');
      renderApp({ ...routes, [balancePath]: () => json(balance) }, '/trial-balance');
      await screen.findByRole('table');
      const en = screen.getByRole('list', { name: 'Trial balance summary' });
      expect(card(en, 'Accounts with activity')).toBeVisible();
      expect(card(en, 'Total debit balance')).toHaveTextContent(/75,000\sXAF$/);
      expect(card(en, 'Total credit balance')).toBeVisible();
      expect(card(en, 'Balanced')).toBeVisible();
    } finally {
      await i18n.changeLanguage('es');
    }
  });

  it('el sello de descuadre dice la diferencia exacta de los saldos finales', () => {
    // El contrato rechaza hoy un balance descuadrado (no llega a la pantalla); el sello
    // se comprueba sobre el componente con unos totales forzados.
    const report = parseTrialBalance(balance, filters, 'XAF');
    const { unmount } = render(
      <BalanceKpis
        report={{
          ...report,
          totals: {
            ...report.totals,
            closingDebit: '75000',
            closingCredit: '999999999999999999.5',
          },
        }}
      />,
    );
    const list = screen.getByRole('list', { name: 'Resumen del balance' });
    const seal = card(list, 'Descuadre');
    // |75.000 − 999.999.999.999.999.999,5| sin pasar por number.
    expect(seal).toHaveTextContent('Cuadre del balance: Descuadre: 999.999.999.999.924.999,5 XAF');
    expect(within(seal).getByText(/^Descuadre/)).toHaveAttribute('data-tone', 'error');
    unmount();
    // Saldos finales cuadrados pero movimientos no: la diferencia es la de los movimientos.
    render(
      <BalanceKpis
        report={{ ...report, totals: { ...report.totals, periodDebit: '-100', periodCredit: '0' } }}
      />,
    );
    expect(screen.getByText('Descuadre: 100 XAF')).toBeVisible();
  });

  it('mientras carga, las tarjetas muestran un guion', () => {
    render(<BalanceKpis report={undefined} />);
    const list = screen.getByRole('list', { name: 'Resumen del balance' });
    expect(list).toHaveAttribute('aria-busy', 'true');
    expect(within(list).getAllByText('—')).toHaveLength(4);
  });

  it('el contrato exige accounts_with_movement entero no negativo', () => {
    const missing: Record<string, unknown> = { ...balance };
    delete missing['accounts_with_movement'];
    for (const body of [
      missing,
      { ...balance, accounts_with_movement: -1 },
      { ...balance, accounts_with_movement: '2' },
    ])
      expect(() => parseTrialBalance(body, filters, 'XAF')).toThrow(ContractError);
    expect(parseTrialBalance(balance, filters, 'XAF').accountsWithMovement).toBe(2);
  });
});

describe('tarjetas del libro mayor', () => {
  it('sin cuenta elegida no hay tarjetas', async () => {
    renderApp(routes, '/ledger');
    await screen.findByRole('combobox', { name: 'Cuenta del mayor' });
    expect(screen.queryByRole('list', { name: 'Resumen del mayor' })).not.toBeInTheDocument();
  });

  it('en la página 2 muestran los totales de todo el periodo y el saldo final destacado', async () => {
    const user = userEvent.setup();
    const data = {
      ...ledger,
      count: 3,
      page_size: 2,
      num_pages: 2,
      opening_balance: '0',
      totals: { debit: '90000', credit: '105000' },
      closing_balance: '-15000',
      results: [
        { ...line, debit: '75000', credit: '0', balance: '75000' },
        { ...line, line_no: 2, debit: '15000', credit: '0', balance: '90000' },
      ],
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
                    {
                      ...line,
                      debit: '0',
                      credit: '105000',
                      balance: '-15000',
                      description: 'Pago',
                    },
                  ],
                }
              : data,
          ),
      },
      '/ledger?account_code=5',
    );
    await user.click(await screen.findByRole('button', { name: 'Página siguiente' }));
    await screen.findByText('Pago');
    const list = screen.getByRole('list', { name: 'Resumen del mayor' });
    expect(card(list, 'Movimientos')).toHaveTextContent('Movimientos3');
    expect(card(list, 'Total Debe')).toHaveTextContent('Total Debe90.000 XAF');
    expect(card(list, 'Total Haber')).toHaveTextContent('Total Haber105.000 XAF');
    const closing = card(list, 'Saldo final');
    // Saldo acreedor con signo menos, como en la tabla; destacado con la raya de acento.
    expect(closing).toHaveTextContent('Saldo final-15.000 XAF');
    expect(closing).toHaveAttribute('data-accent', 'true');
  });

  it('cuenta sin movimientos: tarjetas en 0 y saldo final igual al anterior', async () => {
    renderApp(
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
      '/ledger?account_code=5',
    );
    expect(await screen.findByText('Saldo anterior')).toBeVisible();
    const list = screen.getByRole('list', { name: 'Resumen del mayor' });
    expect(card(list, 'Movimientos')).toHaveTextContent('Movimientos0');
    expect(card(list, 'Total Debe')).toHaveTextContent('Total Debe0 XAF');
    expect(card(list, 'Total Haber')).toHaveTextContent('Total Haber0 XAF');
    expect(card(list, 'Saldo final')).toHaveTextContent('Saldo final75.000 XAF');
  });

  it('en francés', async () => {
    await i18n.changeLanguage('fr');
    try {
      renderApp({ ...routes, [ledgerPath]: () => json(ledger) }, '/ledger?account_code=5');
      const list = await screen.findByRole('list', { name: 'Synthèse du grand livre' });
      await screen.findByRole('table');
      expect(card(list, 'Mouvements')).toHaveTextContent(/1$/);
      expect(card(list, 'Total débit')).toHaveTextContent(/75\s000\sXAF$/);
      expect(card(list, 'Total crédit')).toBeVisible();
      expect(card(list, 'Solde final')).toBeVisible();
    } finally {
      await i18n.changeLanguage('es');
    }
  });
});
