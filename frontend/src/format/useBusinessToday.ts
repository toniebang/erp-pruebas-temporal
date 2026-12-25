import { AuthContext } from '../auth/authContext';
import { useContext, useSyncExternalStore } from 'react';
import { apiConfig } from '../api/config';
import { todayIn } from './today';

const DAY_MS = 24 * 60 * 60 * 1000;
/** Margen tras la medianoche para no despertar un instante antes del cambio de día. */
const MIDNIGHT_MARGIN_MS = 1000;

/** Milisegundos hasta la próxima medianoche en la zona indicada (aprox. si hay cambio de hora). */
export function msUntilNextMidnight(timeZone: string, now: Date = new Date()): number {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone,
    hourCycle: 'h23',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  }).formatToParts(now);
  const part = (type: Intl.DateTimeFormatPartTypes) =>
    Number(parts.find((item) => item.type === type)?.value ?? 0);
  const elapsed =
    ((part('hour') * 60 + part('minute')) * 60 + part('second')) * 1000 + now.getMilliseconds();
  return Math.max(DAY_MS - elapsed, 0) + MIDNIGHT_MARGIN_MS;
}

function subscribe(onChange: () => void): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const schedule = () => {
    timer = setTimeout(() => {
      onChange();
      schedule();
    }, msUntilNextMidnight(apiConfig.businessTimeZone));
  };
  // Al volver a la pestaña (equipo suspendido, temporizador retrasado), se comprueba el día.
  const onVisible = () => {
    if (document.visibilityState === 'visible') onChange();
  };
  schedule();
  window.addEventListener('focus', onChange);
  document.addEventListener('visibilitychange', onVisible);
  return () => {
    clearTimeout(timer);
    window.removeEventListener('focus', onChange);
    document.removeEventListener('visibilitychange', onVisible);
  };
}

const snapshot = () => todayIn(apiConfig.businessTimeZone);

/**
 * «Hoy» (ISO) en la zona del negocio (Africa/Malabo), actualizado con la aplicación
 * abierta: al pasar la medianoche, al volver el foco o la visibilidad, y en cada repintado.
 */
export function useBusinessToday(): string {
  const local = useSyncExternalStore(subscribe, snapshot, snapshot);
  const state = useContext(AuthContext)?.state;
  if (state?.status !== 'authenticated') return local;
  const { today, localDayAtLogin } = state.user;
  // Avanzar desde la fecha del servidor al cruzar medianoche en Malabo.
  if (!today || !localDayAtLogin || today === localDayAtLogin) return local;
  return new Date(Date.parse(today) + (Date.parse(local) - Date.parse(localDayAtLogin)))
    .toISOString()
    .slice(0, 10);
}
