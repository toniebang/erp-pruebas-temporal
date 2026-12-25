import { useState } from 'react';
import { useInfiniteQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { employeeOptions } from '../api/payroll';
import { useServices } from '../app/servicesContext';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Combobox } from '../components/Combobox';
import { useDebouncedValue } from '../components/useDebouncedValue';

export function EmployeePicker({
  company,
  employee,
  choose,
  disabled,
}: {
  company: string;
  employee: string;
  choose: (id: string) => void;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  const { client } = useServices();
  const [text, setText] = useState('');
  const term = employee ? '' : text.trim();
  const search = useDebouncedValue(term, 300);
  const query = useInfiniteQuery({
    queryKey: ['payroll', company, 'picker', search],
    queryFn: ({ signal, pageParam }) => employeeOptions(client, search, pageParam, signal),
    initialPageParam: 1,
    getNextPageParam: (last, _, page) => (last.hasNext ? page + 1 : undefined),
    gcTime: 0,
    enabled: term === search,
  });
  const loading = query.isPending || term !== search;
  const more = () => {
    if (!loading && !query.isFetching && query.hasNextPage) void query.fetchNextPage();
  };
  return (
    <>
      <Combobox
        openOnFocus={false}
        label={t('incidents.employee')}
        placeholder={t('incidents.search')}
        maxLength={100}
        disabled={disabled}
        inputValue={text}
        onInputChange={(value) => {
          choose('');
          setText(value);
        }}
        options={loading ? [] : (query.data?.pages.flatMap((page) => page.results) ?? [])}
        onSelect={(option) => {
          choose(option.value);
          setText(option.label);
        }}
        loading={loading}
        loadingText={t('payroll.loading')}
        emptyText={query.isError ? t('payroll.error') : t('payroll.empty')}
        loadingMore={query.isFetchingNextPage}
        onReachEnd={query.hasNextPage ? more : undefined}
      />
      {query.isError && (
        <ApiErrorNotice
          error={query.error}
          onRetry={() => {
            if (query.isFetchNextPageError) more();
            else void query.refetch();
          }}
        />
      )}
    </>
  );
}
