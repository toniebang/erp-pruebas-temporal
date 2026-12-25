import { useTranslation } from 'react-i18next';
import type { ChartCompletion } from '../api/contract';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { useCompleteChartTemplate } from '../data/accountingQueries';
import { asLanguage } from '../i18n/languages';
import styles from './ChartOfAccounts.module.css';

export interface CompleteChartDialogProps {
  companyId: string;
  completion: ChartCompletion;
  onClose: () => void;
  onDone: (accountsCreated: number) => void;
}

/**
 * Confirma las cuentas oficiales que se añaden a un plan que ya tiene cuentas. Dice
 * cuántas son, cuáles no caben, con el motivo, y qué cuentas propias cambian de sitio.
 */
export function CompleteChartDialog({
  companyId,
  completion,
  onClose,
  onDone,
}: CompleteChartDialogProps) {
  const { t, i18n } = useTranslation();
  const mutation = useCompleteChartTemplate(companyId);
  const language = asLanguage(i18n.language);

  const confirm = () => {
    if (mutation.isPending) return;
    mutation.reset();
    mutation.mutate(language, { onSuccess: (result) => onDone(result.accountsCreated) });
  };

  return (
    <Dialog
      icon="accounts"
      title={t('chart.complete.title')}
      onClose={onClose}
      busy={mutation.isPending}
    >
      <div className={styles.form}>
        <p>{t('chart.complete.text', { count: completion.missing })}</p>
        <p>
          {t('chart.template.language', {
            language: t(`chart.template.languageNames.${language}`),
          })}
        </p>
        {completion.skipped.length > 0 && (
          <>
            <p>{t('chart.complete.omitted', { count: completion.omitted })}</p>
            <ul className={styles.skipped}>
              {completion.skipped.map((branch) => (
                <li key={branch.code}>
                  <span>
                    <strong className="num">{branch.code}</strong> {branch.name}:{' '}
                    {t(`chart.complete.reasons.${branch.reason}`)}
                  </span>
                  <span className={`${styles.skippedCodes} num`}>{branch.omitted.join(', ')}</span>
                </li>
              ))}
            </ul>
          </>
        )}
        {completion.moved.length > 0 && (
          <>
            <p>{t('chart.complete.moved')}</p>
            <ul className={styles.skipped}>
              {completion.moved.map((account) => (
                <li key={account.code}>
                  <span>
                    <strong className="num">{account.code}</strong> {account.name}
                  </span>
                  <span className={styles.skippedCodes}>
                    {t('chart.complete.under', {
                      code: account.parentCode,
                      name: account.parentName,
                    })}
                  </span>
                </li>
              ))}
            </ul>
          </>
        )}
        {mutation.isError && <ApiErrorNotice error={mutation.error} />}
        <DialogActions>
          <Button onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel')}
          </Button>
          <Button variant="primary" onClick={confirm} disabled={mutation.isPending}>
            {mutation.isPending ? t('chart.complete.submitting') : t('chart.complete.submit')}
          </Button>
        </DialogActions>
      </div>
    </Dialog>
  );
}
