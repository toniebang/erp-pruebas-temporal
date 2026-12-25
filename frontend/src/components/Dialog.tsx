import {
  type MouseEvent,
  type PointerEvent,
  type ReactNode,
  useEffect,
  useId,
  useRef,
} from 'react';
import { Icon, type IconName } from './Icon';
import styles from './Dialog.module.css';

export interface DialogProps {
  title: string;
  /** Qué se hace, de un vistazo. Decorativo: el significado lo da el título. */
  icon: IconName;
  /** `danger`: borra o retira algo. `warning`: corrige o reinicia algo ya hecho. */
  tone?: 'primary' | 'warning' | 'danger';
  className?: string | undefined;
  /** Esc o «Cancelar». No se llama mientras `busy` (una petición en curso). */
  onClose: () => void;
  busy?: boolean;
  /** Formularios largos (p. ej. la ficha de un tercero): 720 px en lugar de 560. */
  wide?: boolean;
  /**
   * Diálogos de elección sin datos que perder (p. ej. «Nueva factura»): se cierran
   * también al pulsar el fondo, que va desenfocado como el del panel lateral.
   */
  lightDismiss?: boolean;
  children: ReactNode;
}

const FOCUSABLE = 'input:not([disabled]), select:not([disabled]), textarea, button:not([disabled])';

/**
 * Diálogo modal nativo: abierto mientras está montado. Atrapa el foco, Esc lo cierra,
 * enfoca el primer campo y al cerrarse devuelve el foco a quien lo abrió.
 */
export function Dialog({
  title,
  icon,
  tone = 'primary',
  className,
  onClose,
  busy = false,
  wide = false,
  lightDismiss = false,
  children,
}: DialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const pressedBackdrop = useRef(false);
  const titleId = useId();
  const onCloseRef = useRef(onClose);
  const busyRef = useRef(busy);
  useEffect(() => {
    onCloseRef.current = onClose;
    busyRef.current = busy;
  }, [onClose, busy]);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    if (!dialog.open) dialog.showModal();
    // `data-autofocus` elige el primer foco; si no, el primer campo o botón.
    (
      dialog.querySelector<HTMLElement>('[data-autofocus]') ??
      dialog.querySelector<HTMLElement>(FOCUSABLE)
    )?.focus();
    return () => {
      if (dialog.open) dialog.close();
      opener?.focus();
    };
  }, []);

  return (
    <dialog
      ref={ref}
      className={[
        styles.dialog,
        styles[tone],
        className,
        wide && styles.wide,
        lightDismiss && styles.light,
      ]
        .filter(Boolean)
        .join(' ')}
      aria-labelledby={titleId}
      aria-busy={busy || undefined}
      onCancel={(event) => {
        event.preventDefault();
        if (!busyRef.current) onCloseRef.current();
      }}
      // Solo si se pulsa y se suelta en el fondo (fuera de la caja): arrastrar desde
      // dentro y soltar fuera no lo cierra. El relleno del diálogo también tiene como
      // destino el propio <dialog>: por eso se mira la posición, no solo el destino.
      {...(lightDismiss && {
        onPointerDown: (event: PointerEvent<HTMLDialogElement>) => {
          pressedBackdrop.current = outside(event);
        },
        onClick: (event: MouseEvent<HTMLDialogElement>) => {
          const backdrop = outside(event) && pressedBackdrop.current;
          pressedBackdrop.current = false;
          if (backdrop && !busyRef.current) onCloseRef.current();
        },
      })}
    >
      <header className={styles.header}>
        <span className={styles.mark}>
          <Icon name={icon} size={22} />
        </span>
        <h2 id={titleId} className={styles.title}>
          {title}
        </h2>
      </header>
      {children}
    </dialog>
  );
}

function outside(event: MouseEvent<HTMLDialogElement>): boolean {
  if (event.target !== event.currentTarget) return false;
  const box = event.currentTarget.getBoundingClientRect();
  return (
    event.clientX < box.left ||
    event.clientX > box.right ||
    event.clientY < box.top ||
    event.clientY > box.bottom
  );
}

/** Fila de botones al pie de un diálogo: la acción principal a la derecha. */
export function DialogActions({ children }: { children: ReactNode }) {
  return <div className={styles.actions}>{children}</div>;
}
