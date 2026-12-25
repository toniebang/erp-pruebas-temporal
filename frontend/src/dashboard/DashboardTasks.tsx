import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import type { Status, Task } from '../closing/closeStatus';
import { Icon, type IconName } from '../components/Icon';
import styles from './Dashboard.module.css';

const ICON: Record<Task['status'], IconName> = {
  done: 'confirmed',
  pending: 'pending',
  manual: 'review',
};

/**
 * Tareas del ejercicio (docs/dashboard.md §4.11): la respuesta de close-status tal cual,
 * para que coincida con «Tareas de cierre». Las manuales se muestran como «Revisión
 * manual». El pie nunca dice que se puede cerrar.
 */
export function DashboardTasks({ yearId, status }: { yearId: string; status: Status }) {
  const { t } = useTranslation();
  const titleId = useId();
  const manual = status.tasks.filter((task) => task.status === 'manual').length;
  const destination = (task: Task) =>
    task.key === 'periods' ? '/periods?year=' + encodeURIComponent(yearId) : '/closing';
  const stateText = (task: Task) =>
    task.status === 'manual'
      ? t('dashboard.tasks.manual')
      : task.status === 'done'
        ? t('dashboard.tasks.done')
        : // Los cuadres de libros llevan una diferencia (importe), no un recuento: aquí no
          // se muestran importes, solo «Pendiente».
          task.key === 'issued' || task.key === 'received'
          ? t('dashboard.tasks.pendingOne')
          : t('dashboard.tasks.pending', { count: task.count });
  return (
    <section className={styles.block} aria-labelledby={titleId}>
      <h2 id={titleId} className={styles.blockTitle}>
        {t('dashboard.tasks.title')}
      </h2>
      <ul role="list" className={styles.rows}>
        {status.tasks.map((task) => (
          <li key={task.key} className={styles.task} data-status={task.status}>
            <Icon name={ICON[task.status]} size={16} className={styles.taskIcon} />
            <span className={styles.rowMain}>
              {task.status === 'pending' ? (
                <Link to={destination(task)}>{t(`closing.${task.key}`)}</Link>
              ) : (
                <span>{t(`closing.${task.key}`)}</span>
              )}
              <span className={styles.rowHint}>{stateText(task)}</span>
            </span>
          </li>
        ))}
      </ul>
      <p className={styles.muted}>
        {status.pending === 0
          ? t('dashboard.tasks.footerClear', { count: manual })
          : t('dashboard.tasks.footerPending', { pending: status.pending, count: manual })}
      </p>
      <Link to="/closing" className={styles.footLink}>
        {t('dashboard.tasks.open')}
      </Link>
    </section>
  );
}
