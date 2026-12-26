import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';
import { ContractError } from '../api/contract';
import { parseFinancialStatements } from '../api/financialStatements';
import i18n from '../i18n';
import { assertFrench } from '../test/assertFrench';
import { json, ME_BODY, type RecordedRequest } from '../test/fakeApi';
import statements from '../test/financialStatements.json';
import { renderApp } from '../test/renderApp';

const PATH = '/accounting/reports/financial-statements/';
const NOTES = '/accounting/fiscal-years/2/notes/';
const YEARS = [
  {
    id: 2,
    start_date: '2026-01-01',
    end_date: '2026-12-31',
    created_at: '2026-01-01T08:00:00Z',
    periods: [],
  },
];

function body(change: (data: typeof statements) => void) {
  const data = structuredClone(statements);
  change(data);
  return data;
}

function setup({
  role = 'admin',
  report = () => statements,
  save = () => json({}, 500),
}: {
  role?: string;
  report?: () => unknown;
  save?: (request: RecordedRequest) => Response;
} = {}) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json({ ...ME_BODY, today: '2026-12-09', role }),
      [NOTES]: save,
      '/accounting/fiscal-years/': () =>
        json({ count: 1, next: null, previous: null, results: YEARS }),
      [PATH]: () => json(report()),
    },
    '/financial-statements?tab=notes',
  );
}

/** El dato existe en la respuesta de ejemplo. */
function need<T>(value: T | null | undefined): T {
  if (value == null) throw new Error('Falta en los datos de prueba');
  return value;
}

const cells = (row: HTMLElement) =>
  within(row)
    .getAllByRole('cell')
    .map((cell) => cell.textContent);
const note = (name: RegExp) => screen.findByRole('region', { name });

afterEach(async () => {
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Notas a los estados financieros', () => {
  it('cada nota lleva su tabla, su variación y su comentario; lo vacío no sale', async () => {
    const user = userEvent.setup();
    setup();
    const services = await note(/^Nota 24/);
    const rows = within(services).getAllByRole('row').slice(1);
    expect(rows.map(cells)).toEqual([
      ['Alquileres y gastos de arrendamiento', '3.600.000', '', 'Nuevo (variación importante)'],
      ['Gastos bancarios', '145.000', '', 'Nuevo (variación importante)'],
      ['Total', '3.745.000', '0', 'Nuevo'],
    ]);
    expect(within(services).getByText('La empresa alquila una oficina desde marzo.')).toBeVisible();
    const stock = await note(/^Nota 6/);
    expect(cells(need(within(stock).getAllByRole('row')[1]))[3]).toBe(
      '-25\u00a0% (variación importante)',
    );
    // La nota 14 va en importe, no en porcentaje, y solo enseña la tabla con cifras.
    const reserves = await note(/^Nota 14/);
    expect(within(reserves).getAllByRole('table')).toHaveLength(1);
    expect(within(reserves).getByText('3.000.000', { selector: 'span' })).toBeVisible();
    expect(screen.queryByRole('region', { name: /^Nota 5 / })).not.toBeInTheDocument();

    await user.click(
      within(services).getByRole('button', { name: 'Cuentas de «Gastos bancarios»' }),
    );
    expect(within(services).getByRole('link', { name: /^631/ })).toHaveAttribute(
      'href',
      '/ledger?date_from=2026-01-01&date_to=2026-12-31&account_code=631',
    );
    await user.click(screen.getByRole('checkbox', { name: 'Líneas sin importe' }));
    expect(
      within(services).getByText('Publicidad, publicaciones y relaciones públicas'),
    ).toBeVisible();
  });

  it('la ficha R4 lista todas las notas y dice cuáles se aplican', async () => {
    setup();
    const sheet = await screen.findByRole('table', { name: 'Ficha R4: notas que se aplican' });
    expect(within(sheet).getAllByRole('row')).toHaveLength(statements.notes.length + 1);
    const status = (name: RegExp) => cells(within(sheet).getByRole('row', { name }))[2];
    expect(status(/^2 /)).toBe('Falta la declaración');
    expect(status(/^6 /)).toBe('Se aplica');
    expect(status(/^7 /)).toBe('Preparar aparte');
    expect(status(/^9 /)).toBe('Sin importes');
    expect(status(/^35 /)).toBe('Por decidir');
  });

  it('se comenta una nota: envía la versión leída y enseña lo guardado', async () => {
    const user = userEvent.setup();
    let current: unknown = statements;
    const { requests } = setup({
      report: () => current,
      save: () => {
        const saved = {
          text: 'Menos compras.',
          declared: false,
          version: 1,
          saved_at: '2026-12-09T10:00:00Z',
          author: 'ana@demo.test',
        };
        current = body((data) => {
          Object.assign(need(data.notes.find((item) => item.code === '6')).text, saved);
        });
        return json(saved);
      },
    });
    await user.click(await screen.findByRole('button', { name: 'Comentar la nota 6' }));
    const dialog = screen.getByRole('dialog', { name: /^Nota 6/ });
    expect(within(dialog).getByText('Mercancías')).toBeVisible();
    const submit = within(dialog).getByRole('button', { name: 'Guardar' });
    expect(submit).toBeDisabled();
    await user.type(within(dialog).getByLabelText('Texto'), '  Menos compras. ');
    await user.click(submit);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(screen.getByText('Menos compras.')).toBeVisible();
    const sent = need(requests.find((request) => request.url.includes(NOTES)));
    expect(sent.method).toBe('POST');
    expect(JSON.parse(need(sent.body))).toEqual({
      section: '6',
      version: 0,
      text: 'Menos compras.',
      declared: false,
    });
  });

  it('salir de una nota con texto escrito avisa de que se perderá', async () => {
    const user = userEvent.setup();
    const { requests } = setup();
    await user.click(
      within(await note(/^Nota 6/)).getByRole('button', { name: 'Comentar la nota 6' }),
    );
    const dialog = screen.getByRole('dialog', { name: /^Nota 6/ });
    await user.type(within(dialog).getByLabelText('Texto'), 'Menos compras.');
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: 'Seguir editando' }));
    expect(within(dialog).getByLabelText('Texto')).toHaveValue('Menos compras.');
    await user.click(within(dialog).getByRole('button', { name: 'Cancelar' }));
    await user.click(screen.getByRole('button', { name: 'Salir sin guardar' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(requests.filter((request) => request.url.includes(NOTES))).toHaveLength(0);
  });

  it('si otra persona la cambió, no se guarda y el texto escrito no se pierde', async () => {
    const user = userEvent.setup();
    setup({
      save: () => json({ code: 'version_conflict', detail: 'x', current_version: 3 }, 409),
    });
    await user.click(await screen.findByRole('button', { name: 'Comentar la nota 24' }));
    const dialog = screen.getByRole('dialog', { name: /^Nota 24/ });
    const text = within(dialog).getByLabelText('Texto');
    await user.type(text, ' Más.');
    await user.click(within(dialog).getByRole('button', { name: 'Guardar' }));
    expect(await within(dialog).findByText(/^Otra persona ha cambiado este texto/)).toBeVisible();
    expect(within(dialog).getByRole('button', { name: 'Guardar' })).toBeDisabled();
    expect(text).toHaveValue(
      'La empresa alquila una oficina desde marzo.\n' +
        'Las comisiones son de la cuenta abierta para las nóminas. Más.',
    );
  });

  it('el administrador declara la conformidad tras confirmarlo', async () => {
    const user = userEvent.setup();
    const { requests } = setup({
      save: () =>
        json({ text: '', declared: true, version: 1, saved_at: null, author: 'ana@demo.test' }),
    });
    await user.click(await screen.findByRole('button', { name: 'Declarar la conformidad' }));
    const dialog = screen.getByRole('dialog');
    expect(requests.some((request) => request.url.includes(NOTES))).toBe(false);
    // Avisa de lo pendiente, pero decide quien declara.
    const pending = within(dialog)
      .getAllByRole('listitem')
      .map((item) => item.textContent);
    expect(pending).toEqual([
      'El ejercicio tiene periodos sin cerrar.',
      'El balance no cuadra.',
      'Hay cuentas con saldo que no entran en ninguna línea.',
      'Los flujos de tesorería no coinciden con el balance.',
      'Notas por preparar aparte: 3A, 3C, 7, 8, 13, 17, 18, 21, 22, 27B.',
      'Notas con variaciones importantes sin comentar: 6, 11, 14, 27A.',
    ]);
    await user.click(within(dialog).getByRole('button', { name: 'Declarar la conformidad' }));
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    const sent = need(requests.find((request) => request.url.includes(NOTES)));
    expect(JSON.parse(need(sent.body))).toEqual({
      section: '2A',
      version: 0,
      text: '',
      declared: true,
      basis: statements.declaration.basis,
    });
  });

  it('una declaración vigente lleva su sello, con la fecha de Malabo, y se puede retirar', async () => {
    setup({
      report: () =>
        body((data) => {
          // Las 23:30 en UTC ya son del día siguiente en Malabo.
          Object.assign(need(data.mandatory[0]), {
            declared: true,
            version: 1,
            saved_at: '2026-12-09T23:30:00Z',
          });
          data.declaration.valid = true;
        }),
    });
    const seal = (await screen.findByText('Conformidad declarada')).parentElement;
    expect(seal).toHaveTextContent('10/12/2026');
    // Ya estaba puesto al abrir: no se vuelve a estampar.
    expect(seal).toHaveAttribute('data-stamping', 'false');
    expect(screen.getByRole('button', { name: 'Retirar la declaración' })).toBeVisible();
  });

  it('una declaración caducada lo dice y se puede volver a hacer', async () => {
    const user = userEvent.setup();
    setup({
      report: () =>
        body((data) => {
          Object.assign(need(data.mandatory[0]), {
            declared: true,
            version: 1,
            saved_at: '2026-12-09T08:15:00Z',
          });
          data.declaration.expired = true;
        }),
      save: () => json({ code: 'figures_changed', detail: 'x' }, 409),
    });
    expect(await screen.findByText(/^La declaración ha caducado/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Retirar la declaración' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Volver a declarar' }));
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Volver a declarar' }));
    expect(await within(dialog).findByText(/han cambiado desde que abriste/)).toBeVisible();
    expect(within(dialog).getByRole('button', { name: 'Volver a declarar' })).toBeDisabled();
  });

  it('el contador redacta pero no declara; el lector solo consulta', async () => {
    const { unmount } = setup({ role: 'accountant' });
    expect(await screen.findByRole('button', { name: 'Comentar la nota 6' })).toBeVisible();
    expect(screen.queryByRole('button', { name: /conformidad/ })).not.toBeInTheDocument();
    expect(screen.getByText('Solo un administrador puede hacer la declaración.')).toBeVisible();
    unmount();
    setup({
      role: 'viewer',
      // El servidor no le dice quién escribió.
      report: () =>
        body((data) => {
          for (const text of [...data.mandatory, ...data.notes.map((item) => item.text)])
            delete (text as { author?: string }).author;
        }),
    });
    expect(await note(/^Nota 24/)).toBeVisible();
    expect(screen.queryByRole('button', { name: /^(Comentar|Redactar|Editar)/ })).toBeNull();
    expect(screen.getAllByText('Guardado el 09/12/2026, 09:15')).toHaveLength(2);
  });

  it('sin ejercicio anterior no hay columnas de comparación', async () => {
    setup({
      report: () => {
        const strip = (value: unknown): unknown =>
          Array.isArray(value)
            ? value.map(strip)
            : value && typeof value === 'object'
              ? Object.fromEntries(
                  Object.entries(value).map(([key, item]) =>
                    ['previous', 'previous_fiscal_year', 'variation'].includes(key)
                      ? [key, null]
                      : key === 'notable'
                        ? [key, false]
                        : [key, strip(item)],
                  ),
                )
              : value;
        return strip(statements);
      },
    });
    const services = await note(/^Nota 24/);
    expect(within(services).getAllByRole('columnheader')).toHaveLength(2);
    expect(screen.queryByText(/^Las variaciones del 20 %/)).not.toBeInTheDocument();
  });

  it.each([
    ['un estado desconocido', (data: typeof statements) => (need(data.notes[0]).status = 'otro')],
    ['un código raro', (data: typeof statements) => (need(data.notes[0]).code = '../x')],
    [
      'un importe que no lo es',
      (data: typeof statements) =>
        (need(need(need(data.notes.find((item) => item.code === '6')).tables[0]).rows[0]).amount =
          'NaN'),
    ],
  ])('no acepta %s del servidor', (_name, change) => {
    expect(() => parseFinancialStatements(body(change), '2', 'XAF')).toThrow(ContractError);
  });

  it('en francés', async () => {
    await i18n.changeLanguage('fr');
    setup({
      // El servidor manda los nombres en el idioma pedido.
      report: () =>
        body((data) => {
          for (const part of data.mandatory) part.label = `Rubrique ${part.section}`;
          for (const item of data.notes) {
            item.label = `Annexe ${item.code}`;
            for (const { rows } of item.tables) for (const row of rows) row.label = 'Ligne';
          }
        }),
    });
    await screen.findByRole('heading', { name: /^Fiche R4/ });
    assertFrench('notas');
  });
});
