import type { ButtonHTMLAttributes } from 'react';
import { Button } from './Button';
import { Icon } from './Icon';
import styles from './ListBar.module.css';

/** «+» de una lista: añade una fila. `label` dice qué se añade (ratón y lector de pantalla). */
export function AddButton({
  label,
  ...props
}: Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'type' | 'className'> & { label: string }) {
  return (
    <Button variant="primary" className={styles.add} aria-label={label} title={label} {...props}>
      <Icon name="plus" size={18} />
    </Button>
  );
}
