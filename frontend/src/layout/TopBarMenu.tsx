import { type ReactNode, useEffect, useId, useRef, useState } from 'react';
import styles from './TopBarMenu.module.css';
import bar from './TopBar.module.css';

/**
 * Botón de la barra superior con su desplegable («Actividad reciente», «Avisos»). Se cierra
 * con Esc (el foco vuelve al botón), al pulsar fuera o al salir con el tabulador.
 */
export function TopBarMenu({
  title,
  label = title,
  icon,
  caption,
  action,
  onOpen,
  children,
}: {
  /** Título del desplegable. */
  title: string;
  /** Nombre del botón, si dice más que el título (p. ej. cuántos avisos hay). */
  label?: string;
  icon: ReactNode;
  caption?: ReactNode;
  /** Acción de la cabecera. El foco vuelve al botón: la acción puede quitarse a sí misma. */
  action?: { label: string; onClick: () => void } | undefined;
  onOpen?: () => void;
  children: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    const list = panel.current;
    if (list && list.getBoundingClientRect().bottom > window.innerHeight) {
      list.scrollIntoView({ block: 'nearest' });
    }
    const outside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);

  return (
    <div
      ref={root}
      className={styles.wrapper}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(event) => {
        if (open && event.key === 'Escape') {
          event.stopPropagation();
          setOpen(false);
          trigger.current?.focus();
        }
      }}
    >
      <button
        type="button"
        ref={trigger}
        title={label}
        aria-label={label}
        className={styles.button}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => {
          if (!open) onOpen?.();
          setOpen(!open);
        }}
      >
        <span className={styles.icon}>{icon}</span>
        {caption && <span className={styles.caption}>{caption}</span>}
      </button>
      {open && (
        <section ref={panel} id={id} aria-label={title} className={`${styles.menu} ${bar.recent}`}>
          <div className={bar.recentHeader}>
            <strong>{title}</strong>
            {action && (
              <button
                type="button"
                onClick={() => {
                  trigger.current?.focus();
                  action.onClick();
                }}
              >
                {action.label}
              </button>
            )}
          </div>
          {children(() => setOpen(false))}
        </section>
      )}
    </div>
  );
}
