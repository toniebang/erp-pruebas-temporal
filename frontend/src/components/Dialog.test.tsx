import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { Combobox } from './Combobox';
import { Dialog, DialogActions, DialogCancel } from './Dialog';
import { SidePanel } from './SidePanel';

const WARNING = '¿Salir sin guardar?';

function Form({ onClose, dirty, busy }: { onClose: () => void; dirty?: boolean; busy?: boolean }) {
  const [text, setText] = useState('guardado');
  const [account, setAccount] = useState('');
  return (
    <Dialog
      icon="edit"
      title="Editar"
      onClose={onClose}
      {...(dirty !== undefined && { dirty })}
      {...(busy !== undefined && { busy })}
    >
      <label>
        Nombre
        <input value={text} onChange={(event) => setText(event.target.value)} />
      </label>
      <label>
        Activo
        <input type="checkbox" />
      </label>
      <Combobox
        label="Cuenta"
        options={[{ value: '1', label: 'Caja' }]}
        inputValue={account}
        onInputChange={setAccount}
        onSelect={(option) => setAccount(option.label)}
        emptyText="Nada"
      />
      <DialogActions>
        <DialogCancel onClick={onClose}>Cancelar</DialogCancel>
      </DialogActions>
    </Dialog>
  );
}

const warning = () => screen.queryByRole('dialog', { name: WARNING });

describe('aviso de cambios sin guardar', () => {
  it('sin cambios, Esc y «Cancelar» cierran sin preguntar', async () => {
    const user = userEvent.setup();
    const close = vi.fn();
    render(<Form onClose={close} />);
    await user.click(screen.getByLabelText('Nombre'));
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: 'Cancelar' }));
    expect(close).toHaveBeenCalledTimes(2);
    expect(warning()).toBeNull();
  });

  it.each([
    ['Esc', (user: ReturnType<typeof userEvent.setup>) => user.keyboard('{Escape}')],
    [
      '«Cancelar»',
      (user: ReturnType<typeof userEvent.setup>) =>
        user.click(screen.getByRole('button', { name: 'Cancelar' })),
    ],
    [
      'el navegador',
      () => {
        fireEvent(
          screen.getByRole('dialog', { name: 'Editar' }),
          new Event('cancel', { cancelable: true }),
        );
        return Promise.resolve();
      },
    ],
    [
      'el gesto «atrás»',
      () => {
        screen.getByRole<HTMLDialogElement>('dialog', { name: 'Editar' }).close();
        return Promise.resolve();
      },
    ],
  ])('con texto escrito, salir con %s pregunta antes', async (_, leave) => {
    const user = userEvent.setup();
    const close = vi.fn();
    render(<Form onClose={close} />);
    await user.type(screen.getByLabelText('Nombre'), '!');
    await leave(user);
    expect(await screen.findByRole('dialog', { name: WARNING })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Seguir editando' })).toHaveFocus();
    expect(close).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Seguir editando' }));
    expect(warning()).toBeNull();
    expect(screen.getByLabelText('Nombre')).toHaveValue('guardado!');

    await leave(user);
    await user.click(await screen.findByRole('button', { name: 'Salir sin guardar' }));
    expect(close).toHaveBeenCalledOnce();
  });

  it('Esc en el aviso vuelve al cuadro, con lo escrito', async () => {
    const user = userEvent.setup();
    const close = vi.fn();
    render(<Form onClose={close} />);
    await user.type(screen.getByLabelText('Nombre'), '!');
    await user.keyboard('{Escape}{Escape}');
    expect(warning()).toBeNull();
    expect(close).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Nombre')).toHaveFocus();
  });

  it('si se deja todo como estaba, no pregunta', async () => {
    const user = userEvent.setup();
    const close = vi.fn();
    render(<Form onClose={close} />);
    await user.type(screen.getByLabelText('Nombre'), '!{Backspace}');
    await user.keyboard('{Escape}');
    expect(close).toHaveBeenCalledOnce();
  });

  it('cuentan también las casillas y las listas', async () => {
    const user = userEvent.setup();
    const close = vi.fn();
    render(<Form onClose={close} />);
    await user.click(screen.getByLabelText('Activo'));
    await user.click(screen.getByRole('button', { name: 'Cancelar' }));
    expect(warning()).not.toBeNull();
    await user.click(screen.getByRole('button', { name: 'Seguir editando' }));
    await user.click(screen.getByLabelText('Activo'));

    await user.click(screen.getByRole('combobox'));
    await user.click(await screen.findByRole('option', { name: 'Caja' }));
    await user.click(screen.getByRole('button', { name: 'Cancelar' }));
    expect(warning()).not.toBeNull();
    expect(close).not.toHaveBeenCalled();
  });

  it('`dirty` avisa de lo que ya no está en los campos', async () => {
    const user = userEvent.setup();
    const close = vi.fn();
    render(<Form onClose={close} dirty />);
    await user.keyboard('{Escape}');
    expect(warning()).not.toBeNull();
    expect(close).not.toHaveBeenCalled();
  });

  it('mientras se guarda ni cierra ni pregunta', async () => {
    const user = userEvent.setup();
    const close = vi.fn();
    render(<Form onClose={close} busy />);
    await user.type(screen.getByLabelText('Nombre'), '!');
    await user.keyboard('{Escape}');
    expect(warning()).toBeNull();
    expect(close).not.toHaveBeenCalled();
  });

  it('cerrar la pestaña solo pregunta si hay cambios', async () => {
    const user = userEvent.setup();
    const { unmount } = render(<Form onClose={vi.fn()} />);
    const unload = () => {
      const event = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };
    expect(unload()).toBe(false);
    await user.type(screen.getByLabelText('Nombre'), '!');
    expect(unload()).toBe(true);
    unmount();
    expect(unload()).toBe(false);
  });

  it('el panel lateral pregunta igual con Esc, el botón de cerrar y el fondo', async () => {
    const user = userEvent.setup();
    const close = vi.fn();
    render(
      <SidePanel title="Ajustes" closeLabel="Cerrar los ajustes" onClose={close}>
        <input aria-label="Tipo" />
      </SidePanel>,
    );
    const panel = screen.getByRole('dialog', { name: 'Ajustes' });
    const ways = [
      () => user.keyboard('{Escape}'),
      () => user.click(screen.getByRole('button', { name: 'Cerrar los ajustes' })),
      () => user.click(panel),
    ];
    await user.type(screen.getByLabelText('Tipo'), '5');
    for (const way of ways) {
      await way();
      expect(warning()).not.toBeNull();
      await user.click(screen.getByRole('button', { name: 'Seguir editando' }));
      expect(close).not.toHaveBeenCalled();
    }
    await user.click(screen.getByRole('button', { name: 'Cerrar los ajustes' }));
    await user.click(screen.getByRole('button', { name: 'Salir sin guardar' }));
    expect(close).toHaveBeenCalledOnce();
  });
});
