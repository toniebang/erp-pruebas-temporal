import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { asLanguage } from '../i18n/languages';
import { formatAmount, type FormatAmountOptions } from './amount';
import { apiConfig } from '../api/config';
import { formatDate, formatDateTime, formatInstantDate, formatMonth } from './date';
import { intlLocale } from './locale';
import { formatTimeAgo } from './relativeTime';

/** Formateadores ligados al idioma actual de la interfaz. */
export function useFormat() {
  const { i18n } = useTranslation();
  const locale = intlLocale(asLanguage(i18n.language));
  return useMemo(() => {
    const clock = new Intl.DateTimeFormat(locale, {
      timeZone: apiConfig.businessTimeZone,
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
    });
    return {
      locale,
      amount: (value: string, options?: FormatAmountOptions) =>
        formatAmount(value, locale, options),
      date: (isoDate: string) => formatDate(isoDate, locale),
      month: (isoDate: string) => formatMonth(isoDate, locale),
      time: (date: Date) => clock.format(date),
      /** Instante del servidor en la hora de Malabo. */
      dateTime: (isoInstant: string) =>
        formatDateTime(isoInstant, locale, apiConfig.businessTimeZone),
      /** Día de un instante del servidor en Malabo. */
      instantDate: (isoInstant: string) =>
        formatInstantDate(isoInstant, locale, apiConfig.businessTimeZone),
      /** «hace 3 días» entre dos instantes del servidor (no usa el reloj del navegador). */
      timeAgo: (fromIso: string, nowIso: string) => formatTimeAgo(fromIso, nowIso, locale),
    };
  }, [locale]);
}
