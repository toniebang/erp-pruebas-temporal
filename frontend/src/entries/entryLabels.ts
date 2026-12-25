import type { TFunction } from 'i18next';
import { stripControlChars } from '../format/unicodeText';
import type { Account, Party } from '../api/contract';
import type { EntryDetail } from '../api/entryContract';
import { accountLabel } from './entryForm';

/** Como mucho estas sugerencias a la vez: con más, se sigue escribiendo para afinar. */
export const ACCOUNT_SUGGESTIONS = 30;

/** Sin acentos y en minúsculas, para buscar «caja» en «Caja» o «credito» en «Crédito». */
function fold(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();
}

/**
 * Cuentas que admiten asientos y coinciden con lo escrito: por prefijo del código o por
 * cualquier parte del nombre (sin distinguir acentos ni mayúsculas). Primero las de
 * código, en orden de código.
 */
export function matchAccounts(accounts: readonly Account[], text: string): Account[] {
  const query = fold(text.trim());
  const accepting = accounts.filter((account) => account.acceptsEntries);
  if (query === '') return accepting.slice(0, ACCOUNT_SUGGESTIONS);
  const byCode = accepting.filter((account) => account.code.startsWith(query));
  const byName = accepting.filter(
    (account) =>
      !account.code.startsWith(query) &&
      (fold(account.name).includes(query) || fold(accountLabel(account)).startsWith(query)),
  );
  return [...byCode, ...byName].slice(0, ACCOUNT_SUGGESTIONS);
}

/** Texto de un tercero en el buscador: código (si tiene) y nombre. */
export function partyLabel(party: Pick<Party, 'code' | 'name'>): string {
  const name = stripControlChars(party.name);
  return party.code ? `${stripControlChars(party.code)} ${name}` : name;
}

/**
 * Se puede ofrecer la reversión: ni es una reversión ni está revertido. El asiento de una
 * factura de venta o compra tampoco se revierte (D-082 y D-146).
 */
export function canOfferReversal(entry: EntryDetail): boolean {
  return !entry.source && entry.reversalOfId === null && entry.reversedById === null;
}

/**
 * Número de registro con su ejercicio («Registro 12 · ejercicio 2026»): el número vuelve a
 * 1 en cada ejercicio (migración 0021), así que solo no identifica el asiento. Sin el
 * ejercicio (lista aún sin cargar), solo el número.
 */
export function registrationText(t: TFunction, number: number, fiscalYear: string | null): string {
  return fiscalYear === null
    ? t('entries.registration.number', { number })
    : t('entries.registration.inYear', { number, year: fiscalYear });
}
