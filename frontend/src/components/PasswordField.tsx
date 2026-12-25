import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Field, type FieldProps } from './Field';
import { Icon } from './Icon';
import styles from './PasswordField.module.css';

/** Campo de contraseña con el botón del ojo para verla u ocultarla. */
export function PasswordField(props: Omit<FieldProps, 'type' | 'suffix' | 'adornment'>) {
  const { t } = useTranslation();
  const [shown, setShown] = useState(false);
  return (
    <Field
      {...props}
      type={shown ? 'text' : 'password'}
      adornment={
        <button
          type="button"
          className={styles.reveal}
          aria-label={t('common.showPassword')}
          aria-pressed={shown}
          onClick={() => setShown((value) => !value)}
        >
          <Icon name={shown ? 'show' : 'hide'} size={18} />
        </button>
      }
    />
  );
}
