import { useTranslation } from 'react-i18next';
import { Button } from '../components/Button';
import { Notice } from '../components/Notice';
import styles from './VersionConflictNotice.module.css';

export interface VersionConflictNoticeProps {
  /** Qué no se ha hecho: guardar, emitir, registrar o borrar. */
  action: 'edit' | 'issue' | 'register' | 'delete';
  /** Vuelve a pedir la factura al servidor. Nunca se reintenta la acción sola. */
  onReload: () => void;
  reloading?: boolean;
  /** La recarga falló (sin conexión, error del servidor). */
  reloadFailed?: boolean;
}

/**
 * Aviso del 409 `version_conflict`: otra persona cambió el borrador mientras el usuario lo
 * tenía abierto. Dice que la acción no se ha hecho y ofrece «Recargar».
 */
export function VersionConflictNotice({
  action,
  onReload,
  reloading = false,
  reloadFailed = false,
}: VersionConflictNoticeProps) {
  const { t } = useTranslation();
  return (
    <Notice variant="error">
      <div className={styles.body}>
        <p className={styles.title}>{t('invoicing.conflict.title')}</p>
        <p>{t(`invoicing.conflict.${action}`)}</p>
        {reloadFailed && <p>{t('invoicing.conflict.reloadError')}</p>}
        <div>
          <Button onClick={onReload} disabled={reloading}>
            {reloading ? t('invoicing.conflict.reloading') : t('invoicing.conflict.reload')}
          </Button>
        </div>
      </div>
    </Notice>
  );
}
