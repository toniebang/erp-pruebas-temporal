import { type KeyboardEvent, useEffect, useId, useRef, useState } from 'react';
import { Icon, type IconName } from './Icon';
import styles from './RowMenu.module.css';

export interface RowMenuItem {
  label: string;
  icon: IconName;
  onSelect: () => void;
  /** Acción que retira algo (anular, eliminar): se pinta en rojo. */
  danger?: boolean;
}

/**
 * Menú de acciones de una fila (botón de tres puntos). Mismo comportamiento que el menú de
 * ajustes: flechas, Inicio/Fin, Esc cierra y devuelve el foco; un clic fuera, Tab, el
 * desplazamiento o el cambio de tamaño lo cierran. Se coloca con `position: fixed` para
 * que el desbordamiento de la tabla no lo recorte.
 */
export function RowMenu({
  label,
  items,
  icon = 'more',
  busy = false,
  className,
}: {
  label: string;
  items: readonly RowMenuItem[];
  /** Icono del botón, si el menú no es el de una fila (descargar un informe). */
  icon?: IconName;
  /** Acción en curso: el botón gira y no se puede abrir. */
  busy?: boolean;
  className?: string;
}) {
  const [place, setPlace] = useState<{ top: number; right: number } | null>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuId = useId();
  const open = place !== null;

  useEffect(() => {
    if (!open) return;
    menuRef.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus();
    const dismiss = () => setPlace(null);
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!menuRef.current?.contains(target) && !buttonRef.current?.contains(target)) dismiss();
    };
    document.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('scroll', dismiss, true);
    window.addEventListener('resize', dismiss);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('scroll', dismiss, true);
      window.removeEventListener('resize', dismiss);
    };
  }, [open]);

  const toggle = () => {
    if (open) {
      setPlace(null);
      return;
    }
    const rect = buttonRef.current?.getBoundingClientRect();
    setPlace(
      rect
        ? { top: rect.bottom + 4, right: Math.max(8, window.innerWidth - rect.right) }
        : { top: 0, right: 0 },
    );
  };
  const close = (returnFocus: boolean) => {
    setPlace(null);
    if (returnFocus) buttonRef.current?.focus();
  };
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const all = Array.from(
      menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [],
    );
    const index = all.indexOf(document.activeElement as HTMLElement);
    const focusAt = (next: number) => all[(next + all.length) % all.length]?.focus();
    const keys: Record<string, () => void> = {
      ArrowDown: () => focusAt(index + 1),
      ArrowUp: () => focusAt(index - 1),
      Home: () => focusAt(0),
      End: () => focusAt(all.length - 1),
      Escape: () => close(true),
    };
    if (event.key === 'Tab') {
      setPlace(null);
      return;
    }
    const run = keys[event.key];
    if (!run) return;
    event.preventDefault();
    run();
  };

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        className={className ?? styles.trigger}
        disabled={busy}
        aria-busy={busy || undefined}
        aria-label={label}
        title={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={toggle}
      >
        <Icon name={busy ? 'loading' : icon} size={18} className={busy ? styles.spin : undefined} />
      </button>
      {place && (
        <div
          ref={menuRef}
          id={menuId}
          role="menu"
          aria-label={label}
          className={styles.menu}
          style={{ top: place.top, right: place.right }}
          onKeyDown={onKeyDown}
        >
          {items.map((item) => (
            <button
              key={item.label}
              type="button"
              role="menuitem"
              tabIndex={-1}
              className={styles.item}
              data-danger={item.danger ? 'true' : undefined}
              onClick={() => {
                close(false);
                item.onSelect();
              }}
            >
              <Icon name={item.icon} size={16} className={styles.icon} />
              <span>{item.label}</span>
            </button>
          ))}
        </div>
      )}
    </>
  );
}
