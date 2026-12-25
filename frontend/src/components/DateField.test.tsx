import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { DateField } from './DateField';
import { isoToLocalDate, localDateToIso, parseDateText } from './dateText';

function Harness({
  initial = '',
  min,
  max,
  error,
  onValue,
}: {
  initial?: string;
  min?: string;
  max?: string;
  error?: string;
  onValue?: (value: string) => void;
}) {
  const [value, setValue] = useState(initial);
  return (
    <>
      <DateField
        label="Fecha del asiento"
        value={value}
        min={min}
        max={max}
        error={error}
        onChange={(next) => {
          setValue(next);
          onValue?.(next);
        }}
      />
      <output data-testid="value">{value}</output>
      <button type="button">Fuera</button>
    </>
  );
}

const field = () => screen.getByLabelText('Fecha del asiento');
const shownValue = () => screen.getByTestId('value').textContent;

beforeEach(() => {
  // Solo el reloj: hoy es el 17/12/2026 en Malabo (UTC+1).
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-17T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  await act(() => i18n.changeLanguage('es'));
});

describe('dateText', () => {
  it('lee DD/MM/AAAA, cifras seguidas, año corto e ISO pegada; rechaza fechas que no existen', () => {
    expect(parseDateText('17/12/2026', 'es-GQ')).toEqual({ kind: 'valid', iso: '2026-12-17' });
    expect(parseDateText('1.3.2026', 'fr-GQ')).toEqual({ kind: 'valid', iso: '2026-03-01' });
    expect(parseDateText('17122026', 'es-GQ')).toEqual({ kind: 'valid', iso: '2026-12-17' });
    expect(parseDateText('1/3/26', 'en-GB')).toEqual({ kind: 'valid', iso: '2026-03-01' });
    expect(parseDateText('2026-12-17', 'es-GQ')).toEqual({ kind: 'valid', iso: '2026-12-17' });
    expect(parseDateText('', 'es-GQ')).toEqual({ kind: 'empty' });
    expect(parseDateText('31/02/2026', 'es-GQ')).toEqual({ kind: 'invalid' });
    expect(parseDateText('12/ab/2026', 'es-GQ')).toEqual({ kind: 'invalid' });
    expect(parseDateText('17/12/202', 'es-GQ')).toEqual({ kind: 'invalid' });
  });

  it('pasa de ISO a fecha local y vuelve sin mover el día (nada de UTC)', () => {
    for (const iso of ['2026-01-01', '2026-03-29', '2026-10-25', '2026-12-31', '2024-02-29']) {
      const date = isoToLocalDate(iso);
      expect(date?.getHours()).toBe(0);
      expect(localDateToIso(date as Date)).toBe(iso);
    }
    expect(isoToLocalDate('2026-02-30')).toBeUndefined();
  });
});

describe('DateField', () => {
  it('muestra el valor ISO como DD/MM/AAAA y entrega ISO al escribir', () => {
    const onValue = vi.fn();
    render(<Harness initial="2026-03-05" onValue={onValue} />);
    expect(field()).toHaveValue('05/03/2026');
    expect(field()).toHaveAttribute('placeholder', 'DD/MM/AAAA');
    fireEvent.change(field(), { target: { value: '17/12/2026' } });
    expect(shownValue()).toBe('2026-12-17');
    expect(onValue).toHaveBeenLastCalledWith('2026-12-17');
    // Mientras no sea una fecha, el formulario recibe el texto tal cual (no vacío): así
    // un campo opcional mal escrito no se toma por «sin fecha» y el formulario lo rechaza.
    fireEvent.change(field(), { target: { value: '17/12/20' + '2' } });
    expect(shownValue()).toBe('17/12/202');
    fireEvent.change(field(), { target: { value: '' } });
    expect(shownValue()).toBe('');
  });

  it('completa lo tecleado al salir del campo y avisa si no es una fecha', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.type(field(), '1/3/26');
    expect(shownValue()).toBe('2026-03-01');
    await user.tab();
    expect(field()).toHaveValue('01/03/2026');

    await user.clear(field());
    await user.type(field(), '31/02/2026');
    await user.tab();
    expect(shownValue()).toBe('31/02/2026');
    expect(field()).toHaveAttribute('aria-invalid', 'true');
    expect(
      screen.getByText('Escribe la fecha como DD/MM/AAAA, por ejemplo 17/12/2026.'),
    ).toBeInTheDocument();
    // Lo escrito se conserva para corregirlo.
    expect(field()).toHaveValue('31/02/2026');
  });

  it('rechaza al escribir una fecha fuera de min/max', async () => {
    const user = userEvent.setup();
    render(<Harness min="2026-01-01" max="2026-12-17" />);
    await user.type(field(), '18/12/2026');
    await user.tab();
    expect(field()).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByText('La fecha no puede ser posterior al 17/12/2026.')).toBeInTheDocument();
    await user.clear(field());
    await user.type(field(), '31/12/2025');
    await user.tab();
    expect(screen.getByText('La fecha no puede ser anterior al 01/01/2026.')).toBeInTheDocument();
  });

  it('el error del formulario manda sobre el de rango y se asocia al campo', () => {
    render(<Harness error="El storno no puede ir a otro ejercicio." />);
    expect(field()).toHaveAttribute('aria-invalid', 'true');
    expect(field()).toHaveAccessibleDescription(/El storno no puede ir a otro ejercicio\.$/);
  });

  it('elige el día en el calendario, con los días fuera de rango desactivados', async () => {
    const user = userEvent.setup();
    render(<Harness initial="2026-12-10" min="2026-12-05" max="2026-12-17" />);
    await user.click(screen.getByRole('button', { name: 'Abrir el calendario' }));
    const calendar = screen.getByRole('dialog', { name: 'Calendario' });
    const grid = within(calendar).getByRole('grid');
    // Lunes primero en español.
    expect(grid.querySelector('th')).toHaveAttribute('aria-label', expect.stringMatching(/lunes/i));
    expect(within(grid).getByRole('button', { name: /, 18 de diciembre de 2026/ })).toBeDisabled();
    expect(within(grid).getByRole('button', { name: /, 4 de diciembre de 2026/ })).toBeDisabled();
    await user.click(within(grid).getByRole('button', { name: /, 15 de diciembre de 2026/ }));
    expect(shownValue()).toBe('2026-12-15');
    expect(field()).toHaveValue('15/12/2026');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(field()).toHaveFocus();
  });

  it('se abre con Alt+flecha abajo, Esc lo cierra y devuelve el foco; «Hoy» elige hoy', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(field());
    await user.keyboard('{Alt>}{ArrowDown}{/Alt}');
    const calendar = screen.getByRole('dialog', { name: 'Calendario' });
    expect(calendar).toContainElement(document.activeElement as HTMLElement);
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(field()).toHaveFocus();

    await user.keyboard('{Alt>}{ArrowDown}{/Alt}');
    await user.click(screen.getByRole('button', { name: 'Hoy' }));
    expect(shownValue()).toBe('2026-12-17');
  });

  it('Esc dentro del calendario no llega a quien contiene el campo (un diálogo)', async () => {
    const user = userEvent.setup();
    const outer = vi.fn();
    render(
      <div
        onKeyDown={(event) => {
          if (event.key === 'Escape') outer();
        }}
      >
        <Harness />
      </div>,
    );
    await user.click(screen.getByRole('button', { name: 'Abrir el calendario' }));
    await user.keyboard('{Escape}');
    expect(outer).not.toHaveBeenCalled();
  });

  it('un clic fuera lo cierra', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByRole('button', { name: 'Abrir el calendario' }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Fuera' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('el botón «Hoy» se desactiva si hoy queda fuera del rango', async () => {
    const user = userEvent.setup();
    render(<Harness max="2025-12-31" />);
    await user.click(screen.getByRole('button', { name: 'Abrir el calendario' }));
    expect(screen.getByRole('button', { name: 'Hoy' })).toBeDisabled();
    // Se abre en el último mes permitido.
    expect(screen.getByRole('grid')).toHaveAccessibleName(/diciembre.*2025/i);
  });

  it('en francés: JJ/MM/AAAA, calendario en francés y lunes primero', async () => {
    await act(() => i18n.changeLanguage('fr'));
    const user = userEvent.setup();
    render(<Harness initial="2026-03-05" />);
    expect(field()).toHaveValue('05/03/2026');
    expect(field()).toHaveAttribute('placeholder', 'JJ/MM/AAAA');
    await user.click(screen.getByRole('button', { name: 'Ouvrir le calendrier' }));
    const grid = screen.getByRole('grid');
    expect(grid).toHaveAccessibleName(/mars 2026/i);
    expect(grid.querySelector('th')).toHaveAttribute('aria-label', expect.stringMatching(/lundi/i));
    expect(screen.getByRole('button', { name: 'Aujourd’hui' })).toBeInTheDocument();
  });

  it('en inglés: formato local en-GB (DD/MM/YYYY)', async () => {
    await act(() => i18n.changeLanguage('en'));
    render(<Harness initial="2026-03-05" />);
    expect(field()).toHaveValue('05/03/2026');
    expect(field()).toHaveAttribute('placeholder', 'DD/MM/YYYY');
    fireEvent.change(field(), { target: { value: '7/4/2026' } });
    expect(shownValue()).toBe('2026-04-07');
  });

  it('si el valor cambia desde fuera (periodo rápido), el texto se actualiza', () => {
    function Outside() {
      const [value, setValue] = useState('2026-01-01');
      return (
        <>
          <DateField label="Desde" value={value} onChange={setValue} />
          <button type="button" onClick={() => setValue('2026-11-30')}>
            Mes pasado
          </button>
        </>
      );
    }
    render(<Outside />);
    fireEvent.click(screen.getByRole('button', { name: 'Mes pasado' }));
    expect(screen.getByLabelText('Desde')).toHaveValue('30/11/2026');
  });
});
