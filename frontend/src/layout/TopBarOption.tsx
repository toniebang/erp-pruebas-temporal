import type { ReactNode } from 'react';
import { Link } from 'react-router';
import { Icon, type IconName } from '../components/Icon';
import styles from './TopBarMenu.module.css';

/** Una fila de un desplegable de la barra superior: icono, dos líneas y flecha. */
export function TopBarOption({
  to,
  icon,
  text,
  title,
  onClick,
}: {
  to: string;
  icon: IconName;
  text: string;
  title: ReactNode;
  onClick: () => void;
}) {
  return (
    <Link className={styles.option} to={to} onClick={onClick}>
      <Icon name={icon} size={18} />
      <span className={styles.optionBody}>
        <span className={styles.optionText}>{text}</span>
        <span className={styles.optionTitle}>{title}</span>
      </span>
      <Icon name="arrowRight" size={15} />
    </Link>
  );
}
