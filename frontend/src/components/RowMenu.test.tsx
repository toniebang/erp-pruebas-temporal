import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { RowMenu } from './RowMenu';

function setup() {
  const selected = vi.fn();
  const items = ['Editar ficha', 'Contrato', 'Anular empleado'].map((label, index) => ({
    label,
    icon: 'more' as const,
    danger: index === 2,
    onSelect: () => {
      selected(label);
    },
  }));
  render(
    <>
      <RowMenu label="Acciones de Elisa" items={items} />
      <button type="button">Siguiente</button>
    </>,
  );
  const trigger = screen.getByRole('button', { name: 'Acciones de Elisa' });
  return { trigger, selected, user: userEvent.setup() };
}

const item = (name: string) => screen.getByRole('menuitem', { name });

describe('RowMenu', () => {
  it('al abrir enfoca la primera acción y marca la de anular como peligrosa', async () => {
    const { trigger, user } = setup();
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    await user.click(trigger);
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    expect(trigger).toHaveAttribute('aria-controls', screen.getByRole('menu').id);
    expect(item('Editar ficha')).toHaveFocus();
    expect(item('Anular empleado')).toHaveAttribute('data-danger', 'true');
    expect(item('Contrato')).not.toHaveAttribute('data-danger');
  });

  it('las flechas recorren las acciones de forma circular', async () => {
    const { trigger, user } = setup();
    await user.click(trigger);
    await user.keyboard('{ArrowDown}');
    expect(item('Contrato')).toHaveFocus();
    await user.keyboard('{ArrowDown}{ArrowDown}');
    expect(item('Editar ficha')).toHaveFocus();
    await user.keyboard('{ArrowUp}');
    expect(item('Anular empleado')).toHaveFocus();
    await user.keyboard('{ArrowUp}');
    expect(item('Contrato')).toHaveFocus();
  });

  it('Inicio y Fin saltan a la primera y a la última acción', async () => {
    const { trigger, user } = setup();
    await user.click(trigger);
    await user.keyboard('{End}');
    expect(item('Anular empleado')).toHaveFocus();
    await user.keyboard('{Home}');
    expect(item('Editar ficha')).toHaveFocus();
  });

  it('Tab cierra el menú sin ejecutar ninguna acción', async () => {
    const { trigger, selected, user } = setup();
    await user.click(trigger);
    await user.tab();
    expect(screen.queryByRole('menu')).toBeNull();
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    expect(trigger).not.toHaveAttribute('aria-controls');
    expect(selected).not.toHaveBeenCalled();
  });

  it('Esc cierra y devuelve el foco al botón', async () => {
    const { trigger, user } = setup();
    await user.click(trigger);
    await user.keyboard('{ArrowDown}{Escape}');
    expect(screen.queryByRole('menu')).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it('Intro ejecuta la acción enfocada una sola vez y cierra el menú', async () => {
    const { trigger, selected, user } = setup();
    await user.click(trigger);
    await user.keyboard('{End}{Enter}');
    expect(selected).toHaveBeenCalledTimes(1);
    expect(selected).toHaveBeenCalledWith('Anular empleado');
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('un clic fuera, el desplazamiento o el cambio de tamaño lo cierran', async () => {
    const { trigger, selected, user } = setup();
    await user.click(trigger);
    await user.click(screen.getByRole('button', { name: 'Siguiente' }));
    expect(screen.queryByRole('menu')).toBeNull();
    await user.click(trigger);
    fireEvent.scroll(window);
    expect(screen.queryByRole('menu')).toBeNull();
    await user.click(trigger);
    fireEvent(window, new Event('resize'));
    expect(screen.queryByRole('menu')).toBeNull();
    expect(selected).not.toHaveBeenCalled();
  });

  it('un segundo clic en el botón cierra el menú', async () => {
    const { trigger, user } = setup();
    await user.click(trigger);
    await user.click(trigger);
    expect(screen.queryByRole('menu')).toBeNull();
  });
});
