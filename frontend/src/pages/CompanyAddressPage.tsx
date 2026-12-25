import { type SyntheticEvent, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../components/Button';
import { Field } from '../components/Field';
import { LanguageSwitcher } from '../layout/LanguageSwitcher';
import { companyAddressProblem, companyUrl, SUBDOMAIN_MAX_LENGTH } from '../tenant/subdomain';
import styles from './LoginPage.module.css';

/** Lo que la página necesita de `window.location` (inyectable en las pruebas). */
export type PageLocation = Pick<Location, 'protocol' | 'port' | 'assign'>;

/**
 * Página «Tu empresa» del dominio raíz (D-115, D-262): se escribe la dirección completa de
 * la empresa (vale también solo el subdominio) y se va a `<subdominio>.<dominio base>`, con
 * el mismo esquema y puerto. No inicia sesión, no llama a la API y no lista empresas: no dice si una
 * dirección existe (lo sabrá el usuario al llegar a ella).
 */
export function CompanyAddressPage({
  baseDomain,
  location,
}: {
  baseDomain: string;
  location: PageLocation;
}) {
  const { t } = useTranslation();
  const [value, setValue] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitting) return;
    const { subdomain, problem } = companyAddressProblem(value, baseDomain);
    if (problem !== null) {
      setError(
        t(`companyAddress.errors.${problem}`, {
          address: subdomain,
          max: SUBDOMAIN_MAX_LENGTH,
          domain: baseDomain,
        }),
      );
      inputRef.current?.focus();
      return;
    }
    setError(null);
    setSubmitting(true);
    location.assign(companyUrl(subdomain, baseDomain, location));
  };

  return (
    <main className={styles.screen}>
      <p className={styles.brand}>{t('app.name')}</p>
      <div className={styles.panel}>
        <div className={styles.heading}>
          <h1 className={styles.longTitle}>{t('companyAddress.title')}</h1>
        </div>
        <form className={styles.form} onSubmit={onSubmit} noValidate>
          <Field
            ref={inputRef}
            label={t('companyAddress.label')}
            name="company-address"
            type="text"
            inputMode="url"
            autoComplete="off"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            autoFocus
            // Sin maxLength: el navegador cortaría lo pegado antes de limpiarlo y podría
            // dejar otra empresa. La longitud se valida al enviar (tooLong).
            value={value}
            onChange={(event) => setValue(event.target.value)}
            placeholder={t('companyAddress.placeholder', { domain: baseDomain })}
            error={error}
          />
          <Button type="submit" variant="primary" size="header" disabled={submitting}>
            {submitting ? t('companyAddress.submitting') : t('companyAddress.submit')}
          </Button>
        </form>
      </div>
      <footer className={styles.footer}>
        <LanguageSwitcher tone="text" />
        <p>{t('companyAddress.rights', { year: new Date().getFullYear() })}</p>
      </footer>
    </main>
  );
}
