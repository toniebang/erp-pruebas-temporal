import { useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { Icon } from '../components/Icon';
import styles from './Users.module.css';

/** El menú sale del área desplazable de la tabla, incluso en la última fila. */
export function RowActions({ name, children }: { name: string; children: ReactNode }) {
  const { t } = useTranslation();
  const label = t('users.actionsFor', { name });
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);

  useLayoutEffect(() => {
    const button = trigger.current;
    const box = panel.current;
    if (!open || !button || !box) return;
    const rect = button.getBoundingClientRect();
    const left = Math.min(rect.right, window.innerWidth - 8) - box.offsetWidth;
    const below = rect.bottom + 4;
    const top =
      below + box.offsetHeight <= window.innerHeight - 8 ? below : rect.top - box.offsetHeight - 4;
    box.style.left = `${Math.max(8, left)}px`;
    box.style.top = `${Math.max(8, top)}px`;
    box.querySelector('button')?.focus({ preventScroll: true });

    // El navegador puede notificar después del clic el desplazamiento que trajo la fila a la vista.
    const onScroll = () => {
      const current = button.getBoundingClientRect();
      if (current.top !== rect.top || current.left !== rect.left) setOpen(false);
    };

    function outside(event: Event) {
      if (
        !(event.target instanceof Node) ||
        (!box?.contains(event.target) && !button?.contains(event.target))
      )
        setOpen(false);
    }
    document.addEventListener('pointerdown', outside);
    document.addEventListener('focusin', outside);
    document.addEventListener('scroll', onScroll, true);
    window.addEventListener('resize', outside);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('focusin', outside);
      document.removeEventListener('scroll', onScroll, true);
      window.removeEventListener('resize', outside);
    };
  }, [open]);

  function close() {
    trigger.current?.focus({ preventScroll: true });
    setOpen(false);
  }

  return (
    <>
      <button
        type="button"
        className={styles.trigger}
        ref={trigger}
        aria-label={label}
        title={label}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}
      >
        <Icon name="more" size={20} />
      </button>
      {open &&
        createPortal(
          <div
            className={styles.rowActions}
            ref={panel}
            id={id}
            role="group"
            aria-label={label}
            // Cerrar en burbujeo para que el botón ejecute su acción antes de desmontar el portal.
            onClick={(event) => {
              if (event.target instanceof Element && event.target.closest('button')) close();
            }}
            onKeyDown={(event) => {
              if (event.key === 'Tab') {
                const edge = event.shiftKey
                  ? event.currentTarget.firstElementChild
                  : event.currentTarget.lastElementChild;
                if (event.target === edge) {
                  if (event.shiftKey) event.preventDefault();
                  close();
                }
              }
              if (event.key === 'Escape') {
                event.preventDefault();
                close();
              }
              if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                event.preventDefault();
                const buttons = Array.from(event.currentTarget.querySelectorAll('button'));
                const current = buttons.findIndex((item) => item === document.activeElement);
                buttons[
                  (current + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length
                ]?.focus();
              }
            }}
          >
            {children}
          </div>,
          document.body,
        )}
    </>
  );
}
