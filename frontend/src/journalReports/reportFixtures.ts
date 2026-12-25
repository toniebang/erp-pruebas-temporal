const period = { dateFrom: '2026-01-01', dateTo: '2026-06-30' };
const header = {
  date_from: period.dateFrom,
  date_to: period.dateTo,
  currency: 'XAF',
  generated_at: '2026-06-30T18:00:00Z',
  last_posting_number: 4,
  last_registration_number: 4,
  warning: null,
  prior_year_result_balance: '0',
};
const totals = {
  opening_debit: '0',
  opening_credit: '0',
  period_debit: '75000',
  period_credit: '75000',
  closing_debit: '75000',
  closing_credit: '75000',
};
const debit = { ...totals, period_credit: '0', closing_credit: '0' };
const credit = { ...totals, period_debit: '0', closing_debit: '0' };
const row = {
  ...debit,
  account: 1,
  code: '5',
  name: 'Tesorería',
  level: 1,
  depth: 1,
  is_leaf: false,
  is_active: true,
  allows_posting: false,
};
const balance = {
  ...header,
  include_zero: false,
  max_level: null,
  totals,
  accounts_with_movement: 2,
  rows: [
    { ...row, ...credit, account: 3, code: '4', name: 'Terceros', is_leaf: true },
    row,
    {
      ...row,
      account: 2,
      code: '57',
      name: 'Caja',
      level: 2,
      depth: 2,
      is_leaf: true,
      is_active: false,
    },
  ],
};
const line = {
  entry: 4,
  entry_number: 'OD-2026-000004',
  registration_number: 4,
  fiscal_year: 1,
  journal_code: 'OD',
  date: '2026-05-02',
  document_reference: 'RC-01',
  entry_description: 'Cobro',
  reversal_of_number: null,
  line_no: 1,
  account: 2,
  account_code: '57',
  account_name: 'Caja',
  description: '',
  debit: '75000',
  credit: '0',
  balance: '75000',
};
const ledger = {
  ...header,
  prior_year_result_balance: null,
  account: { id: 1, code: '5', name: 'Tesorería', is_active: true, is_leaf: false },
  opening_balance: '0',
  closing_balance: '75000',
  totals: { debit: '75000', credit: '0' },
  page: 1,
  page_size: 100,
  count: 1,
  num_pages: 1,
  results: [line],
};

export { period, row, totals, balance, line, ledger };
