import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import type { Role } from '../api/contract';
import { Button } from '../components/Button';
import { Notice } from '../components/Notice';
import { can } from '../company/permissions';
import styles from './ChartOfAccounts.module.css';

export interface EmptyChartProps {
  role: Role;
  onLoadTemplate: () => void;
  onCreate: () => void;
}

/** Plan vacío: invita a cargar la plantilla SYSCOHADA (borrador POR VERIFICAR). */
export function EmptyChart({ role, onLoadTemplate, onCreate }: EmptyChartProps) {
  const { t } = useTranslation();
  const canLoad = can(role, 'loadChartTemplate');
  const canCreate = can(role, 'createAccount');
  const titleId = useId();
  return (
    <section className={styles.empty} aria-labelledby={titleId}>
      <h2 id={titleId}>{t('chart.empty.title')}</h2>
      <p>{t('chart.empty.text')}</p>
      <Notice variant="warning">{t('chart.empty.templateDraft')}</Notice>
      {canLoad ? (
        <div className={styles.emptyActions}>
          <Button variant="primary" size="header" onClick={onLoadTemplate}>
            {t('chart.empty.loadTemplate')}
          </Button>
        </div>
      ) : (
        <p>{t('chart.empty.adminOnly')}</p>
      )}
      {canCreate && (
        <div className={styles.emptyActions}>
          <p className={styles.muted}>{t('chart.empty.createHint')}</p>
          <Button onClick={onCreate}>{t('chart.create')}</Button>
        </div>
      )}
    </section>
  );
}
