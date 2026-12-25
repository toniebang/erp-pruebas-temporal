/**
 * Cabecera fija de la empresa en el menú lateral (sustituye al selector, D-111): nombre de
 * la empresa de la dirección y «Ejercicio AAAA» del ejercicio que contiene hoy en Malabo
 * (D-103). Sin desplegable.
 */
import { screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { FakeAccounting, fiscalYear } from '../test/fakeAccounting';
import { json, meFor, type TestCompanyId } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

function setup(fake: FakeAccounting, company: TestCompanyId = '1') {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor(company)),
      ...fake.routes(),
    },
    '/ledger',
    { company },
  );
}

function fakeNow(iso: string) {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date(iso));
}

afterEach(() => {
  vi.useRealTimers();
});

const sidebar = async () => {
  await screen.findByRole('navigation', { name: 'Menú principal' });
  return within(document.querySelector('aside') ?? document.body);
};

const years = () => [
  fiscalYear(1, '2025-01-01', '2025-12-31'),
  fiscalYear(2, '2026-01-01', '2026-12-31'),
  fiscalYear(3, '2027-01-01', '2027-12-31'),
];

describe('Cabecera de la empresa en el menú lateral', () => {
  it('nombre de la empresa y debajo «Ejercicio 2026», sin selector', async () => {
    fakeNow('2026-12-10T10:00:00Z');
    const { requests } = setup(new FakeAccounting({ fiscalYears: { '1': years() } }));
    const menu = await sidebar();
    expect(menu.getByText('Alfa SA')).toBeInTheDocument();
    expect(await menu.findByText('Ejercicio 2026')).toBeInTheDocument();
    expect(menu.queryByRole('combobox')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Empresa')).not.toBeInTheDocument();
    expect(menu.queryByRole('option')).not.toBeInTheDocument();
    const call = requests.find((r) => r.url.startsWith('/api/accounting/fiscal-years/'));
    expect(call?.host).toBe('alfa.localhost:5173');
    expect(call?.headers['x-company']).toBeUndefined();
  });

  it('el nombre aparece antes que el ejercicio (debajo, en el mismo bloque)', async () => {
    fakeNow('2026-12-10T10:00:00Z');
    setup(new FakeAccounting({ fiscalYears: { '1': years() } }));
    const menu = await sidebar();
    const year = await menu.findByText('Ejercicio 2026');
    // El nombre va aislado en un <bdi> dentro de su párrafo.
    const name = menu.getByText('Alfa SA').closest('p');
    if (!name) throw new Error('sin párrafo del nombre');
    expect(name.parentElement).toBe(year.parentElement);
    expect(name.compareDocumentPosition(year) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('la empresa es la de la dirección (Beta en beta-sarl.localhost)', async () => {
    fakeNow('2026-12-10T10:00:00Z');
    setup(
      new FakeAccounting({
        fiscalYears: { '1': years(), '2': [fiscalYear(9, '2025-01-01', '2025-12-31')] },
      }),
      '2',
    );
    const menu = await sidebar();
    expect(menu.getByText('Beta SARL')).toBeInTheDocument();
    expect(screen.queryByText('Alfa SA')).not.toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByText(/^Ejercicio \d/)).not.toBeInTheDocument();
  });

  it('«hoy» es el de Malabo (UTC+1): el 31-dic 23:30 UTC ya es 2027', async () => {
    fakeNow('2026-12-31T23:30:00Z');
    setup(new FakeAccounting({ fiscalYears: { '1': years() } }));
    expect(await (await sidebar()).findByText('Ejercicio 2027')).toBeInTheDocument();
  });

  it('un ejercicio que abarca dos años se muestra con los dos', async () => {
    fakeNow('2027-03-01T10:00:00Z');
    setup(
      new FakeAccounting({ fiscalYears: { '1': [fiscalYear(9, '2026-07-01', '2027-12-31')] } }),
    );
    expect(await (await sidebar()).findByText('Ejercicio 2026–2027')).toBeInTheDocument();
  });

  it('sin ejercicio que contenga hoy, o si la petición falla: solo el nombre, sin errores', async () => {
    fakeNow('2026-12-10T10:00:00Z');
    renderApp(
      {
        '/auth/refresh/': () => json({ access: 'R1' }),
        '/me/': () => json(meFor('1')),
        '/accounting/fiscal-years/': () => json({ detail: 'x' }, 500),
      },
      '/ledger',
    );
    const menu = await sidebar();
    expect(menu.getByText('Alfa SA')).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByText(/^Ejercicio \d/)).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});
