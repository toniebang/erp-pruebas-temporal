import { useTranslation } from 'react-i18next';
import type { Party } from '../api/contract';
import { Combobox, type ComboboxOption } from '../components/Combobox';
import { useDebouncedValue } from '../components/useDebouncedValue';
import { useParties } from '../data/partyQueries';
import { PARTY_SEARCH_DELAY_MS } from '../parties/PartiesPage';
import { searchTerm } from '../parties/partySearch';
import { partyLabel } from './entryLabels';

export interface PartyPickerProps {
  companyId: string;
  lineNumber: number;
  text: string;
  error?: string | undefined;
  onType: (text: string) => void;
  onChoose: (party: Party) => void;
}

/**
 * Tercero de una línea: búsqueda en el servidor (nombre, código o NIF) solo entre los
 * terceros activos. Se muestra solo si la cuenta de la línea exige tercero.
 */
export function PartyPicker({
  companyId,
  lineNumber,
  text,
  error,
  onType,
  onChoose,
}: PartyPickerProps) {
  const { t } = useTranslation();
  const search = useDebouncedValue(searchTerm(text), PARTY_SEARCH_DELAY_MS);
  const query = useParties(companyId, { search, type: 'all', status: 'active', page: 1 });
  // Si la búsqueda falla, se dice como error: no es lo mismo que «ningún tercero».
  const failed = query.isError;
  const parties = failed ? [] : (query.data?.results ?? []);
  const options: ComboboxOption[] = parties.map((party) => ({
    value: party.id,
    label: partyLabel(party),
    detail: party.taxId || undefined,
  }));
  return (
    <Combobox
      label={t('entries.form.partyOf', { number: lineNumber })}
      hideLabel
      inputValue={text}
      onInputChange={onType}
      options={options}
      onSelect={(option) => {
        const party = parties.find((item) => item.id === option.value);
        if (party) onChoose(party);
      }}
      // También mientras espera a que se deje de escribir: la lista aún es la de antes.
      loading={
        !failed && (query.isPending || query.isPlaceholderData || search !== searchTerm(text))
      }
      loadingText={t('entries.form.partiesLoading')}
      emptyText={failed ? t('entries.form.partiesError') : t('entries.form.noParties')}
      error={error}
    />
  );
}
