import { useTranslation } from 'react-i18next';
import type { Party } from '../api/contract';
import { PartyPicker } from '../parties/PartyPicker';

export interface SupplierPickerProps {
  companyId: string;
  label: string;
  text: string;
  error?: string | undefined;
  hint?: string | undefined;
  /**
   * `active`: solo los que sirven para una factura nueva (activos y marcados como
   * proveedor). `all`: también los desactivados (filtro de la lista).
   */
  status: 'active' | 'all';
  onType: (text: string) => void;
  onChoose: (party: Party) => void;
}

/** Proveedor: búsqueda en el servidor (nombre, código o NIF) entre los terceros proveedores. */
export function SupplierPicker(props: SupplierPickerProps) {
  const { t } = useTranslation();
  return (
    <PartyPicker
      {...props}
      type="suppliers"
      texts={{
        loading: t('purchases.supplier.loading'),
        none: t('purchases.supplier.none'),
        error: t('purchases.supplier.error'),
      }}
    />
  );
}
