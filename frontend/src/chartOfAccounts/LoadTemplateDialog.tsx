import { useTranslation } from 'react-i18next';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { Notice } from '../components/Notice';
import { useLoadChartTemplate } from '../data/accountingQueries';
import { asLanguage } from '../i18n/languages';
import styles from './ChartOfAccounts.module.css';

export interface LoadTemplateDialogProps {
  companyId: string;
  onClose: () => void;
  onLoaded: (accountsCreated: number) => void;
}

/**
 * Confirma la carga de la plantilla SYSCOHADA. Los nombres se cargan en el idioma de
 * la interfaz: el backend guarda un único nombre por cuenta.
 */
export function LoadTemplateDialog({ companyId, onClose, onLoaded }: LoadTemplateDialogProps) {
  const { t, i18n } = useTranslation();
  const mutation = useLoadChartTemplate(companyId);
  const language = asLanguage(i18n.language);

  const confirm = () => {
    if (mutation.isPending) return;
    mutation.reset();
    mutation.mutate(language, { onSuccess: (result) => onLoaded(result.accountsCreated) });
  };

  return (
    <Dialog
      icon="accounts"
      title={t('chart.template.title')}
      onClose={onClose}
      busy={mutation.isPending}
    >
      <div className={styles.form}>
        <Notice variant="warning">{t('chart.empty.templateDraft')}</Notice>
        <p>{t('chart.template.text')}</p>
        <p>
          {t('chart.template.language', {
            language: t(`chart.template.languageNames.${language}`),
          })}
        </p>
        {mutation.isError && <ApiErrorNotice error={mutation.error} />}
        <DialogActions>
          <Button onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel')}
          </Button>
          <Button variant="primary" onClick={confirm} disabled={mutation.isPending}>
            {mutation.isPending ? t('chart.template.submitting') : t('chart.template.submit')}
          </Button>
        </DialogActions>
      </div>
    </Dialog>
  );
}
