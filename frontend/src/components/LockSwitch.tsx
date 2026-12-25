import { useTranslation } from 'react-i18next';
import { Icon } from './Icon';
import styles from './LockSwitch.module.css';

export interface LockSwitchProps {
  /** Nombre de lo que se protege; el estado lo dan `aria-checked` y el texto de al lado. */
  label: string;
  /** Estado confirmado por el servidor: no cambia al pulsar, sino al terminar la gestión. */
  locked: boolean;
  /** Lo que hace al pulsarlo (tooltip). */
  hint?: string | undefined;
  disabled?: boolean;
  onClick: () => void;
}

/** Interruptor con candado: abierto (desactivado) o cerrado (activado). */
export function LockSwitch({ label, locked, hint, disabled = false, onClick }: LockSwitchProps) {
  const { t } = useTranslation();
  return (
    <button
      type="button"
      role="switch"
      aria-checked={locked}
      aria-label={label}
      title={hint}
      disabled={disabled}
      className={styles.switch}
      onClick={onClick}
    >
      <span className={styles.track}>
        <span className={styles.thumb}>
          <Icon name={locked ? 'locked' : 'unlocked'} size={18} />
        </span>
      </span>
      <span className={styles.state}>{t(locked ? 'common.on' : 'common.off')}</span>
    </button>
  );
}
