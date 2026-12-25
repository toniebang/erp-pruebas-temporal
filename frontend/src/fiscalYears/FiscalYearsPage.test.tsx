import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FakeAccounting, fiscalYear } from '../test/fakeAccounting';
import { defined, json, meFor, type RecordedRequest, type TestCompanyId } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

/** Pantalla abierta en la dirección de `company`: Alfa (1) admin o Beta (2) lector. */
function setup(
  fake: FakeAccounting,
  extra: Record<string, (r: RecordedRequest) => Response | Promise<Response>> = {},
  company: TestCompanyId = '1',
) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor(company)),
      ...fake.routes(),
      ...extra,
    },
    '/periods',
    { company },
  );
}

const accountingPosts = (requests: RecordedRequest[]) =>
  requests.filter((r) => r.method === 'POST' && r.url.includes('/accounting/'));

beforeEach(() => {
  // Solo se simula la fecha; los temporizadores siguen siendo reales.
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-09T10:00:00Z'));
});

afterEach(() => {
  vi.useRealTimers();
});

describe('Periodos y cierres: listado', () => {
  it('muestra los ejercicios (el más reciente primero) con sus periodos y su estado', async () => {
    const fake = new FakeAccounting({
      fiscalYears: {
        '1': [
          fiscalYear(1, '2025-07-01', '2025-12-31', ['closed', 'closed', 'locked']),
          fiscalYear(2, '2026-01-01', '2026-12-31'),
        ],
      },
    });
    setup(fake);
    // Solo los títulos de los ejercicios: el menú lateral tiene sus propios títulos de grupo.
    const headings = await screen.findAllByRole('heading', { level: 2, name: /^Ejercicio / });
    expect(headings.map((h) => h.textContent)).toEqual([
      'Ejercicio del 01/01/2026 al 31/12/2026',
      'Ejercicio del 01/07/2025 al 31/12/2025',
    ]);
    expect(screen.getByRole('link', { name: 'Periodos y cierres' })).toHaveAttribute(
      'aria-current',
      'page',
    );

    const current = screen.getByRole('table', {
      name: 'Periodos del ejercicio del 01/01/2026 al 31/12/2026',
    });
    expect(within(current).getAllByRole('row')).toHaveLength(13);
    expect(
      within(current)
        .getAllByRole('columnheader')
        .map((h) => h.textContent),
    ).toEqual(['Periodo', 'Desde', 'Hasta', 'Estado', 'Plazo de cierre']);
    const january = within(current).getAllByRole('row')[1];
    expect(
      within(defined(january))
        .getAllByRole('cell')
        .map((c) => c.textContent),
    ).toEqual(['enero de 2026', '01/01/2026', '31/01/2026', 'Abierto', '30/06/2026, vencido']);
    // El ejercicio que contiene hoy se marca como «en curso».
    const currentSection = current.closest('section');
    expect(within(defined(currentSection)).getByText('Ejercicio en curso')).toBeInTheDocument();

    const previous = screen.getByRole('table', {
      name: 'Periodos del ejercicio del 01/07/2025 al 31/12/2025',
    });
    const statuses = within(previous)
      .getAllByRole('row')
      .slice(1)
      .map((row) => within(row).getAllByRole('cell')[3]?.textContent);
    expect(statuses).toEqual(['Cerrado', 'Cerrado', 'Bloqueado', 'Abierto', 'Abierto', 'Abierto']);
    expect(
      within(defined(previous.closest('section'))).queryByText('Ejercicio en curso'),
    ).toBeNull();

    // Solo lectura: ninguna acción sobre los periodos.
    expect(screen.queryByRole('button', { name: /Bloquear|Cerrar periodo/ })).toBeNull();
    expect(
      screen.getByText('Bloquear, desbloquear y cerrar periodos llegará en una próxima versión.'),
    ).toBeInTheDocument();
  });

  it('plazo de cierre: fin del trimestre siguiente, «vencido» por escrito si ya pasó y el periodo no está cerrado', async () => {
    // Hoy: 09/12/2026. Enero cerrado; febrero bloqueado; el resto abiertos.
    const year = fiscalYear(1, '2026-01-01', '2026-12-31', ['closed', 'locked']);
    setup(new FakeAccounting({ fiscalYears: { '1': [year] } }));
    const table = await screen.findByRole('table');
    const deadlines = within(table)
      .getAllByRole('row')
      .slice(1)
      .map((row) => within(row).getAllByRole('cell')[4]?.textContent);
    expect(deadlines).toEqual([
      '30/06/2026',
      '30/06/2026, vencido',
      '30/06/2026, vencido',
      '30/09/2026, vencido',
      '30/09/2026, vencido',
      '30/09/2026, vencido',
      '31/12/2026',
      '31/12/2026',
      '31/12/2026',
      '31/03/2027',
      '31/03/2027',
      '31/03/2027',
    ]);
  });

  it('sin ejercicios explica que no se puede contabilizar', async () => {
    setup(new FakeAccounting({ fiscalYears: { '1': [] } }));
    expect(
      await screen.findByRole('heading', { name: 'La empresa no tiene ejercicios' }),
    ).toBeInTheDocument();
    expect(screen.getByText(/no se puede contabilizar/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Crear ejercicio' })).toBeInTheDocument();
  });

  it('el lector no ve «Crear ejercicio» y se le dice a quién pedirlo', async () => {
    setup(new FakeAccounting({ fiscalYears: { '2': [] } }), {}, '2');
    expect(
      await screen.findByText(
        'Pide a un administrador de la empresa que cree el primer ejercicio.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Crear ejercicio' })).not.toBeInTheDocument();
  });

  it('el lector ve los ejercicios sin botones de escritura', async () => {
    setup(
      new FakeAccounting({ fiscalYears: { '2': [fiscalYear(1, '2026-01-01', '2026-12-31')] } }),
      {},
      '2',
    );
    await screen.findByRole('table');
    expect(screen.queryByRole('button', { name: 'Crear ejercicio' })).not.toBeInTheDocument();
  });

  it('si la carga falla, error con «Reintentar»', async () => {
    setup(new FakeAccounting(), {
      '/accounting/fiscal-years/': () =>
        json({ detail: 'El servidor está ocupado.' }, 503, { 'Retry-After': '5' }),
    });
    const alerts = await screen.findAllByRole('alert');
    const alert = alerts.find((a) =>
      a.textContent.includes('No se han podido cargar los ejercicios.'),
    );
    expect(alert).toHaveTextContent('El servidor está ocupado. Inténtalo de nuevo');
    expect(within(defined(alert)).getByRole('button', { name: 'Reintentar' })).toBeInTheDocument();
  });
});

describe('Periodos y cierres: crear ejercicio', () => {
  it('propone el ejercicio siguiente al último y lo crea', async () => {
    const fake = new FakeAccounting({
      fiscalYears: { '1': [fiscalYear(1, '2026-01-01', '2026-12-31')] },
    });
    const { requests } = setup(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Crear ejercicio' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear ejercicio' });
    expect(dialog).toHaveTextContent(
      'El siguiente ejercicio empieza el 01/01/2027 y termina el 31/12/2027',
    );
    await user.click(within(dialog).getByRole('button', { name: 'Crear ejercicio' }));
    expect(
      await screen.findByText('Ejercicio del 01/01/2027 al 31/12/2027 creado.'),
    ).toBeInTheDocument();
    expect(JSON.parse(accountingPosts(requests)[0]?.body ?? '{}')).toEqual({
      start_date: '2027-01-01',
    });
    expect(
      await screen.findByRole('heading', { name: 'Ejercicio del 01/01/2027 al 31/12/2027' }),
    ).toBeInTheDocument();
  });

  it('muestra claro el error del servidor (regla de contigüidad)', async () => {
    const fake = new FakeAccounting({
      fiscalYears: { '1': [fiscalYear(1, '2026-01-01', '2026-12-31')] },
    });
    const routes = fake.routes();
    setup(fake, {
      '/accounting/fiscal-years/': (request) =>
        request.method === 'POST'
          ? json(
              {
                detail:
                  'El siguiente ejercicio debe empezar el 2027-01-01, día siguiente al fin del último (2026-12-31): sin huecos ni solapes.',
              },
              400,
            )
          : defined(routes['/accounting/fiscal-years/'])(request),
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Crear ejercicio' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear ejercicio' });
    await user.click(within(dialog).getByRole('button', { name: 'Crear ejercicio' }));
    const alert = await within(dialog).findByRole('alert');
    expect(alert).toHaveTextContent('El servidor ha rechazado la operación.');
    expect(alert).toHaveTextContent('sin huecos ni solapes');
  });

  it('primer ejercicio: valida la fecha y en el primer semestre no ofrece ejercicio largo', async () => {
    const fake = new FakeAccounting({ fiscalYears: { '1': [] } });
    const { requests } = setup(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Crear ejercicio' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear ejercicio' });
    await user.click(within(dialog).getByRole('button', { name: 'Crear ejercicio' }));
    expect(
      within(dialog).getByText('Indica la fecha de inicio del ejercicio.'),
    ).toBeInTheDocument();
    await waitFor(() => expect(within(dialog).getByLabelText('Fecha de inicio')).toHaveFocus());
    expect(accountingPosts(requests)).toHaveLength(0);

    await user.type(within(dialog).getByLabelText('Fecha de inicio'), '15/03/2026');
    expect(within(dialog).queryByRole('radio')).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Crear ejercicio' }));
    await screen.findByText('Ejercicio del 15/03/2026 al 31/12/2026 creado.');
    expect(JSON.parse(accountingPosts(requests)[0]?.body ?? '{}')).toEqual({
      start_date: '2026-03-15',
    });
  });

  it('primer ejercicio del segundo semestre: puede elegirse largo (POR VERIFICAR)', async () => {
    const fake = new FakeAccounting({ fiscalYears: { '1': [] } });
    const { requests } = setup(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Crear ejercicio' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear ejercicio' });
    await user.type(within(dialog).getByLabelText('Fecha de inicio'), '01/08/2026');
    const short = within(dialog).getByRole('radio', { name: '31/12/2026 (ejercicio normal)' });
    const long = within(dialog).getByRole('radio', { name: '31/12/2027 (primer ejercicio largo)' });
    expect(short).toBeChecked();
    expect(dialog).toHaveTextContent('POR VERIFICAR');
    await user.click(long);
    await user.click(within(dialog).getByRole('button', { name: 'Crear ejercicio' }));
    await screen.findByText('Ejercicio del 01/08/2026 al 31/12/2027 creado.');
    expect(JSON.parse(accountingPosts(requests)[0]?.body ?? '{}')).toEqual({
      start_date: '2026-08-01',
      end_date: '2027-12-31',
    });
  });

  it('pone bajo el campo el error de fecha del servidor', async () => {
    const fake = new FakeAccounting({ fiscalYears: { '1': [] } });
    const routes = fake.routes();
    setup(fake, {
      '/accounting/fiscal-years/': (request) =>
        request.method === 'POST'
          ? json({ start_date: ['Fecha no válida: usa el formato AAAA-MM-DD.'] }, 400)
          : defined(routes['/accounting/fiscal-years/'])(request),
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Crear ejercicio' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear ejercicio' });
    await user.type(within(dialog).getByLabelText('Fecha de inicio'), '01/01/2026');
    await user.click(within(dialog).getByRole('button', { name: 'Crear ejercicio' }));
    const field = within(dialog).getByLabelText('Fecha de inicio');
    await waitFor(() => expect(field).toHaveAttribute('aria-invalid', 'true'));
    expect(field).toHaveAccessibleDescription(
      expect.stringContaining('Fecha no válida: usa el formato AAAA-MM-DD.') as string,
    );
  });
});
