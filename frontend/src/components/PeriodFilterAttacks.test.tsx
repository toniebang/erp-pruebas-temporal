/**
 * Pruebas de ataque del filtro de periodo (commit 1cfdfae): un texto que no es una
 * fecha nunca llega a `onApply` como vacío («sin límite»), escriba lo que escriba el
 * usuario y en el campo que sea.
 */
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import '../i18n';
import { PeriodFilter } from './PeriodFilter';

function setup(value = { dateFrom: '', dateTo: '' }, optional = true) {
  const onApply = vi.fn();
  render(<PeriodFilter value={value} optional={optional} onApply={onApply} />);
  return { onApply, user: userEvent.setup() };
}

const apply = () => fireEvent.click(screen.getByRole('button', { name: 'Ver periodo' }));
const from = () => screen.getByLabelText('Desde');
const to = () => screen.getByLabelText('Hasta');

const INVALID_TEXTS: [string, string][] = [
  ['31 de febrero', '31/02/2026'],
  ['29 de febrero no bisiesto', '29/02/2026'],
  ['año de 1 cifra', '1/1/1'],
  ['año de 5 cifras', '1/1/20266'],
  ['letras', 'hoy'],
  ['espacio de ancho cero solo', '​'],
  ['marca RTL sola', '‏'],
  ['NUL solo', '\u0000'],
  ['cifras arábigo-índicas', '١٧/١٢/٢٠٢٦'],
  ['cifras de ancho completo', '１７/１２/２０２６'],
  ['ISO con hora', '2026-12-17T10:00'],
  ['solo separadores', '//'],
  ['texto enorme', '9'.repeat(50_000)],
  ['inyección', "' OR 1=1 --"],
];

describe('PeriodFilter opcional: texto inválido nunca se aplica como vacío', () => {
  it.each(INVALID_TEXTS)('«Desde» con %s', (_name, text) => {
    const { onApply } = setup();
    fireEvent.change(from(), { target: { value: text } });
    apply();
    expect(onApply).not.toHaveBeenCalled();
    expect(from()).toHaveAttribute('aria-invalid', 'true');
  });

  it.each(INVALID_TEXTS)('«Hasta» con %s y «Desde» válido', (_name, text) => {
    const { onApply } = setup();
    fireEvent.change(from(), { target: { value: '01/01/2026' } });
    fireEvent.change(to(), { target: { value: text } });
    apply();
    expect(onApply).not.toHaveBeenCalled();
    expect(to()).toHaveAttribute('aria-invalid', 'true');
  });

  it('con un periodo ya aplicado, sustituirlo por un texto inválido no lo quita', () => {
    const { onApply } = setup({ dateFrom: '2026-01-01', dateTo: '2026-03-31' });
    fireEvent.change(from(), { target: { value: '31/02/2026' } });
    fireEvent.change(to(), { target: { value: 'xx' } });
    apply();
    expect(onApply).not.toHaveBeenCalled();
  });

  it('Intro dentro del campo tampoco aplica un texto inválido', async () => {
    const { onApply, user } = setup();
    await user.type(from(), '31/02/2026{Enter}');
    expect(onApply).not.toHaveBeenCalled();
  });

  it('tras corregir el texto, se aplica la fecha corregida', () => {
    const { onApply } = setup();
    fireEvent.change(from(), { target: { value: '31/02/2026' } });
    apply();
    expect(onApply).not.toHaveBeenCalled();
    fireEvent.change(from(), { target: { value: '28/02/2026' } });
    apply();
    expect(onApply).toHaveBeenCalledExactlyOnceWith({ dateFrom: '2026-02-28', dateTo: '' });
  });

  it('borrar el texto inválido vuelve a permitir «sin límite»', () => {
    const { onApply } = setup();
    fireEvent.change(from(), { target: { value: '31/02/2026' } });
    fireEvent.change(from(), { target: { value: '   ' } });
    apply();
    expect(onApply).toHaveBeenCalledExactlyOnceWith({ dateFrom: '', dateTo: '' });
  });

  it('cada llamada a onApply lleva solo fechas ISO reales o vacías', () => {
    const { onApply } = setup();
    for (const [, text] of INVALID_TEXTS) {
      fireEvent.change(from(), { target: { value: text } });
      apply();
    }
    fireEvent.change(from(), { target: { value: '29/02/2024' } });
    apply();
    for (const [period] of onApply.mock.calls as [{ dateFrom: string; dateTo: string }][]) {
      for (const date of [period.dateFrom, period.dateTo])
        expect(date === '' || /^\d{4}-\d{2}-\d{2}$/.test(date)).toBe(true);
    }
    expect(onApply).toHaveBeenCalledExactlyOnceWith({ dateFrom: '2024-02-29', dateTo: '' });
  });
});

describe('PeriodFilter obligatorio', () => {
  it('vacío o inválido no se aplica', () => {
    const { onApply } = setup({ dateFrom: '', dateTo: '' }, false);
    apply();
    fireEvent.change(from(), { target: { value: '01/01/2026' } });
    fireEvent.change(to(), { target: { value: '​' } });
    apply();
    expect(onApply).not.toHaveBeenCalled();
  });
});
