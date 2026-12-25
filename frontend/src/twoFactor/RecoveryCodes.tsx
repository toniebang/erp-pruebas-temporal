import { useTranslation } from 'react-i18next';
import { useCurrentUser } from '../auth/authContext';
import { Button } from '../components/Button';
import { DialogActions } from '../components/Dialog';
import { Notice } from '../components/Notice';
import { saveFile } from '../components/saveFile';
import { stripControlChars } from '../format/unicodeText';
import { CopyButton } from './CopyButton';
import styles from './TwoFactor.module.css';

/** Los códigos de recuperación, que solo se muestran esta vez. */
export function RecoveryCodes({
  codes,
  onSaved,
}: {
  codes: readonly string[];
  onSaved: () => void;
}) {
  const { t } = useTranslation();
  const user = useCurrentUser();
  const text = codes.join('\n');

  const download = () => {
    const heading = t('twoFactor.codes.fileHeading', {
      company: stripControlChars(user.company.name),
      email: stripControlChars(user.email),
      interpolation: { escapeValue: false },
    });
    saveFile(
      new Blob([`${heading}\n\n${text}\n`], { type: 'text/plain;charset=utf-8' }),
      `${t('twoFactor.codes.fileName')}-${user.company.subdomain}.txt`,
    );
  };

  return (
    <div className={styles.stack}>
      <Notice variant="success">{t('twoFactor.codes.ready')}</Notice>
      <p>{t('twoFactor.codes.intro')}</p>
      <ul className={styles.codes} aria-label={t('twoFactor.codes.list')}>
        {codes.map((code) => (
          <li key={code}>{code}</li>
        ))}
      </ul>
      <div className={styles.row}>
        <CopyButton text={text} label={t('twoFactor.codes.copy')} />
        <Button onClick={download}>{t('twoFactor.codes.download')}</Button>
      </div>
      <DialogActions>
        <Button variant="primary" onClick={onSaved}>
          {t('twoFactor.codes.saved')}
        </Button>
      </DialogActions>
    </div>
  );
}
