import { useTranslation } from 'react-i18next';
import type { MemberRow } from '../api/usersContract';
import { Icon } from '../components/Icon';
import { RowActions } from './RowActions';
import { SafeText } from '../components/SafeText';
import { Table, type TableColumn } from '../components/Table';
import { Tag } from '../components/Tag';
import { useFormat } from '../format/useFormat';
import { MemberPresence } from './MemberPresence';
import { isSelf, memberName } from './memberName';
import { memberPresence } from './presence';
import styles from './Users.module.css';

export interface MembersTableProps {
  members: readonly MemberRow[];
  /** Hora del servidor de la lista (`server_time`): base del estado de conexión. */
  serverTime: string;
  /** Email del usuario de la sesión: su fila lleva «Tú» y figura siempre «En línea». */
  sessionEmail: string;
  onChangeRole: (member: MemberRow) => void;
  onRemove: (member: MemberRow) => void;
  onResetTwoFactor: (member: MemberRow) => void;
}

/** Usuarios con acceso a la empresa: nombre, email, rol, último acceso, estado, 2FA y acciones. */
export function MembersTable({
  members,
  serverTime,
  sessionEmail,
  onChangeRole,
  onRemove,
  onResetTwoFactor,
}: MembersTableProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const columns: TableColumn<MemberRow>[] = [
    {
      key: 'name',
      header: t('users.members.columns.name'),
      render: (member) => (
        <>
          {member.fullName.trim() === '' ? (
            <span className={styles.secondary}>{t('users.members.noName')}</span>
          ) : (
            <span className={styles.strong}>
              <SafeText text={member.fullName} />
            </span>
          )}
          {isSelf(member, sessionEmail) && (
            <span className={styles.secondary}>{t('users.members.you')}</span>
          )}
        </>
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
      key: 'lastLogin',
      header: t('users.members.columns.lastLogin'),
      render: (member) =>
        member.lastLoginAt === null ? (
          t('users.members.never')
        ) : (
          <span className="num">{format.dateTime(member.lastLoginAt)}</span>
        ),
    },
    {
      // Cuenta activa: su estado de conexión (D-195). Desactivada: la etiqueta de siempre.
      key: 'status',
      header: t('users.members.columns.status'),
      render: (member) => {
        const presence = memberPresence(member, serverTime, isSelf(member, sessionEmail));
        return presence.kind === 'none' ? (
          <Tag>{t('users.members.deactivated')}</Tag>
        ) : (
          <MemberPresence presence={presence} serverTime={serverTime} />
        );
      },
    },
    {
      key: 'twoFactor',
      header: t('users.members.columns.twoFactor'),
      render: ({ twoFactorEnabled }) => {
        if (twoFactorEnabled === undefined) return null;
        const text = t(
          twoFactorEnabled ? 'users.members.twoFactorOn' : 'users.members.twoFactorOff',
        );
        return (
          <span
            role="img"
            aria-label={text}
            title={text}
            className={twoFactorEnabled ? styles.twoFactorOn : styles.twoFactorOff}
          >
            <Icon name={twoFactorEnabled ? 'locked' : 'unlocked'} size={18} />
          </span>
        );
      },
    },
    {
      key: 'actions',
      header: t('users.members.columns.actions'),
      render: (member) => {
        const name = memberName(member);
        return (
          <RowActions name={name}>
            <button
              type="button"
              aria-label={t('users.members.changeRoleLabel', { name })}
              onClick={() => onChangeRole(member)}
            >
              <Icon name="users" size={16} />
              {t('users.members.changeRole')}
            </button>
            {member.twoFactorEnabled === true && !isSelf(member, sessionEmail) && (
              <button
                type="button"
                aria-label={t('users.members.resetTwoFactorLabel', { name })}
                onClick={() => onResetTwoFactor(member)}
              >
                <Icon name="security" size={16} />
                {t('users.members.resetTwoFactor')}
              </button>
            )}
            <button
              type="button"
              className={styles.destructive}
              aria-label={t('users.members.removeLabel', { name })}
              onClick={() => onRemove(member)}
            >
              <Icon name="removeUser" size={16} />
              {t('users.members.remove')}
            </button>
          </RowActions>
        );
      },
    },
  ];
  return (
    <Table
      caption={t('users.members.caption')}
      hideCaption
      columns={columns}
      rows={members}
      rowKey={(member) => member.id}
    />
  );
}
