import { useTranslation } from 'react-i18next';
import { PresenceIndicator } from '../components/PresenceIndicator';
import { useFormat } from '../format/useFormat';
import type { Presence } from './presence';

/** Estado de conexión de un miembro activo (D-195): en línea, sesión abierta o visto hace… */
export function MemberPresence({
  presence,
  serverTime,
}: {
  presence: Exclude<Presence, { kind: 'none' }>;
  serverTime: string;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const activity = (at: string | null) =>
    at === null ? undefined : t('users.presence.lastActivity', { date: format.dateTime(at) });
  switch (presence.kind) {
    case 'online':
      return (
        <PresenceIndicator
          dot="online"
          label={t('users.presence.online')}
          // El propio administrador: su última actividad registrada es anterior a esta vista.
          detail={presence.self ? undefined : activity(presence.lastSeenAt)}
        />
      );
    case 'session':
      return (
        <PresenceIndicator
          dot="idle"
          label={t('users.presence.session')}
          detail={activity(presence.lastSeenAt)}
        />
      );
    case 'seen':
      return (
        <PresenceIndicator
          label={t('users.presence.seen', { ago: format.timeAgo(presence.at, serverTime) })}
          detail={
            presence.source === 'activity'
              ? activity(presence.at)
              : t('users.presence.lastLogin', { date: format.dateTime(presence.at) })
          }
        />
      );
    case 'never':
      return <PresenceIndicator label={t('users.presence.never')} />;
  }
}
