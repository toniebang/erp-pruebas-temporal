import { useTranslation } from 'react-i18next';
import { Button } from './Button';
import styles from './Pager.module.css';

export interface PagerProps {
  /** Nombre de la navegación («Páginas de la lista de terceros»). */
  label: string;
  page: number;
  pages: number;
  onPage: (page: number) => void;
  /** Mientras llega la página pedida, los botones se desactivan. */
  busy?: boolean;
}

/** Paginación de una lista o informe del servidor: «Anterior», «Página 2 de 5», «Siguiente». */
export function Pager({ label, page, pages, onPage, busy = false }: PagerProps) {
  const { t } = useTranslation();
  if (pages <= 1) return null;
  return (
    <nav aria-label={label} className={styles.pager}>
      <Button onClick={() => onPage(page - 1)} disabled={busy || page <= 1}>
        {t('pager.previous')}
      </Button>
      <span className={styles.position}>{t('pager.position', { page, pages })}</span>
      <Button onClick={() => onPage(page + 1)} disabled={busy || page >= pages}>
        {t('pager.next')}
      </Button>
    </nav>
  );
}
