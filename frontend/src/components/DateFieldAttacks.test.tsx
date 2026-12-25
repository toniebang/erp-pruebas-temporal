/**
 * Pruebas de ataque de `DateField` (commit 1cfdfae): textos enormes o con caracteres
 * invisibles, límites min/max exactos, y el calendario en zonas horarias con cambio de
 * hora a medianoche o muy alejadas de UTC (sin desfase de día).
 */
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { isValidIsoDate } from '../format/today';
import i18n from '../i18n';
import { DateField } from './DateField';

function Harness({
  initial = '',
  min,
  max,
  onValue,
}: {
  initial?: string;
  min?: string;
  max?: string;
  onValue?: (value: string) => void;
}) {
  const [value, setValue] = useState(initial);
  return (
    <>
      <DateField
        label="Fecha"
        value={value}
        min={min}
        max={max}
        onChange={(next) => {
          setValue(next);
          onValue?.(next);
        }}
      />
      <output data-testid="value">{value}</output>
    </>
  );
}

const field = () => screen.getByLabelText('Fecha');
const shownValue = () => screen.getByTestId('value').textContent;
const FORMAT_ERROR = 'Escribe la fecha como DD/MM/AAAA, por ejemplo 17/12/2026.';

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-17T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  await act(() => i18n.changeLanguage('es'));
});

describe('DateField: entradas maliciosas o raras', () => {
  it.each([
    ['texto de 100 000 cifras', '1'.repeat(100_000)],
    ['texto enorme con separadores', '17/'.repeat(30_000)],
    ['NUL dentro', '17/12\u0000/2026'],
    ['espacio de ancho cero', '17/12/2026​'],
    ['anulación bidi', '‮17/12/2026'],
    ['cifras arábigo-índicas', '١٧/١٢/٢٠٢٦'],
    ['cifras de ancho completo', '１７/１２/２０２６'],
    ['31 de febrero', '31/02/2026'],
    ['29 de febrero no bisiesto', '29/02/2027'],
    ['año de 1 cifra', '1/1/1'],
    ['año de 5 cifras', '1/1/20266'],
    ['ISO con hora', '2026-12-17T10:00'],
    ['marcado HTML', '<img src=x onerror=alert(1)>'],
  ])(
    '%s: el formulario recibe el texto (nunca vacío ni una ISO) y se avisa al salir',
    (_name, text) => {
      const onValue = vi.fn();
      render(<Harness initial="2026-03-05" onValue={onValue} />);
      fireEvent.change(field(), { target: { value: text } });
      // Ni vacío (sería «sin fecha») ni una fecha ISO válida: el formulario lo rechaza.
      const received = onValue.mock.lastCall?.[0] as string;
      expect(received).not.toBe('');
      expect(isValidIsoDate(received)).toBe(false);
      expect(shownValue()).toBe(received);
      fireEvent.blur(field());
      expect(field()).toHaveAttribute('aria-invalid', 'true');
      expect(screen.getByText(FORMAT_ERROR)).toBeInTheDocument();
      // Lo escrito se conserva tal cual (no se interpreta como HTML).
      expect(field()).toHaveValue(text);
      expect(document.querySelector('img')).toBeNull();
    },
  );

  it('espacios alrededor y BOM: se acepta y se normaliza al salir', () => {
    render(<Harness />);
    fireEvent.change(field(), { target: { value: '﻿  29/2/2024  ' } });
    expect(shownValue()).toBe('2024-02-29');
    fireEvent.blur(field());
    expect(field()).toHaveValue('29/02/2024');
    expect(field()).not.toHaveAttribute('aria-invalid');
  });

  it('solo espacios cuenta como vacío, sin aviso de formato', () => {
    render(<Harness initial="2026-03-05" />);
    fireEvent.change(field(), { target: { value: '    ' } });
    expect(shownValue()).toBe('');
    fireEvent.blur(field());
    expect(screen.queryByText(FORMAT_ERROR)).not.toBeInTheDocument();
  });

  it('un valor de fuera que no es ISO válida se muestra tal cual (no se pierde) y no rompe', () => {
    for (const bad of ['2026-02-30', '17/12/2026', '2026-12-17T00:00:00Z', 'x'.repeat(5000)]) {
      const { unmount } = render(<Harness initial={bad} />);
      expect(field()).toHaveValue(bad);
      unmount();
    }
  });
});

describe('DateField: min y max en los bordes', () => {
  it('escribir exactamente min o max no avisa; un día fuera, sí', () => {
    render(<Harness min="2026-02-28" max="2026-03-01" />);
    for (const [text, iso] of [
      ['28/02/2026', '2026-02-28'],
      ['01/03/2026', '2026-03-01'],
    ] as const) {
      fireEvent.change(field(), { target: { value: text } });
      fireEvent.blur(field());
      expect(shownValue()).toBe(iso);
      expect(field()).not.toHaveAttribute('aria-invalid');
    }
    fireEvent.change(field(), { target: { value: '27/02/2026' } });
    fireEvent.blur(field());
    expect(screen.getByText('La fecha no puede ser anterior al 28/02/2026.')).toBeInTheDocument();
    fireEvent.change(field(), { target: { value: '02/03/2026' } });
    fireEvent.blur(field());
    expect(screen.getByText('La fecha no puede ser posterior al 01/03/2026.')).toBeInTheDocument();
  });

  it('en el calendario, min y max se pueden elegir y el día de fuera no', async () => {
    const user = userEvent.setup();
    render(<Harness initial="2026-02-28" min="2026-02-28" max="2026-03-01" />);
    await user.click(screen.getByRole('button', { name: 'Abrir el calendario' }));
    const grid = within(screen.getByRole('dialog', { name: 'Calendario' })).getByRole('grid');
    expect(within(grid).getByRole('button', { name: /, 28 de febrero de 2026/ })).toBeEnabled();
    expect(within(grid).getByRole('button', { name: /, 27 de febrero de 2026/ })).toBeDisabled();
    // 1 de marzo sale como día de fuera del mes en la última semana de febrero.
    const first = within(grid).getByRole('button', { name: /, 1 de marzo de 2026/ });
    expect(first).toBeEnabled();
    expect(within(grid).getByRole('button', { name: /, 2 de marzo de 2026/ })).toBeDisabled();
    await user.click(first);
    expect(shownValue()).toBe('2026-03-01');
  });

  it('min igual a max: solo ese día', async () => {
    const user = userEvent.setup();
    render(<Harness min="2024-02-29" max="2024-02-29" />);
    await user.click(screen.getByRole('button', { name: 'Abrir el calendario' }));
    const grid = screen.getByRole('grid');
    expect(grid).toHaveAccessibleName(/febrero.*2024/i);
    const enabled = within(grid)
      .getAllByRole('button')
      .filter((button) => !(button as HTMLButtonElement).disabled);
    expect(enabled).toHaveLength(1);
    expect(enabled[0]).toHaveAccessibleName(/, 29 de febrero de 2024/);
    expect(screen.getByRole('button', { name: 'Hoy' })).toBeDisabled();
  });
});

describe('DateField: calendario sin desfase de día por zona horaria', () => {
  it.each([
    // 00:00 del 8 de marzo de 2026 no existe en La Habana (pasa a la 01:00).
    ['America/Havana', '2026-03-07', 'marzo', 8, '2026-03-08'],
    // 00:00 del 6 de septiembre de 2026 no existe en Santiago de Chile.
    ['America/Santiago', '2026-09-05', 'septiembre', 6, '2026-09-06'],
    ['Pacific/Kiritimati', '2026-01-02', 'enero', 1, '2026-01-01'],
    ['Pacific/Pago_Pago', '2026-12-30', 'diciembre', 31, '2026-12-31'],
  ])(
    'en %s cada día sale una vez y se elige el día pulsado',
    async (zone, initial, monthName, day, iso) => {
      vi.stubEnv('TZ', zone);
      // La zona surte efecto (si no, la prueba no probaría nada).
      if (zone === 'America/Havana') expect(new Date(2026, 2, 8).getHours()).toBe(1);
      if (zone === 'Pacific/Kiritimati')
        expect(new Date(2026, 0, 1).getTimezoneOffset()).toBe(-840);
      const user = userEvent.setup();
      render(<Harness initial={initial} />);
      await user.click(screen.getByRole('button', { name: 'Abrir el calendario' }));
      const grid = screen.getByRole('grid');
      const year = initial.slice(0, 4);
      const inMonth = within(grid)
        .getAllByRole('button')
        .map((button) => button.getAttribute('aria-label') ?? button.textContent)
        .filter((name) => new RegExp(` de ${monthName} de ${year}`).test(name))
        .map((name) => Number(/, (\d+) de /.exec(name)?.[1]));
      const days = new Date(Date.UTC(Number(year), Number(initial.slice(5, 7)), 0)).getUTCDate();
      expect(inMonth).toEqual(Array.from({ length: days }, (_, i) => i + 1));
      // El día seleccionado es el del valor, no el anterior ni el siguiente.
      const selected = within(grid)
        .getAllByRole('gridcell')
        .filter((cell) => cell.getAttribute('aria-selected') === 'true');
      expect(selected).toHaveLength(1);
      expect(selected[0]).toHaveTextContent(String(Number(initial.slice(8, 10))));
      await user.click(
        within(grid).getByRole('button', {
          name: new RegExp(`, ${day} de ${monthName} de ${year}`),
        }),
      );
      expect(shownValue()).toBe(iso);
      expect(field()).toHaveValue(iso.split('-').reverse().join('/'));
    },
  );
});
