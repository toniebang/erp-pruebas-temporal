import { useTranslation } from 'react-i18next';
import { Field, type FieldProps } from './Field';
import { Icon } from './Icon';
import styles from './ListBar.module.css';

/** Buscador de una lista. `label` dice por qué campos busca (lector de pantalla y ratón). */
export function ListSearch(props: Omit<FieldProps, 'type'>) {
  const { t } = useTranslation();
  return (
    <div className={styles.search}>
      <Icon name="search" size={16} />
      <Field
        type="search"
        autoComplete="off"
        placeholder={t('list.search')}
        title={props.label}
        {...props}
      />
    </div>
  );
}
