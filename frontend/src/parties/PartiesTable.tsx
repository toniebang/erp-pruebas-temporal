import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import type { Party } from '../api/contract';
import { Table, type TableColumn } from '../components/Table';
import { Tag } from '../components/Tag';
import { partyPath } from './links';
import { partyRelationship } from './partyLabels';
import styles from './Parties.module.css';

/** Tabla de terceros: el nombre lleva a la ficha (datos, mayor y saldo). */
export function PartiesTable({ parties }: { parties: readonly Party[] }) {
  const { t } = useTranslation();
  const columns: TableColumn<Party>[] = [
    {
      key: 'code',
      header: t('parties.table.code'),
      render: (party) => <span className={`${styles.strong} num ledger-code`}>{party.code}</span>,
    },
    {
      key: 'name',
      header: t('parties.table.name'),
      render: (party) => (
        <>
          <Link to={partyPath(party.id)}>{party.name}</Link>
          {party.tradeName && <span className={styles.secondary}>{party.tradeName}</span>}
        </>
      ),
    },
    {
      key: 'taxId',
      header: t('parties.table.taxId'),
      render: (party) => <span className="num">{party.taxId}</span>,
    },
    {
      key: 'relationship',
      header: t('parties.table.relationship'),
      render: (party) => t(`parties.relationship.${partyRelationship(party)}`),
    },
    {
      key: 'city',
      header: t('parties.table.city'),
      render: (party) => party.city,
    },
    {
      key: 'status',
      header: t('parties.table.status'),
      render: (party) => (
        <Tag tone={party.isActive ? 'positive' : 'neutral'}>
          {party.isActive ? t('parties.status.active') : t('parties.status.inactive')}
        </Tag>
      ),
    },
  ];
  return (
    <Table
      caption={t('parties.table.caption')}
      hideCaption
      columns={columns}
      rows={parties}
      rowKey={(party) => party.id}
    />
  );
}
