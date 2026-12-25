import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { type CompanyMembership, type CountedPage, LIST_PAGE_SIZE } from '../api/contract';
import { isApiError } from '../api/errors';
import type { Invitation, Member } from '../api/usersContract';
import { useAuth, useCurrentUser } from '../auth/authContext';
import { Icon } from '../components/Icon';
import { Notice } from '../components/Notice';
import { ListBar } from '../components/ListBar';
import { AddButton } from '../components/AddButton';
import { ListSearch } from '../components/ListSearch';
import { ListHeader } from '../components/PageHeader';
import { Pager } from '../components/Pager';
import { QueryBoundary } from '../components/QueryBoundary';
import { useCompany } from '../company/useCompany';
import { useDebouncedValue } from '../components/useDebouncedValue';
import { useInvitations, useMembers } from '../data/userQueries';
import { stripControlChars } from '../format/unicodeText';
import { useFormat } from '../format/useFormat';
import { asLanguage } from '../i18n/languages';
import { ChangeRoleDialog } from './ChangeRoleDialog';
import { InvitationActionDialog, type InvitationAction } from './InvitationActionDialog';
import { InvitationsTable } from './InvitationsTable';
import { type InviteFormValues, InviteUserDialog } from './InviteUserDialog';
import { isSelf, memberName } from './memberName';
import { MembersTable } from './MembersTable';
import { RemoveAccessDialog } from './RemoveAccessDialog';
import { ResetTwoFactorDialog } from './ResetTwoFactorDialog';
import { RoleHelpButton } from './RoleHelp';
import styles from './Users.module.css';

type OpenDialog =
  | { kind: 'role'; member: Member }
  | { kind: 'remove'; member: Member }
  | { kind: 'resetTwoFactor'; member: Member }
  | { kind: 'invite' }
  | { kind: 'invitation'; invitation: Invitation; action: InvitationAction };

/**
 * «Usuarios» (D-152, solo administradores): quién tiene acceso a la empresa y con qué rol,
 * y las invitaciones pendientes. Cambiar el rol, retirar el acceso, invitar, reenviar y
 * cancelar piden confirmación.
 */
export function UsersPage() {
  const company = useCompany();
  // `key`: si la sesión pasa a otra empresa, nada de la anterior queda en la pantalla.
  return <Users key={company.id} company={company} />;
}

/** Número de páginas de una lista de DRF (`hasNext` manda si el tamaño cambiara). */
function pageCount(data: CountedPage<unknown>, page: number): number {
  const counted = Math.max(1, Math.ceil(data.count / LIST_PAGE_SIZE));
  return data.hasNext ? Math.max(counted, page + 1) : Math.max(page, counted);
}

function Users({ company }: { company: CompanyMembership }) {
  const { t, i18n } = useTranslation();
  const format = useFormat();
  const user = useCurrentUser();
  const { reconcile } = useAuth();
  const [memberPage, setMemberPage] = useState(1);
  const [invitationPage, setInvitationPage] = useState(1);
  const [text, setText] = useState('');
  const search = useDebouncedValue(text.trim(), 300);
  const members = useMembers(company.id, memberPage, search);
  const refreshLabel = members.isFetching
    ? t('users.members.refreshing')
    : t('users.members.refresh');
  const invitations = useInvitations(company.id, invitationPage);
  const [dialog, setDialog] = useState<OpenDialog | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const emptyInvite = (): InviteFormValues => ({
    email: '',
    role: 'viewer',
    language: asLanguage(i18n.language),
  });
  const [inviteDraft, setInviteDraft] = useState<InviteFormValues>(emptyInvite);

  // La página pedida ya no existe (la lista ha encogido): se vuelve a la primera.
  const gone = (error: unknown) => isApiError(error) && error.kind === 'notFound';
  if (memberPage > 1 && gone(members.error)) setMemberPage(1);
  if (invitationPage > 1 && gone(invitations.error)) setInvitationPage(1);

  const open = (next: OpenDialog) => {
    setMessage(null);
    setDialog(next);
  };
  const close = () => setDialog(null);

  return (
    <section className={styles.page}>
      <ListHeader
        title={t('users.title')}
        intro={t('users.intro', { company: stripControlChars(company.name) })}
      />
      {message && <Notice variant="success">{message}</Notice>}

      <section className={styles.section} aria-labelledby="users-members">
        <h2 id="users-members" className="visually-hidden">
          {t('users.members.title')}
        </h2>
        <ListBar
          search={
            <ListSearch
              label={t('users.members.search')}
              maxLength={200}
              value={text}
              onChange={(event) => {
                setText(event.target.value);
                setMemberPage(1);
              }}
            />
          }
          collapsible={false}
          status={members.data && t('users.members.count', { count: members.data.count })}
          actions={<AddButton label={t('users.invite')} onClick={() => open({ kind: 'invite' })} />}
        >
          <RoleHelpButton />
          {/* El estado de conexión cambia sin avisar: se puede pedir el último al servidor. */}
          <button
            type="button"
            className={`${styles.helpButton} ${styles.refreshButton}`}
            title={refreshLabel}
            aria-label={refreshLabel}
            aria-busy={members.isFetching}
            disabled={members.isFetching}
            onClick={() => {
              void members.refetch();
            }}
          >
            <Icon name="refresh" size={18} />
          </button>
        </ListBar>
        <QueryBoundary
          query={members}
          loadingText={t('users.members.loading')}
          errorTitle={t('users.members.loadError')}
        >
          {(data) => (
            <>
              {data.results.length === 0 && <Notice>{t('users.members.noResults')}</Notice>}
              <MembersTable
                members={data.results}
                serverTime={data.serverTime}
                sessionEmail={user.email}
                onChangeRole={(member) => open({ kind: 'role', member })}
                onRemove={(member) => open({ kind: 'remove', member })}
                onResetTwoFactor={(member) => open({ kind: 'resetTwoFactor', member })}
              />
              <p className={styles.note}>{t('users.presence.note')}</p>
              {data.results.some((member) => !member.userIsActive) && (
                <p className={styles.note}>{t('users.members.deactivatedNote')}</p>
              )}
              <Pager
                label={t('users.members.pager')}
                page={memberPage}
                pages={pageCount(data, memberPage)}
                busy={members.isPlaceholderData}
                onPage={setMemberPage}
              />
            </>
          )}
        </QueryBoundary>
      </section>

      <section className={styles.section} aria-labelledby="users-invitations">
        <h2 id="users-invitations">{t('users.invitations.title')}</h2>
        <p className={styles.sectionIntro}>{t('users.invitations.intro')}</p>
        <QueryBoundary
          query={invitations}
          loadingText={t('users.invitations.loading')}
          errorTitle={t('users.invitations.loadError')}
        >
          {(data) =>
            data.count === 0 && invitationPage === 1 ? (
              <p className={styles.empty}>{t('users.invitations.empty')}</p>
            ) : (
              <>
                <InvitationsTable
                  invitations={data.results}
                  onResend={(invitation) =>
                    open({ kind: 'invitation', invitation, action: 'resend' })
                  }
                  onCancel={(invitation) =>
                    open({ kind: 'invitation', invitation, action: 'cancel' })
                  }
                />
                <Pager
                  label={t('users.invitations.pager')}
                  page={invitationPage}
                  pages={pageCount(data, invitationPage)}
                  busy={invitations.isPlaceholderData}
                  onPage={setInvitationPage}
                />
              </>
            )
          }
        </QueryBoundary>
      </section>

      {dialog?.kind === 'role' && (
        <ChangeRoleDialog
          companyId={company.id}
          member={dialog.member}
          self={isSelf(dialog.member, user.email)}
          onClose={close}
          onDone={(member) => {
            close();
            setMessage(
              t('users.roleDialog.done', {
                name: memberName(member),
                role: t(`roles.${member.role}`),
              }),
            );
            // Su propio rol: se concilia la sesión (sin rol de administrador, esta
            // pantalla desaparece).
            if (isSelf(member, user.email)) reconcile();
          }}
        />
      )}
      {dialog?.kind === 'remove' && (
        <RemoveAccessDialog
          companyId={company.id}
          companyName={company.name}
          member={dialog.member}
          self={isSelf(dialog.member, user.email)}
          onClose={close}
          onDone={(member) => {
            close();
            setMessage(t('users.removeDialog.done', { name: memberName(member) }));
            // Su propio acceso: la sesión pasa a «No tienes acceso a esta empresa».
            if (isSelf(member, user.email)) reconcile();
          }}
        />
      )}
      {dialog?.kind === 'resetTwoFactor' && (
        <ResetTwoFactorDialog
          companyId={company.id}
          member={dialog.member}
          onClose={close}
          onDone={(member) => {
            close();
            setMessage(t('users.resetTwoFactorDialog.done', { name: memberName(member) }));
          }}
        />
      )}
      {dialog?.kind === 'invite' && (
        <InviteUserDialog
          companyId={company.id}
          values={inviteDraft}
          onChange={setInviteDraft}
          onClose={close}
          onInvited={(invitation) => {
            close();
            setInviteDraft(emptyInvite());
            setMessage(
              t('users.inviteDialog.done', {
                email: stripControlChars(invitation.email),
                expires: format.dateTime(invitation.expiresAt),
              }),
            );
          }}
        />
      )}
      {dialog?.kind === 'invitation' && (
        <InvitationActionDialog
          companyId={company.id}
          invitation={dialog.invitation}
          action={dialog.action}
          onClose={close}
          onDone={(invitation, action) => {
            close();
            const email = stripControlChars(invitation.email);
            setMessage(
              action === 'resend'
                ? t('users.resendDialog.done', {
                    email,
                    expires: format.dateTime(invitation.expiresAt),
                  })
                : t('users.cancelDialog.done', { email }),
            );
          }}
        />
      )}
    </section>
  );
}
