/**
 * Cabecera fija de la empresa (D-111, D-103) con datos límite: ejercicios que abarcan dos
 * años o no cubren hoy, bordes del día en Malabo y nombres de empresa largos, con HTML o
 * con caracteres de control bidireccional.
 */
import { screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { FakeAccounting, fiscalYear } from '../test/fakeAccounting';
import { json, ME_BODY } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

function fakeNow(iso: string) {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date(iso));
}

afterEach(() => {
  vi.useRealTimers();
});

function setup(years: ReturnType<typeof fiscalYear>[], name: string = ME_BODY.company.name) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json({ ...ME_BODY, company: { ...ME_BODY.company, name } }),
      ...new FakeAccounting({ fiscalYears: { '1': years } }).routes(),
    },
    '/ledger',
  );
}

const sidebar = async () => {
  await screen.findByRole('navigation', { name: 'Menú principal' });
  return within(document.querySelector('aside') ?? document.body);
};

async function settle() {
  await new Promise((resolve) => setTimeout(resolve, 80));
}

describe('Ejercicio de la cabecera: bordes', () => {
  const split = () => [fiscalYear(1, '2026-07-01', '2027-06-30')];

  it('primer día del ejercicio partido, en hora de Malabo (30-jun 23:30 UTC)', async () => {
    fakeNow('2026-06-30T23:30:00Z');
    setup(split());
    expect(await (await sidebar()).findByText('Ejercicio 2026–2027')).toBeInTheDocument();
  });

  it('último minuto del ejercicio en Malabo (30-jun 22:59 UTC): aún se muestra', async () => {
    fakeNow('2027-06-30T22:59:00Z');
    setup(split());
    expect(await (await sidebar()).findByText('Ejercicio 2026–2027')).toBeInTheDocument();
  });

  it('un minuto después de terminar (ya 1-jul en Malabo) y sin ejercicio siguiente: nada', async () => {
    fakeNow('2027-06-30T23:01:00Z');
    setup(split());
    const menu = await sidebar();
    expect(menu.getByText('Alfa SA')).toBeInTheDocument();
    await settle();
    // Solo en la cabecera del menú: la página puede tener «Ejercicio completo» (periodos rápidos).
    expect(menu.queryByText(/^Ejercicio /)).not.toBeInTheDocument();
  });

  it('día anterior al primer ejercicio: nada', async () => {
    fakeNow('2026-06-30T12:00:00Z');
    setup(split());
    const menu = await sidebar();
    await settle();
    // Solo en la cabecera del menú: la página puede tener «Ejercicio completo» (periodos rápidos).
    expect(menu.queryByText(/^Ejercicio /)).not.toBeInTheDocument();
  });

  it('primer ejercicio de 18 meses (jul-2025 a dic-2026): «Ejercicio 2025–2026»', async () => {
    fakeNow('2026-12-10T10:00:00Z');
    setup([fiscalYear(1, '2025-07-01', '2026-12-31')]);
    expect(await (await sidebar()).findByText('Ejercicio 2025–2026')).toBeInTheDocument();
  });

  it('hueco entre ejercicios: nada (no se toma el anterior ni el siguiente)', async () => {
    fakeNow('2026-03-15T10:00:00Z');
    setup([fiscalYear(1, '2025-01-01', '2025-12-31'), fiscalYear(2, '2026-06-01', '2027-05-31')]);
    const menu = await sidebar();
    await settle();
    // Solo en la cabecera del menú: la página puede tener «Ejercicio completo» (periodos rápidos).
    expect(menu.queryByText(/^Ejercicio /)).not.toBeInTheDocument();
  });

  it('lista vacía de ejercicios: solo el nombre', async () => {
    fakeNow('2026-12-10T10:00:00Z');
    setup([]);
    const menu = await sidebar();
    expect(menu.getByText('Alfa SA')).toBeInTheDocument();
    await settle();
    // Solo en la cabecera del menú: la página puede tener «Ejercicio completo» (periodos rápidos).
    expect(menu.queryByText(/^Ejercicio /)).not.toBeInTheDocument();
  });
});

describe('Nombre de la empresa en la cabecera', () => {
  it('nombre muy largo (300 caracteres): entero, sin cortar', async () => {
    const long = `Sociedad ${'Muy '.repeat(70)}Larga SA`;
    setup([], long);
    const menu = await sidebar();
    expect(menu.getByText(long)).toBeInTheDocument();
  });

  it('nombre con HTML: se muestra como texto, sin crear elementos', async () => {
    const name = '<img src=x onerror="window.__pwned=1"><b>Alfa</b>';
    setup([], name);
    const menu = await sidebar();
    expect(menu.getByText(name)).toBeInTheDocument();
    expect(document.querySelector('aside img, aside b')).toBeNull();
  });

  it('un nombre con control bidi no se mezcla con el ejercicio (otro párrafo)', async () => {
    fakeNow('2026-12-10T10:00:00Z');
    const name = 'Alfa SA \u202E1202 oicicrejE';
    setup([fiscalYear(1, '2026-01-01', '2026-12-31')], name);
    const menu = await sidebar();
    const year = await menu.findByText('Ejercicio 2026');
    // El nombre se muestra sin el control bidi (ver la prueba siguiente).
    const shown = menu.getByText('Alfa SA 1202 oicicrejE');
    expect(shown.contains(year)).toBe(false);
    expect(year.textContent).toBe('Ejercicio 2026');
  });

  // Corregido (antes DEFECTO BAJA, `it.fails`): el nombre se pintaba tal cual y un RLO
  // (U+202E) hacía que «Alfa SA ‮1202 oicicrejE» se leyera «Alfa SA Ejercicio 2021».
  // Ahora CompanyHeader quita los controles (`stripControlChars`) y aísla el nombre (<bdi>).
  it('los controles bidi del nombre no pueden alterar cómo se lee (aislado o filtrado)', async () => {
    const name = 'Alfa SA \u202E1202 oicicrejE';
    setup([], name);
    const menu = await sidebar();
    const shown = menu.getByText('Alfa SA 1202 oicicrejE');
    expect(name).not.toBe('Alfa SA 1202 oicicrejE');
    // Aislar (<bdi>, dir="auto") no basta: la inversión ocurre dentro del propio nombre.
    // Lo esperado es no pintar los controles de sobrescritura/aislamiento bidi.
    expect(shown.textContent).not.toMatch(/[\u202A-\u202E\u2066-\u2069]/);
  });
});
