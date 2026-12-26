import {
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
  type SyntheticEvent,
  useEffect,
  useId,
  useRef,
} from 'react';
import { LeaveDialog } from './Dialog';
import { Icon } from './Icon';
import { LeaveContext, useLeaveGuard } from './leaveGuard';
import styles from './SidePanel.module.css';

export interface SidePanelProps {
  /** Título del panel (lo anuncia el lector de pantalla como nombre del diálogo). */
  title: ReactNode;
  /** Bajo el título: estado, referencia, etc. */
  meta?: ReactNode | undefined;
  /** Nombre accesible del botón de cerrar («Cerrar la factura»). */
  closeLabel: string;
  /** Esc, el botón de cerrar o pulsar el fondo. Se llama una sola vez por apertura. */
  onClose: () => void;
  /** Acciones fijas al pie (la principal a la derecha). */
  footer?: ReactNode | undefined;
  /**
   * Elemento que recibe el foco al cerrar (la fila de la que se abrió). Si no hay o ya
   * no está en la página, el que tenía el foco al abrir.
   */
  returnFocus?: (() => HTMLElement | null | undefined) | undefined;
  /** Mientras se guarda no se puede cerrar. */
  busy?: boolean;
  children: ReactNode;
}

/**
 * Panel lateral derecho modal (docs/diseno.md, «Panel lateral»): entra desde la derecha
 * sobre la pantalla actual, con el fondo desenfocado. `<dialog>` nativo con `showModal`:
 * el resto de la página queda inerte (foco atrapado) y sin desplazamiento. Abierto
 * mientras está montado.
 */
export function SidePanel({
  title,
  meta,
  closeLabel,
  onClose,
  footer,
  returnFocus,
  busy = false,
  children,
}: SidePanelProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const onCloseRef = useRef(onClose);
  const returnFocusRef = useRef(returnFocus);
  const closedRef = useRef(false);
  const pressedBackdrop = useRef(false);
  const { leave, ...guard } = useLeaveGuard(ref);
  useEffect(() => {
    onCloseRef.current = onClose;
    returnFocusRef.current = returnFocus;
  }, [onClose, returnFocus]);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closedRef.current = false;
    if (!dialog.open) dialog.showModal();
    closeRef.current?.focus();
    return () => {
      if (dialog.open) dialog.close();
      const target = returnFocusRef.current?.();
      if (target?.isConnected) target.focus();
      else if (opener?.isConnected) opener.focus();
    };
  }, []);

  const close = () => {
    if (busy || closedRef.current) return;
    leave(() => {
      closedRef.current = true;
      onCloseRef.current();
    });
  };

  /** El evento viene de este panel y no de un diálogo abierto dentro de él. */
  const own = (event: SyntheticEvent) =>
    event.target instanceof Element && event.target.closest('dialog') === ref.current;

  return (
    <dialog
      ref={ref}
      className={styles.panel}
      aria-labelledby={titleId}
      aria-modal="true"
      onCancel={(event) => {
        if (event.target !== event.currentTarget) return;
        event.preventDefault();
        close();
      }}
      onKeyDown={(event: KeyboardEvent) => {
        if (event.key !== 'Escape' || event.defaultPrevented || !own(event)) return;
        event.preventDefault();
        close();
      }}
      // Solo cierra si se pulsa y se suelta en el fondo: arrastrar al seleccionar texto
      // del panel y soltar fuera no lo cierra.
      onPointerDown={(event: PointerEvent) => {
        pressedBackdrop.current = event.target === event.currentTarget;
      }}
      onClick={(event) => {
        const backdrop = event.target === event.currentTarget && pressedBackdrop.current;
        pressedBackdrop.current = false;
        if (backdrop) close();
      }}
    >
      <div className={styles.frame}>
        <header className={styles.header}>
          <div className={styles.heading}>
            <h2 id={titleId} className={styles.title}>
              {title}
            </h2>
            {meta !== undefined && <div className={styles.meta}>{meta}</div>}
          </div>
          <button
            ref={closeRef}
            type="button"
            className={styles.close}
            aria-label={closeLabel}
            title={closeLabel}
            disabled={busy}
            onClick={close}
          >
            <Icon name="close" />
          </button>
        </header>
        <LeaveContext value={leave}>
          <div className={styles.body}>{children}</div>
          {footer !== undefined && <footer className={styles.footer}>{footer}</footer>}
        </LeaveContext>
      </div>
      {guard.pending && <LeaveDialog stay={guard.stay} discard={guard.discard} />}
    </dialog>
  );
}
