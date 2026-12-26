import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { fetchNotices, type Notice } from '../api/notices';
import { useServices } from '../app/servicesContext';
import { useCompany } from '../company/useCompany';
import { Icon } from '../components/Icon';
import { queryKeys } from '../data/queryKeys';
import { useFormat } from '../format/useFormat';
import styles from './TopBarMenu.module.css';
import { TopBarMenu } from './TopBarMenu';
import { TopBarOption } from './TopBarOption';

const REFRESH = 5 * 60_000;

/**
 * Campana de avisos (D-153, D-297): lo que espera al administrador. Cada aviso lleva a donde
 * se resuelve y desaparece solo al resolverlo. Se consulta de fondo: si falla, lo dice el
 * desplegable y nada más de la pantalla cambia.
 */
export function Notices() {
  const { t } = useTranslation();
  const fmt = useFormat();
  const { client } = useServices();
  const company = useCompany();
  const { data, isError, refetch } = useQuery({
    queryKey: queryKeys.notices(company.id),
    queryFn: ({ signal }) => fetchNotices(client, signal),
    refetchInterval: REFRESH,
    retry: false,
    meta: { background: true },
  });
  const count = isError ? 0 : (data?.length ?? 0);
  const option = (notice: Notice, close: () => void) => {
    const values = { count: notice.count, month: fmt.month(notice.month) };
    return notice.kind === 'payroll_ready' ? (
      <TopBarOption
        key={notice.kind + notice.month}
        to={'/payroll/monthly?month=' + notice.month.slice(0, 7)}
        icon="invoice"
        text={t('notices.payrollReady', values)}
        title={t('notices.payrollMonth', values)}
        onClick={close}
      />
    ) : (
      <TopBarOption
        key={notice.kind}
        to={'/periods?year=' + encodeURIComponent(notice.fiscalYear)}
        icon="periods"
        text={t('notices.periodsOldest', values)}
        title={t('notices.periodsOverdue', values)}
        onClick={close}
      />
    );
  };
  return (
    <TopBarMenu
      title={t('notices.title')}
      label={count > 0 ? t('notices.label', { count }) : t('notices.title')}
      icon={
        <>
          <Icon name="bell" size={22} />
          {count > 0 && <span className={styles.badge}>{count}</span>}
        </>
      }
      onOpen={() => void refetch()}
    >
      {(close) => (
        <>
          {isError && <p role="alert">{t('notices.error')}</p>}
          {!isError && !data && <p>{t('notices.loading')}</p>}
          {!isError && data?.length === 0 && <p>{t('notices.empty')}</p>}
          {!isError && data?.map((notice) => option(notice, close))}
        </>
      )}
    </TopBarMenu>
  );
}
