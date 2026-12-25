import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { type CompanyMembership, type CountedPage, LIST_PAGE_SIZE } from '../api/contract';
import type { MemberRow } from '../api/usersContract';
import { useAuth, useCurrentUser } from '../auth/authContext';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Notice } from '../components/Notice';
import { PageHeader } from '../components/PageHeader';
import { Pager } from '../components/Pager';
import { QueryBoundary } from '../components/QueryBoundary';
import { SafeText } from '../components/SafeText';
import { Table } from '../components/Table';
import { useCompany } from '../company/useCompany';
import { useSetDashboardAccess } from '../data/dashboardQueries';
import { useMembers } from '../data/userQueries';
import { isSelf, memberName } from '../users/memberName';
import { userErrorMessage } from '../users/userErrors';
import styles from './DashboardAccess.module.css';

/**
 * Ajustes › «Dashboard de Inicio» (D-186, docs/dashboard.md §6), solo administradores:
 * quién ve el dashboard. Los administradores aparecen con el acceso fijo; a los demás se
 * les concede o retira con un interruptor, que se guarda al momento (con auditoría).
 */
export function DashboardAccessPage() {
  const company = useCompany();
  return <DashboardAccess key={company.id} company={company} />;
}

function pageCount(data: CountedPage<unknown>, page: number): number {
  const counted = Math.max(1, Math.ceil(data.count / LIST_PAGE_SIZE));
  return data.hasNext ? Math.max(counted, page + 1) : Math.max(page, counted);
}

function DashboardAccess({ company }: { company: CompanyMembership }) {
  const { t } = useTranslation();
  const user = useCurrentUser();
  const { reconcile } = useAuth();
  const [page, setPage] = useState(1);
  const members = useMembers(company.id, page);
  const mutation = useSetDashboardAccess(company.id);
  const [message, setMessage] = useState<string | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);

  const change = (member: MemberRow, canView: boolean) => {
    setMessage(null);
    setPendingId(member.id);
    mutation.mutate(
      { memberId: member.id, canView },
      {
        onSuccess: () => {
          const name = memberName(member);
          setMessage(
            canView
              ? t('dashboard.access.granted', { name })
              : t('dashboard.access.revoked', { name }),
          );
          if (isSelf(member, user.email)) reconcile();
        },
        onSettled: () => setPendingId(null),
      },
    );
  };

  const knownError = mutation.isError ? userErrorMessage(mutation.error, t) : null;

  return (
    <section className={styles.page}>
      <PageHeader
        eyebrow={t('dashboard.access.eyebrow')}
        title={t('dashboard.access.title')}
        intro={t('dashboard.access.intro')}
      />
      {message && <Notice variant="success">{message}</Notice>}
      {mutation.isError &&
        (knownError ? (
          <Notice variant="error">{knownError.message}</Notice>
        ) : (
          <ApiErrorNotice error={mutation.error} title={t('dashboard.access.saveError')} />
        ))}
      <QueryBoundary
        query={members}
        loadingText={t('dashboard.access.loading')}
        errorTitle={t('dashboard.access.error')}
      >
        {(data) => (
          <>
            <Table<MemberRow>
              caption={t('dashboard.access.caption')}
              hideCaption
              rows={data.results}
              rowKey={(member) => member.id}
              columns={[
                {
                  key: 'name',
                  header: t('users.members.columns.name'),
                  render: (member) =>
                    member.fullName.trim() === '' ? (
                      <span className={styles.secondary}>{t('users.members.noName')}</span>
                    ) : (
                      <span className={styles.strong}>
                        <SafeText text={member.fullName} />
                      </span>
                    ),
                },
                {
                  key: 'email',
                  header: t('users.members.columns.email'),
                  render: (member) => <SafeText text={member.email} />,
                },
                {
                  key: 'role',
                  header: t('users.members.columns.role'),
                  render: (member) => t(`roles.${member.role}`),
                },
                {
                  key: 'access',
                  header: t('dashboard.access.column'),
                  render: (member) =>
                    member.role === 'hr' ? (
                      '—'
                    ) : member.role === 'admin' ? (
                      <span className={styles.always}>{t('dashboard.access.always')}</span>
                    ) : (
                      <label className={styles.switch}>
                        <input
                          type="checkbox"
                          role="switch"
                          checked={member.canViewDashboard === true}
                          disabled={pendingId !== null}
                          aria-label={t('dashboard.access.switchLabel', {
                            name: memberName(member),
                          })}
                          onChange={(event) => change(member, event.target.checked)}
                        />
                        <span aria-hidden="true">
                          {pendingId === member.id
                            ? t('dashboard.access.saving')
                            : member.canViewDashboard === true
                              ? t('dashboard.access.yes')
                              : t('dashboard.access.no')}
                        </span>
                      </label>
                    ),
                },
              ]}
            />
            <Pager
              label={t('dashboard.access.pages')}
              page={page}
              pages={pageCount(data, page)}
              onPage={setPage}
              busy={members.isPlaceholderData}
            />
            <p className={styles.note}>{t('dashboard.access.note')}</p>
          </>
        )}
      </QueryBoundary>
    </section>
  );
}
