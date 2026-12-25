/**
 * Periodo opcional: un campo vacío significa «sin límite», pero un texto que no es una
 * fecha no debe aplicarse como si estuviera vacío.
 */
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import '../i18n';
import { PeriodFilter } from './PeriodFilter';

function setup() {
  const onApply = vi.fn();
  render(<PeriodFilter value={{ dateFrom: '', dateTo: '' }} optional onApply={onApply} />);
  return { onApply, user: userEvent.setup() };
}

describe('PeriodFilter opcional', () => {
  it('con los dos campos vacíos aplica el periodo sin límites', async () => {
    const { onApply, user } = setup();
    await user.click(screen.getByRole('button', { name: 'Ver periodo' }));
    expect(onApply).toHaveBeenCalledWith({ dateFrom: '', dateTo: '' });
  });

  it('un texto que no es una fecha no se aplica como «sin límite»', async () => {
    const { onApply, user } = setup();
    await user.type(screen.getByLabelText('Desde'), '31/02/2026');
    await user.click(screen.getByRole('button', { name: 'Ver periodo' }));
    expect(onApply).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Desde')).toHaveAttribute('aria-invalid', 'true');
  });

  it('una fecha escrita bien se aplica', async () => {
    const { onApply, user } = setup();
    await user.type(screen.getByLabelText('Hasta'), '15/03/2026');
    await user.click(screen.getByRole('button', { name: 'Ver periodo' }));
    expect(onApply).toHaveBeenCalledWith({ dateFrom: '', dateTo: '2026-03-15' });
  });
});
