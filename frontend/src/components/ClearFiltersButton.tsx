import { Icon } from './Icon';
import styles from './ClearFiltersButton.module.css';

export function ClearFiltersButton({
  label,
  disabled,
  onClick,
}: {
  label: string;
  disabled: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className={styles.clear}
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={onClick}
    >
      <Icon name="clearFilters" size={18} />
    </button>
  );
}
