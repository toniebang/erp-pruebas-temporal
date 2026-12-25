import { useTranslation } from 'react-i18next';
import type { Invitation } from '../api/usersContract';
import { Icon } from '../components/Icon';
import { RowActions } from './RowActions';
import { SafeText } from '../components/SafeText';
import { Table, type TableColumn } from '../components/Table';
import { stripControlChars } from '../format/unicodeText';
import { useFormat } from '../format/useFormat';
import styles from './Users.module.css';

export interface InvitationsTableProps {
  invitations: readonly Invitation[];
  onResend: (invitation: Invitation) => void;
  onCancel: (invitation: Invitation) => void;
}

/** Invitaciones pendientes: email, rol, quién la envió, caducidad y acciones. */
export function InvitationsTable({ invitations, onResend, onCancel }: InvitationsTableProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const columns: TableColumn<Invitation>[] = [
    {
      key: 'email',
      header: t('users.invitations.columns.email'),
      render: (invitation) => (
        <span>
          <span className={styles.strong}>
            <SafeText text={invitation.email} />
          </span>
          {invitation.lastSentAt === null && (
            <small className={styles.unconfirmed}>{t('users.invitations.unconfirmed')}</small>
          )}
        </span>
      ),
    },
    {
      key: 'role',
      header: t('users.invitations.columns.role'),
      render: (invitation) => t(`roles.${invitation.role}`),
    },
    {
      key: 'invitedBy',
      header: t('users.invitations.columns.invitedBy'),
      render: (invitation) => <SafeText text={invitation.invitedBy} />,
    },
    {
      key: 'expires',
      header: t('users.invitations.columns.expires'),
      render: (invitation) => <span className="num">{format.dateTime(invitation.expiresAt)}</span>,
    },
    {
      key: 'actions',
      header: t('users.invitations.columns.actions'),
      render: (invitation) => {
        const email = stripControlChars(invitation.email);
        return (
          <RowActions name={email}>
            <button
              type="button"
              aria-label={t('users.invitations.resendLabel', { email })}
              onClick={() => onResend(invitation)}
            >
              <Icon name="send" size={16} />
              {t('users.invitations.resend')}
            </button>
            <button
              type="button"
              className={styles.destructive}
              aria-label={t('users.invitations.cancelLabel', { email })}
              onClick={() => onCancel(invitation)}
            >
              <Icon name="close" size={16} />
              {t('users.invitations.cancel')}
            </button>
          </RowActions>
        );
      },
    },
  ];
  return (
    <Table
      caption={t('users.invitations.caption')}
      hideCaption
      columns={columns}
      rows={invitations}
      rowKey={(invitation) => invitation.id}
    />
  );
}
