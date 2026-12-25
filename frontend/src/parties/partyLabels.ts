import type { Party } from '../api/contract';

export type PartyRelationship = 'customer' | 'supplier' | 'both' | 'neither';

/** Relación con la empresa según las marcas `is_customer` e `is_supplier`. */
export function partyRelationship(
  party: Pick<Party, 'isCustomer' | 'isSupplier'>,
): PartyRelationship {
  if (party.isCustomer && party.isSupplier) return 'both';
  if (party.isCustomer) return 'customer';
  if (party.isSupplier) return 'supplier';
  return 'neither';
}
