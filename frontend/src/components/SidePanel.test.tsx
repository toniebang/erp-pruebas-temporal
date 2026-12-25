import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { SidePanel } from './SidePanel';

function Harness({
  onClose,
  useReturnFocus = false,
}: {
  onClose: () => void;
  useReturnFocus?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Abrir
      </button>
      <button type="button" id="target">
        Fila
      </button>
      {open && (
        <SidePanel
          title="Factura 7"
          meta={<span>Borrador</span>}
          closeLabel="Cerrar"
          returnFocus={useReturnFocus ? () => document.getElementById('target') : undefined}
          onClose={() => {
            onClose();
            setOpen(false);
          }}
          footer={<button type="button">Registrar</button>}
        >
          <p>Contenido</p>
        </SidePanel>
      )}
    </>
  );
}

describe('SidePanel', () => {
  it('diálogo modal con nombre, foco en «Cerrar» y vuelta del foco a quien lo abrió', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<Harness onClose={onClose} />);
    const opener = screen.getByRole('button', { name: 'Abrir' });
    await user.click(opener);
    const panel = screen.getByRole('dialog', { name: 'Factura 7' });
    expect(panel).toHaveAttribute('aria-modal', 'true');
    expect(screen.getByRole('button', { name: 'Cerrar' })).toHaveFocus();
    expect(screen.getByText('Borrador')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Registrar' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cerrar' }));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(opener).toHaveFocus();
  });

  it('`returnFocus` manda sobre quien lo abrió', async () => {
    const user = userEvent.setup();
    render(<Harness onClose={vi.fn()} useReturnFocus />);
    await user.click(screen.getByRole('button', { name: 'Abrir' }));
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByRole('button', { name: 'Fila' })).toHaveFocus();
  });

  it('Esc del navegador (cancel) y la tecla a la vez: un solo cierre', () => {
    const onClose = vi.fn();
    const { rerender } = render(
      <SidePanel title="T" closeLabel="Cerrar" onClose={onClose}>
        <p>x</p>
      </SidePanel>,
    );
    const panel = screen.getByRole('dialog');
    fireEvent.keyDown(screen.getByRole('button', { name: 'Cerrar' }), { key: 'Escape' });
    fireEvent(panel, new Event('cancel', { cancelable: true }));
    rerender(
      <SidePanel title="T" closeLabel="Cerrar" onClose={onClose}>
        <p>x</p>
      </SidePanel>,
    );
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('arrastrar desde dentro y soltar en el fondo no lo cierra', () => {
    const onClose = vi.fn();
    render(
      <SidePanel title="T" closeLabel="Cerrar" onClose={onClose}>
        <p>Texto</p>
      </SidePanel>,
    );
    const panel = screen.getByRole('dialog');
    fireEvent.pointerDown(screen.getByText('Texto'));
    fireEvent.click(panel);
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.pointerDown(panel);
    fireEvent.click(panel);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('con cambios sin guardar, el fondo no lo cierra; ocupado, no lo cierra nada', () => {
    const onClose = vi.fn();
    const panel = (props: { busy?: boolean; dirty?: boolean }) => (
      <SidePanel title="T" closeLabel="Cerrar" onClose={onClose} {...props}>
        <p>Texto</p>
      </SidePanel>
    );
    const { rerender } = render(panel({ dirty: true }));
    const dialog = screen.getByRole('dialog');
    fireEvent.pointerDown(dialog);
    fireEvent.click(dialog);
    expect(onClose).not.toHaveBeenCalled();
    rerender(panel({ busy: true }));
    fireEvent.keyDown(screen.getByText('Texto'), { key: 'Escape' });
    expect(screen.getByRole('button', { name: 'Cerrar' })).toBeDisabled();
    expect(onClose).not.toHaveBeenCalled();
    rerender(panel({ dirty: true }));
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar' }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
