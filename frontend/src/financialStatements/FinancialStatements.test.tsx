import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ContractError } from '../api/contract';
import { parseFinancialStatements } from '../api/financialStatements';
import i18n from '../i18n';
import { assertFrench } from '../test/assertFrench';
import { json, ME_BODY, type RecordedRequest } from '../test/fakeApi';
import statements from '../test/financialStatements.json';
import { renderApp } from '../test/renderApp';

const PATH = '/accounting/reports/financial-statements/';
const year = (id: number, value: string) => ({
  id,
  start_date: `${value}-01-01`,
  end_date: `${value}-12-31`,
  created_at: `${value}-01-01T08:00:00Z`,
  periods: [],
});
const YEARS = [year(1, '2025'), year(2, '2026')];

/** Respuesta real del backend, con cambios. */
function body(change: (data: typeof statements) => void = () => undefined) {
  const data = structuredClone(statements);
  change(data);
  return data;
}

function setup(
  respond: (request: RecordedRequest) => Response = () => json(statements),
  { path = '/financial-statements', years = YEARS } = {},
) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json({ ...ME_BODY, today: '2026-12-09', role: 'viewer' }),
      '/accounting/fiscal-years/': () =>
        json({ count: years.length, next: null, previous: null, results: years }),
      [PATH]: respond,
    },
    path,
  );
}

const rowOf = (table: HTMLElement, name: RegExp) => within(table).getByRole('row', { name });
const cellsOf = (row: HTMLElement) =>
  within(row)
    .getAllByRole('cell')
    .map((cell) => cell.textContent);

afterEach(async () => {
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Estados financieros', () => {
  it('muestra el balance del ejercicio en curso con el anterior al lado', async () => {
    const { requests } = setup();
    const assets = await screen.findByRole('table', { name: 'Activo al 31/12/2026, en XAF' });
    const urls = requests.filter((r) => r.url.includes(PATH)).map((r) => r.url.split('?')[1]);
    expect(urls).toEqual(['fiscal_year=2&language=es']);
    expect(cellsOf(rowOf(assets, /^AM /))).toEqual([
      'AM',
      'Material, mobiliario y activos biológicos',
      '6.000.000',
      '1.800.000',
      '4.200.000',
      '5.400.000',
    ]);
    const liabilities = screen.getByRole('table', { name: 'Pasivo al 31/12/2026, en XAF' });
    expect(cellsOf(rowOf(liabilities, /^CJ /))).toEqual([
      'CJ',
      'Resultado neto del ejercicio',
      '3.955.000',
      '3.000.000',
    ]);
    // Datos que el SYSCOHADA pide en cada página.
    expect(screen.getByText('NIF GE-000123')).toBeVisible();
    expect(screen.getByText('Provisional')).toBeVisible();
    expect(
      screen.getByText('Ejercicio del 01/01/2026 al 31/12/2026 · 12 meses · importes en XAF'),
    ).toBeVisible();
  });

  it('las líneas sin importe se ocultan salvo que se pidan; las sumas siempre salen', async () => {
    const user = userEvent.setup();
    setup();
    const assets = await screen.findByRole('table', { name: /^Activo/ });
    expect(within(assets).queryByText('Terrenos')).not.toBeInTheDocument();
    expect(within(assets).getByText('Total activo inmovilizado')).toBeVisible();
    await user.click(screen.getByRole('checkbox', { name: 'Líneas sin importe' }));
    expect(within(assets).getByText('Terrenos')).toBeVisible();
  });

  it('una línea se abre y enseña sus cuentas, con enlace al mayor del ejercicio', async () => {
    const user = userEvent.setup();
    setup();
    const assets = await screen.findByRole('table', { name: /^Activo/ });
    const toggle = within(assets).getByRole('button', {
      name: 'Cuentas de «Material, mobiliario y activos biológicos»',
    });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(within(assets).getByRole('link', { name: /^2844/ })).toHaveAttribute(
      'href',
      '/ledger?date_from=2026-01-01&date_to=2026-12-31&account_code=2844',
    );
    await user.click(toggle);
    expect(within(assets).queryByRole('link', { name: /^2844/ })).not.toBeInTheDocument();
  });

  it('la cuenta de resultados va en su pestaña y en la dirección', async () => {
    const user = userEvent.setup();
    setup();
    await screen.findByRole('table', { name: /^Activo/ });
    expect(screen.getByText(/Hay clientes con saldo a su favor por 500.000 XAF/)).toBeVisible();
    await user.click(screen.getByRole('tab', { name: 'Cuenta de resultados' }));
    const income = screen.getByRole('table', { name: /^Cuenta de resultados al/ });
    expect(cellsOf(rowOf(income, /^RA /))).toEqual([
      'RA',
      'Compras de mercancías',
      '-19.750.000',
      '-8.200.000',
    ]);
    expect(cellsOf(rowOf(income, /^XI /))[2]).toBe('3.955.000');
    // Los avisos de líneas del balance no salen aquí; las cuentas sin línea, sí.
    expect(screen.queryByText(/Hay clientes con saldo a su favor/)).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: '585 Traspasos de fondos' })).toBeVisible();
    // Y se dice qué asientos de cierre no se han contado.
    expect(screen.getByRole('link', { name: 'OD-2026-000012' })).toHaveAttribute(
      'href',
      '/entries/12',
    );
  });

  it('los flujos de tesorería van en su pestaña, con sus propios avisos', async () => {
    const user = userEvent.setup();
    setup(() => json({ ...statements, cash_entries: [{ id: 8, number: 'OD-2026-000008' }] }));
    await screen.findByRole('table', { name: /^Activo/ });
    expect(screen.queryByText(/La tesorería que dan los flujos/)).not.toBeInTheDocument();
    await user.click(screen.getByRole('tab', { name: 'Flujos de tesorería' }));
    const flows = screen.getByRole('table', { name: 'Flujos de tesorería al 31/12/2026, en XAF' });
    expect(cellsOf(rowOf(flows, /^FG /))).toEqual([
      'FG',
      'Pagos por compra de inmovilizado material',
      '',
      '-6.000.000',
    ]);
    expect(cellsOf(rowOf(flows, /^ZH /)).slice(2)).toEqual(['21.205.000', '17.200.000']);
    expect(screen.getByText(/La tesorería que dan los flujos.*-300.000 XAF/)).toBeVisible();
    expect(screen.getByRole('link', { name: 'OD-2026-000008' })).toHaveAttribute(
      'href',
      '/entries/8',
    );
    // Los del balance y los de la cuenta de resultados se quedan en su pestaña.
    expect(screen.queryByText(/Hay clientes con saldo a su favor/)).not.toBeInTheDocument();
    expect(screen.queryByText(/No se cuentan los asientos que saldan/)).not.toBeInTheDocument();
  });

  it('cita los asientos que mezclan resultados y fondos propios', async () => {
    setup(() => json({ ...statements, mixed_entries: [{ id: 7, number: 'OD-2026-000007' }] }));
    expect(await screen.findByText(/mezclan gastos o ingresos/)).toBeVisible();
    expect(screen.getByRole('link', { name: 'OD-2026-000007' })).toHaveAttribute(
      'href',
      '/entries/7',
    );
  });

  it('avisa del descuadre y de las cuentas que lo causan', async () => {
    setup();
    expect(await screen.findByText('Descuadre: 300.000 XAF')).toBeVisible();
    expect(screen.getByText(/que el SYSCOHADA no coloca en ninguna línea/)).toBeVisible();
    expect(
      screen.getByText(/incluye 3.000.000 XAF de la cuenta 13 o de las clases 6 a 8/),
    ).toBeVisible();
  });

  it('cambiar de ejercicio pide el nuevo; sin anterior no hay su columna', async () => {
    const user = userEvent.setup();
    const { requests } = setup((request) =>
      json(
        request.url.includes('fiscal_year=1&')
          ? {
              ...body((data) => {
                for (const lines of [data.assets, data.liabilities, data.income, data.cash_flows])
                  for (const line of lines) {
                    Object.assign(line, { previous: null });
                    for (const account of line.accounts) Object.assign(account, { previous: null });
                  }
                for (const account of data.unassigned) Object.assign(account, { previous: null });
                for (const { tables } of data.notes)
                  for (const { rows } of tables)
                    for (const row of rows) {
                      Object.assign(row, { previous: null });
                      for (const account of row.accounts)
                        Object.assign(account, { previous: null });
                    }
              }),
              date_from: '2025-01-01',
              date_to: '2025-12-31',
              fiscal_year: { id: 1, start_date: '2025-01-01', end_date: '2025-12-31', months: 12 },
              previous_fiscal_year: null,
              previous_checks: null,
            }
          : statements,
      ),
    );
    await screen.findByRole('table', { name: /^Activo/ });
    await user.selectOptions(screen.getByLabelText('Ejercicio'), '1');
    const assets = await screen.findByRole('table', { name: 'Activo al 31/12/2025, en XAF' });
    expect(within(assets).getAllByRole('columnheader')).toHaveLength(5);
    expect(requests.at(-1)?.url).toContain('fiscal_year=1&language=es');
  });

  it('sin ejercicios lleva a crearlos', async () => {
    setup(undefined, { years: [] });
    expect(await screen.findByText(/Aún no hay ejercicios/)).toBeVisible();
  });

  it('un ejercicio que ya no existe se dice sin cifras', async () => {
    setup(() => json({ detail: 'El ejercicio no existe.' }, 404));
    expect(await screen.findByText(/No se ha encontrado el ejercicio/)).toBeVisible();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('en francés pide las líneas en francés y no deja textos en español', async () => {
    await i18n.changeLanguage('fr');
    const labels = (data: typeof statements) => {
      // El servidor manda los nombres en el idioma pedido.
      for (const lines of [data.assets, data.liabilities, data.income, data.cash_flows])
        for (const line of lines) line.label = `Ligne ${line.ref}`;
    };
    const { requests } = setup(() => json(body(labels)));
    await screen.findByRole('table', { name: /^Actif au 31\/12\/2026/ });
    expect(requests.some((r) => r.url.includes('fiscal_year=2&language=fr'))).toBe(true);
    assertFrench('estados financieros');
  });
});

describe('contrato de los estados financieros', () => {
  const parse = (change?: (data: typeof statements) => void) =>
    parseFinancialStatements(body(change), '2', 'XAF');
  const line = (lines: { ref: string; amount: string }[], ref: string) =>
    lines.find((item) => item.ref === ref) ?? { ref, amount: '' };

  it('acepta la respuesta real del backend', () => {
    expect(parse().assets.at(-1)?.ref).toBe('BZ');
  });

  it.each<[string, (data: typeof statements) => void]>([
    ['otra moneda', (data) => (data.currency = 'EUR')],
    ['otro ejercicio', (data) => (data.fiscal_year.id = 9)],
    ['descuadre que no es el de las líneas', (data) => (data.checks.difference = '0')],
    ['tesorería distinta de la del balance', (data) => (data.checks.cash_difference = '0')],
    ['resultado distinto del balance', (data) => (line(data.income, 'XI').amount = '1')],
    ['neto que no es bruto menos amortización', (data) => (line(data.assets, 'AM').amount = '1')],
    ['falta el total', (data) => void data.assets.pop()],
    ['línea repetida', (data) => void data.income.push(...data.income.slice(0, 1))],
  ])('rechaza: %s', (_name, change) => {
    expect(() => parse(change)).toThrow(ContractError);
  });
});

describe('Descargar los estados financieros', () => {
  const EXPORT = `${PATH}export/`;
  const saved: string[] = [];
  const file = () =>
    new Response('%PDF', {
      headers: {
        'content-type': 'application/pdf',
        'content-disposition': 'attachment; filename="demo_estados-financieros.pdf"',
      },
    });

  function open(respond: () => Response | Promise<Response>) {
    saved.length = 0;
    Object.assign(URL, { createObjectURL: () => 'blob:1', revokeObjectURL: () => undefined });
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      saved.push(this.download);
    });
    return renderApp(
      {
        '/auth/refresh/': () => json({ access: 'R1' }),
        '/me/': () => json({ ...ME_BODY, today: '2026-12-09', role: 'viewer' }),
        '/accounting/fiscal-years/': () =>
          json({ count: 2, next: null, previous: null, results: YEARS }),
        [PATH]: () => json(statements),
        [EXPORT]: respond,
      },
      '/financial-statements',
    );
  }
  const params = (requests: RecordedRequest[]) =>
    requests
      .filter((r) => r.url.includes(EXPORT))
      .map((r) => Object.fromEntries(new URLSearchParams(r.url.split('?')[1])));

  afterEach(() => vi.restoreAllMocks());

  it('pide PDF o Excel del ejercicio y las líneas que se ven, y guarda el archivo', async () => {
    const user = userEvent.setup();
    const { requests } = open(file);
    await user.click(await screen.findByRole('button', { name: 'Descargar' }));
    await user.click(screen.getByRole('menuitem', { name: 'PDF para imprimir' }));
    await waitFor(() => expect(saved).toEqual(['demo_estados-financieros.pdf']));
    await user.click(screen.getByRole('checkbox', { name: 'Líneas sin importe' }));
    await user.click(await screen.findByRole('button', { name: 'Descargar' }));
    await user.click(screen.getByRole('menuitem', { name: 'Excel, con detalle por cuenta' }));
    await waitFor(() => expect(saved).toHaveLength(2));
    expect(params(requests)).toEqual([
      { fiscal_year: '2', file_type: 'pdf', include_zero: 'false', language: 'es' },
      { fiscal_year: '2', file_type: 'xlsx', include_zero: 'true', language: 'es' },
    ]);
  });

  it('mientras prepara el archivo no deja pedir otro', async () => {
    const user = userEvent.setup();
    let finish: (response: Response) => void = () => undefined;
    open(() => new Promise<Response>((resolve) => (finish = resolve)));
    await user.click(await screen.findByRole('button', { name: 'Descargar' }));
    await user.click(screen.getByRole('menuitem', { name: 'PDF para imprimir' }));
    expect(await screen.findByRole('button', { name: 'Preparando el archivo…' })).toBeDisabled();
    finish(file());
    expect(await screen.findByRole('button', { name: 'Descargar' })).toBeEnabled();
  });

  it.each([
    [429, /Espera un minuto/],
    [503, /ha tardado demasiado/],
    [404, /No se ha encontrado el ejercicio/],
    [500, /No se ha podido preparar el archivo/],
  ])('explica el error %i', async (status, message) => {
    const user = userEvent.setup();
    open(() => json({ detail: 'x' }, status));
    await user.click(await screen.findByRole('button', { name: 'Descargar' }));
    await user.click(screen.getByRole('menuitem', { name: 'PDF para imprimir' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(saved).toEqual([]);
  });
});
