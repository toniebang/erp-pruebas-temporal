import { type ReactNode, useId } from 'react';
import { useTranslation } from 'react-i18next';
import type { Party } from '../api/contract';
import { Tag } from '../components/Tag';
import { useFormat } from '../format/useFormat';
import { countryName } from './countries';
import { partyRelationship } from './partyLabels';
import styles from './Parties.module.css';

function Item({ label, wide, children }: { label: string; wide?: boolean; children: ReactNode }) {
  return (
    <div className={wide ? `${styles.dataItem} ${styles.wideItem}` : styles.dataItem}>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

/**
 * Datos del tercero. Muestra lo que envía el servidor: el lector no recibe dirección,
 * email, teléfono, notas ni quién lo creó (D-065), y esos datos no aparecen.
 */
export function PartyData({ party }: { party: Party }) {
  const { t } = useTranslation();
  const { locale } = useFormat();
  const titleId = useId();
  const value = (text: string) =>
    text === '' ? <span className={styles.notSet}>{t('parties.data.notSet')}</span> : text;
  const term =
    party.paymentTermDays === null
      ? value('')
      : t('parties.data.paymentTermDays', { count: party.paymentTermDays });

  return (
    <section className={styles.data} aria-labelledby={titleId}>
      <div className={styles.dataHeading}>
        <h2 id={titleId}>{t('parties.data.title')}</h2>
        <Tag tone={party.isActive ? 'positive' : 'neutral'}>
          {party.isActive ? t('parties.status.active') : t('parties.status.inactive')}
        </Tag>
      </div>
      <dl className={styles.dataList}>
        <Item label={t('parties.form.kind')}>{t(`parties.kind.${party.kind}`)}</Item>
        <Item label={t('parties.data.relationship')}>
          {t(`parties.relationship.${partyRelationship(party)}`)}
        </Item>
        <Item label={t('parties.form.code')}>{value(party.code)}</Item>
        <Item label={t('parties.form.taxId')}>{value(party.taxId)}</Item>
        <Item label={t('parties.form.tradeName')}>{value(party.tradeName)}</Item>
        <Item label={t('parties.form.country')}>
          {`${countryName(party.country, locale)} (${party.country})`}
        </Item>
        <Item label={t('parties.form.legalForm')}>{value(party.legalForm)}</Item>
        <Item label={t('parties.form.tradeRegisterNumber')}>
          {value(party.tradeRegisterNumber)}
        </Item>
        <Item label={t('parties.form.anifCode')}>{value(party.anifCode)}</Item>
        <Item label={t('parties.form.paymentTermDays')}>{term}</Item>
        <Item label={t('parties.form.city')}>{value(party.city)}</Item>
        {party.contact && (
          <>
            <Item label={t('parties.form.address')}>{value(party.contact.address)}</Item>
            <Item label={t('parties.form.email')}>{value(party.contact.email)}</Item>
            <Item label={t('parties.form.phone')}>{value(party.contact.phone)}</Item>
            <Item label={t('parties.form.notes')} wide>
              {value(party.contact.notes)}
            </Item>
          </>
        )}
        {party.createdByEmail !== null && (
          <Item label={t('parties.data.createdBy')}>{party.createdByEmail}</Item>
        )}
      </dl>
    </section>
  );
}
