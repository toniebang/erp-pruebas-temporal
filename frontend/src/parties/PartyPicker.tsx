import type { Party } from '../api/contract';
import { Combobox, type ComboboxOption } from '../components/Combobox';
import { useDebouncedValue } from '../components/useDebouncedValue';
import { useParties } from '../data/partyQueries';
import { partyLabel } from '../entries/entryLabels';
import { stripControlChars } from '../format/unicodeText';
import { PARTY_SEARCH_DELAY_MS } from './PartiesPage';
import { searchTerm } from './partySearch';

export interface PartyPickerProps {
  companyId: string;
  label: string;
  text: string;
  /** Solo los terceros marcados como cliente o como proveedor. */
  type: 'customers' | 'suppliers';
  /**
   * `active`: solo los que sirven para un documento nuevo (activos). `all`: también los
   * desactivados (filtro de una lista).
   */
  status: 'active' | 'all';
  /** «Buscando proveedores…», «Ningún proveedor coincide…», «No se han podido buscar…». */
  texts: { loading: string; none: string; error: string };
  error?: string | undefined;
  hint?: string | undefined;
  onType: (text: string) => void;
  onChoose: (party: Party) => void;
}

/** Cliente o proveedor: búsqueda en el servidor (nombre, código o NIF) entre los terceros. */
export function PartyPicker({
  companyId,
  label,
  text,
  type,
  status,
  texts,
  error,
  hint,
  onType,
  onChoose,
}: PartyPickerProps) {
  const search = useDebouncedValue(searchTerm(text), PARTY_SEARCH_DELAY_MS);
  const query = useParties(companyId, { search, type, status, page: 1 });
  const failed = query.isError;
  const parties = failed ? [] : (query.data?.results ?? []);
  const options: ComboboxOption[] = parties.map((party) => ({
    value: party.id,
    label: partyLabel(party),
    detail: stripControlChars(party.taxId) || undefined,
  }));
  return (
    <Combobox
      label={label}
      hint={hint}
      inputValue={text}
      onInputChange={onType}
      options={options}
      onSelect={(option) => {
        const party = parties.find((item) => item.id === option.value);
        if (party) onChoose(party);
      }}
      loading={
        !failed && (query.isPending || query.isPlaceholderData || search !== searchTerm(text))
      }
      loadingText={texts.loading}
      emptyText={failed ? texts.error : texts.none}
      error={error}
    />
  );
}
