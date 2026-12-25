import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { BalanceLoader } from './BalanceLoader';

it('dice qué se está cargando y esconde el dibujo a los lectores de pantalla', () => {
  const { container } = render(<BalanceLoader>Cargando la ficha…</BalanceLoader>);
  expect(screen.getByRole('status')).toHaveTextContent('Cargando la ficha…');
  expect(container.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
});
