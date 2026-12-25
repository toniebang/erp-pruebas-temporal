/**
 * Pruebas adversariales de «Periodos y cierres» y del ejercicio de hoy en el selector
 * de empresa (sesión F2).
 */
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FiscalYear } from '../api/contract';
import i18n from '../i18n';
import { assertFrench } from '../test/assertFrench';
import { FakeAccounting, fiscalYear } from '../test/fakeAccounting';
import { defined, json, ME_BODY, type RecordedRequest } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';
import { businessToday, fiscalYearContaining } from './fiscalYears';

type Route = (r: RecordedRequest) => Response | Promise<Response>;

function setup(fake: FakeAccounting, extra: Record<string, Route> = {}, path = '/periods') {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(ME_BODY),
      '/auth/logout/': () => new Response(null, { status: 204 }),
      ...fake.routes(),
      ...extra,
    },
    path,
  );
}

function deferred() {
  let resolve: () => void = () => undefined;
  const promise = new Promise<void>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

async function settle(ms = 30) {
  await act(async () => {
    await new Promise((r) => setTimeout(r, ms));
  });
}

function fakeNow(iso: string) {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date(iso));
}

const yearPosts = (requests: RecordedRequest[]) =>
  requests.filter((r) => r.method === 'POST' && r.url === '/api/accounting/fiscal-years/');

beforeEach(() => fakeNow('2026-12-09T10:00:00Z'));

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

// ------------------------------------------------------------------ hoy en Malabo

describe('«Hoy» en Africa/Malabo en los bordes', () => {
  it.each([
    ['2026-12-31T22:59:59.999Z', '2026-12-31'],
    ['2026-12-31T23:00:00.000Z', '2027-01-01'],
    ['2026-06-30T22:59:59.999Z', '2026-06-30'],
    ['2026-06-30T23:00:00.000Z', '2026-07-01'], // sin horario de verano: siempre UTC+1
    ['2028-02-28T23:00:00.000Z', '2028-02-29'],
    ['2027-12-31T23:30:00.000Z', '2028-01-01'],
  ])('%s es %s en Malabo', (instant, expected) => {
    expect(businessToday(new Date(instant))).toBe(expected);
  });

  it('el último instante del 31-dic en Malabo sigue en el ejercicio que termina ese día', () => {
    const years: FiscalYear[] = [
      { id: '1', startDate: '2026-01-01', endDate: '2026-12-31', periods: [] },
      { id: '2', startDate: '2027-01-01', endDate: '2027-12-31', periods: [] },
    ];
    expect(fiscalYearContaining(years, businessToday(new Date('2026-12-31T22:59:59Z')))?.id).toBe(
      '1',
    );
    expect(fiscalYearContaining(years, businessToday(new Date('2026-12-31T23:00:00Z')))?.id).toBe(
      '2',
    );
  });
});

describe('Cabecera de empresa: ejercicio de hoy en los bordes', () => {
  const years = () => [
    fiscalYear(1, '2026-01-01', '2026-12-31'),
    fiscalYear(2, '2027-01-01', '2027-12-31'),
  ];

  it('31-dic 23:59:59 en Malabo (22:59:59 UTC): todavía el ejercicio 2026', async () => {
    fakeNow('2026-12-31T22:59:59Z');
    setup(new FakeAccounting({ fiscalYears: { '1': years() } }), {}, '/ledger');
    expect(await screen.findByText('Ejercicio 2026')).toBeInTheDocument();
  });

  it('1-ene en Malabo sin ejercicio del año nuevo creado: no muestra el del año anterior', async () => {
    fakeNow('2026-12-31T23:00:00Z');
    setup(
      new FakeAccounting({ fiscalYears: { '1': [fiscalYear(1, '2026-01-01', '2026-12-31')] } }),
      {},
      '/ledger',
    );
    await screen.findByText('Alfa SA');
    await settle(50);
    expect(screen.queryByText(/^Ejercicio \d/)).not.toBeInTheDocument();
  });

  it('primer ejercicio largo (jul-2026 a dic-2027): se muestra durante todo 2027', async () => {
    fakeNow('2027-11-15T12:00:00Z');
    setup(
      new FakeAccounting({ fiscalYears: { '1': [fiscalYear(9, '2026-07-01', '2027-12-31')] } }),
      {},
      '/ledger',
    );
    expect(await screen.findByText('Ejercicio 2026–2027')).toBeInTheDocument();
  });

  it.each([
    [403, { detail: 'Tu rol no permite esta acción.' }],
    [429, { detail: 'Demasiadas peticiones.' }],
    [200, { results: 'no es una lista' }],
    [200, { count: 1, next: null, previous: null, results: [{ id: 1, periods: [] }] }],
  ])(
    'respuesta %i con cuerpo %j: no muestra ejercicio ni alertas en el menú',
    async (status, body) => {
      setup(
        new FakeAccounting(),
        { '/accounting/fiscal-years/': () => json(body, status) },
        '/ledger',
      );
      await screen.findByText('Alfa SA');
      await settle(50);
      expect(screen.queryByText(/^Ejercicio \d/)).not.toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    },
  );

  // Antes (BAJA): «hoy» se calculaba una vez al montar (useMemo sin dependencias) y el
  // selector seguía mostrando el ejercicio del año anterior tras la medianoche del 31-dic.
  // Ahora `useBusinessToday` lo recalcula en la medianoche de Malabo (temporizador, ver
  // useBusinessToday.test.ts) y al volver el foco o la visibilidad de la pestaña.
  it.each([
    ['vuelve el foco a la ventana', () => window.dispatchEvent(new Event('focus'))],
    [
      'la pestaña vuelve a ser visible',
      () => document.dispatchEvent(new Event('visibilitychange')),
    ],
  ])(
    'al pasar la medianoche de fin de año con la app abierta, la cabecera cambia de ejercicio cuando %s',
    async (_label, wake) => {
      fakeNow('2026-12-31T22:59:00Z');
      setup(new FakeAccounting({ fiscalYears: { '1': years() } }), {}, '/ledger');
      expect(await screen.findByText('Ejercicio 2026')).toBeInTheDocument();
      vi.setSystemTime(new Date('2026-12-31T23:01:00Z'));
      act(() => {
        wake();
      });
      expect(await screen.findByText('Ejercicio 2027')).toBeInTheDocument();
    },
  );
});

// ------------------------------------------------------------------ pantalla

describe('Periodos y cierres: errores HTTP', () => {
  it.each([
    [403, 'forbidden'],
    [429, 'rateLimited'],
    [500, 'server'],
  ] as const)('%i al cargar: título, mensaje y «Reintentar»', async (status, key) => {
    setup(new FakeAccounting(), {
      '/accounting/fiscal-years/': () => json({ detail: 'x' }, status),
    });
    expect(await screen.findByText(i18n.t('fiscal.loadError'))).toBeInTheDocument();
    expect(screen.getByText(i18n.t(`errors.api.${key}`))).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reintentar' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Crear ejercicio' })).not.toBeInTheDocument();
  });

  it('401 persistente: vuelve al inicio de sesión', async () => {
    const { services } = setup(new FakeAccounting(), {
      '/accounting/fiscal-years/': () => json({ detail: 'x' }, 401),
    });
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    expect(services.queryClient.getQueryCache().getAll()).toHaveLength(0);
  });

  it.each([
    [403, 'forbidden'],
    [429, 'rateLimited'],
    [500, 'server'],
  ] as const)('%i al crear: aviso en el diálogo, que sigue abierto', async (status, key) => {
    const fake = new FakeAccounting({
      fiscalYears: { '1': [fiscalYear(1, '2026-01-01', '2026-12-31')] },
    });
    const routes = fake.routes();
    setup(fake, {
      '/accounting/fiscal-years/': (request) =>
        request.method === 'POST'
          ? json({ detail: 'x' }, status)
          : defined(routes['/accounting/fiscal-years/'])(request),
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Crear ejercicio' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear ejercicio' });
    await user.click(within(dialog).getByRole('button', { name: 'Crear ejercicio' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(i18n.t(`errors.api.${key}`));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });
});

describe('Periodos y cierres: carreras', () => {
  it('cerrar sesión con la creación en vuelo: tras la respuesta no queda nada en caché', async () => {
    const fake = new FakeAccounting({
      fiscalYears: { '1': [fiscalYear(1, '2026-01-01', '2026-12-31')] },
    });
    const routes = fake.routes();
    const gate = deferred();
    const { services } = setup(fake, {
      '/accounting/fiscal-years/': async (request) => {
        if (request.method === 'POST') await gate.promise;
        return defined(routes['/accounting/fiscal-years/'])(request);
      },
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Crear ejercicio' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear ejercicio' });
    await user.click(within(dialog).getByRole('button', { name: 'Crear ejercicio' }));
    await user.click(screen.getByRole('button', { name: 'Cerrar sesión' }));
    await user.click(screen.getByRole('button', { name: 'Sí, cerrar sesión' }));
    await screen.findByRole('heading', { name: 'Acceder' });
    gate.resolve();
    await settle(50);
    expect(
      services.queryClient
        .getQueryCache()
        .getAll()
        .filter((query) => query.state.data !== undefined),
    ).toHaveLength(0);
  });
});

describe('Periodos y cierres: doble clic en «Crear ejercicio»', () => {
  async function open() {
    const fake = new FakeAccounting({
      fiscalYears: { '1': [fiscalYear(1, '2026-01-01', '2026-12-31')] },
    });
    const routes = fake.routes();
    const gate = deferred();
    const view = setup(fake, {
      '/accounting/fiscal-years/': async (request) => {
        if (request.method === 'POST') await gate.promise;
        return defined(routes['/accounting/fiscal-years/'])(request);
      },
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Crear ejercicio' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear ejercicio' });
    return { ...view, user, dialog, gate };
  }

  it('doble clic del usuario: una sola petición', async () => {
    const { user, dialog, gate, requests } = await open();
    await user.dblClick(within(dialog).getByRole('button', { name: 'Crear ejercicio' }));
    gate.resolve();
    await screen.findByText('Ejercicio del 01/01/2027 al 31/12/2027 creado.');
    expect(yearPosts(requests)).toHaveLength(1);
  });

  // FALLO (BAJA): misma causa que en «Crear cuenta». El segundo POST recibe la regla de
  // contigüidad y el diálogo muestra un error aunque el ejercicio se haya creado.
  it('dos envíos en el mismo instante (sin repintar entre ellos): una sola petición', async () => {
    const { dialog, gate, requests } = await open();
    const form = defined(dialog.querySelector('form'));
    act(() => {
      fireEvent.submit(form);
      fireEvent.submit(form);
    });
    await settle(50);
    expect(yearPosts(requests)).toHaveLength(1);
    gate.resolve();
    await screen.findByText('Ejercicio del 01/01/2027 al 31/12/2027 creado.');
  });
});

describe('Periodos y cierres: primer ejercicio, casos límite', () => {
  it('empieza el 31-dic (un solo día): ofrece fin corto o largo y por defecto envía el corto', async () => {
    const { requests } = setup(new FakeAccounting({ fiscalYears: { '1': [] } }));
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Crear ejercicio' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear ejercicio' });
    await user.type(within(dialog).getByLabelText('Fecha de inicio'), '31/12/2026');
    expect(within(dialog).getAllByRole('radio')).toHaveLength(2);
    await user.click(within(dialog).getByRole('button', { name: 'Crear ejercicio' }));
    await screen.findByText('Ejercicio del 31/12/2026 al 31/12/2026 creado.');
    expect(JSON.parse(yearPosts(requests)[0]?.body ?? '{}')).toEqual({
      start_date: '2026-12-31',
      end_date: '2026-12-31',
    });
  });

  it('elegir largo y después cambiar a una fecha del primer semestre: no envía el fin largo', async () => {
    const { requests } = setup(new FakeAccounting({ fiscalYears: { '1': [] } }));
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Crear ejercicio' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear ejercicio' });
    const start = within(dialog).getByLabelText('Fecha de inicio');
    await user.type(start, '01/09/2026');
    await user.click(within(dialog).getByRole('radio', { name: /primer ejercicio largo/ }));
    fireEvent.change(start, { target: { value: '01/02/2026' } });
    expect(within(dialog).queryByRole('radio')).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Crear ejercicio' }));
    await screen.findByText('Ejercicio del 01/02/2026 al 31/12/2026 creado.');
    expect(JSON.parse(yearPosts(requests)[0]?.body ?? '{}')).toEqual({ start_date: '2026-02-01' });
  });

  it('fecha inexistente (30-feb) se rechaza en el navegador', async () => {
    const { requests } = setup(new FakeAccounting({ fiscalYears: { '1': [] } }));
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Crear ejercicio' }));
    const dialog = screen.getByRole('dialog', { name: 'Crear ejercicio' });
    fireEvent.change(within(dialog).getByLabelText('Fecha de inicio'), {
      target: { value: '2026-02-30' },
    });
    await user.click(within(dialog).getByRole('button', { name: 'Crear ejercicio' }));
    await waitFor(() => expect(yearPosts(requests)).toHaveLength(0));
  });
});

describe('Periodos y cierres en francés', () => {
  it('listado, ejercicio vacío y diálogos sin claves ni textos en español', async () => {
    await i18n.changeLanguage('fr');
    const fake = new FakeAccounting({
      fiscalYears: {
        '1': [fiscalYear(1, '2026-01-01', '2026-12-31', ['closed', 'locked'])],
      },
    });
    const user = userEvent.setup();
    setup(fake);
    await screen.findAllByRole('table');
    assertFrench('periodos: listado');
    await user.click(screen.getAllByRole('button', { name: /exercice/i })[0] as HTMLElement);
    await screen.findByRole('dialog');
    assertFrench('periodos: crear siguiente');
  });

  it('sin ejercicios y primer ejercicio del segundo semestre, en francés', async () => {
    await i18n.changeLanguage('fr');
    const user = userEvent.setup();
    setup(new FakeAccounting({ fiscalYears: { '1': [] } }));
    await user.click(await screen.findByRole('button', { name: /exercice/i }));
    const dialog = await screen.findByRole('dialog');
    const start = within(dialog).getByLabelText(/date/i);
    await user.type(start, '01/09/2026');
    await user.click(within(dialog).getAllByRole('button').at(-1) as HTMLElement);
    assertFrench('periodos: primer ejercicio');
  });

  it('cabecera de empresa en francés (ejercicio)', async () => {
    await i18n.changeLanguage('fr');
    setup(
      new FakeAccounting({ fiscalYears: { '1': [fiscalYear(1, '2026-01-01', '2026-12-31')] } }),
      {},
      '/ledger',
    );
    expect(await screen.findByText('Exercice 2026')).toBeInTheDocument();
    assertFrench('cabecera de empresa');
  });
});
