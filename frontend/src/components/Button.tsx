import type { ButtonHTMLAttributes } from 'react';
import styles from './Button.module.css';

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'secondary';
  /** `header`: acciones de cabecera de pantalla (44 px de alto). */
  size?: 'default' | 'header';
}

/** Botón. El texto dice lo que pasa («Emitir factura», no «Aceptar»). */
export function Button({
  variant = 'secondary',
  size = 'default',
  type = 'button',
  className,
  ...props
}: ButtonProps) {
  const classes = [
    styles.button,
    styles[variant],
    size === 'header' ? styles.header : '',
    className,
  ]
    .filter(Boolean)
    .join(' ');
  return <button type={type} className={classes} {...props} />;
}
