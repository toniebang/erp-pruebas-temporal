/**
 * Contratos tras la migración 0021 del backend: storno (reversión con los importes en
 * negativo, en la misma columna) y número de registro por ejercicio, con la foto fija de
 * los informes en el número de contabilización global (`last_posting_number`).
 */
import { describe, expect, it } from 'vitest';
import { parseLedger, parseTrialBalance } from './accountReports';
import { ContractError, parseLedgerLine, parsePartyBalancePage } from './contract';
import { parseEntryDetail, parseEntrySummary, parseGeneralJournal } from './entryContract';
import { parseReceivedInvoicesBook } from './purchaseInvoiceContract';
import { balance, ledger, line, period, row, totals } from '../journalReports/reportFixtures';

function rawLine(lineNo: number, debit: string, credit: string, extra = {}) {
  return {
    line_no: lineNo,
    account: 6,
    account_code: '57',
    account_name: 'Caja',
    debit,
    credit,
    description: '',
    currency: null,
    amount_currency: null,
    exchange_rate: null,
    party: null,
    party_code: null,
    party_name: null,
    ...extra,
  };
}

/** Storno del asiento 2 (OD-2026-000001): 57 al Debe y 701 al Haber, en negativo. */
function stornoDetail(overrides: Record<string, unknown> = {}) {
  return {
    id: 3,
    number: 'OD-2026-000002',
    registration_number: 3,
    fiscal_year: 1,
    journal: 2,
    journal_code: 'OD',
    year: 2026,
    sequence_number: 2,
    date: '2026-04-02',
    description: 'Reversión del asiento OD-2026-000001',
    document_reference: 'Corrección de OD-2026-000001',
    document_date: null,
    line_count: 2,
    reversal_of: 2,
    reversal_of_number: 'OD-2026-000001',
    reversed_by: null,
    reversed_by_number: null,
    total_debit: '-500000.00',
    total_credit: '-500000.00',
    source: null,
    created_at: '2026-04-02T09:00:00Z',
    lines: [
      rawLine(1, '-500000.00', '0.00', {
        currency: 'EUR',
        amount_currency: '-762.25',
        exchange_rate: '655.95700000',
      }),
      rawLine(2, '0.00', '-500000.00', { account: 8, account_code: '701' }),
    ],
    ...overrides,
  };
}

describe('storno en el detalle y en la lista de asientos', () => {
  it('conserva el historial y rechaza saldos incompletos o descuadrados', () => {
    const detail = (remaining?: string) =>
      stornoDetail({
        reversal_of: null,
        reversal_of_number: null,
        has_partials: true,
        total_debit: '500000',
        total_credit: '500000',
        corrections: [{ id: 4, number: 'OD-2026-000003', date: '2026-04-03' }],
        lines: [
          rawLine(1, '500000', '0', { remaining: '400000' }),
          rawLine(2, '0', '500000', { remaining }),
        ],
      });
    const entry = parseEntryDetail(detail('400000'));
    expect(entry.corrections?.[0]?.id).toBe('4');
    expect(entry.lines[1]?.remaining).toBe('400000');
    expect(() => parseEntryDetail(detail())).toThrow(ContractError);
    expect(() => parseEntryDetail(detail('300000'))).toThrow(ContractError);
  });

  it('identifica las líneas de origen incluso con cuentas repetidas', () => {
    const detail = (origin: number) =>
      stornoDetail({
        is_partial: true,
        lines: [
          rawLine(1, '-500000', '0', { original_line_no: 2 }),
          rawLine(2, '0', '-500000', { original_line_no: origin }),
        ],
      });
    expect(parseEntryDetail(detail(3)).lines[1]?.originalLineNo).toBe(3);
    expect(() => parseEntryDetail(detail(2))).toThrow(ContractError);
  });

  it('acepta los importes negativos de una reversión y la marca como storno', () => {
    const entry = parseEntryDetail(stornoDetail());
    expect(entry.storno).toBe(true);
    expect(entry.totals).toEqual({ debit: '-500000.00', credit: '-500000.00' });
    expect(entry.lines[0]?.debit).toBe('-500000.00');
    expect(entry.lines[0]?.foreign?.amount).toBe('-762.25');
    expect(entry.lines[1]?.credit).toBe('-500000.00');
    expect(parseEntrySummary(stornoDetail()).storno).toBe(true);
  });

  it('una reversión anterior a la 0021 (Debe y Haber intercambiados) no es storno', () => {
    const legacy = stornoDetail({
      total_debit: '500000.00',
      total_credit: '500000.00',
      lines: [rawLine(1, '0.00', '500000.00'), rawLine(2, '500000.00', '0.00', { account: 8 })],
    });
    const entry = parseEntryDetail(legacy);
    expect(entry.storno).toBe(false);
    expect(entry.reversalOfNumber).toBe('OD-2026-000001');
  });

  it('rechaza negativos en un asiento que no es reversión', () => {
    const normal = { reversal_of: null, reversal_of_number: null };
    expect(() => parseEntryDetail(stornoDetail(normal))).toThrow(ContractError);
    expect(() => parseEntrySummary(stornoDetail(normal))).toThrow(ContractError);
    // También solo con el importe en moneda extranjera negativo.
    expect(() =>
      parseEntryDetail(
        stornoDetail({
          ...normal,
          total_debit: '500000.00',
          total_credit: '500000.00',
          lines: [
            rawLine(1, '500000.00', '0.00', {
              currency: 'EUR',
              amount_currency: '-762.25',
              exchange_rate: '655.95700000',
            }),
            rawLine(2, '0.00', '500000.00'),
          ],
        }),
      ),
    ).toThrow(ContractError);
  });

  it('rechaza signos mezclados, totales a cero o totales que no casan con las líneas', () => {
    expect(() =>
      parseEntryDetail(
        stornoDetail({
          lines: [rawLine(1, '-500000.00', '0.00'), rawLine(2, '500000.00', '0.00')],
          total_debit: '0.00',
          total_credit: '0.00',
        }),
      ),
    ).toThrow(ContractError);
    expect(() =>
      parseEntryDetail(stornoDetail({ total_debit: '500000.00', total_credit: '500000.00' })),
    ).toThrow(ContractError);
    expect(() =>
      parseEntrySummary(stornoDetail({ total_debit: '-500000.00', total_credit: '500000.00' })),
    ).toThrow(ContractError);
  });
});

describe('número de registro por ejercicio', () => {
  it('el asiento trae su ejercicio; sin él o mal formado, el contrato no se cumple', () => {
    expect(parseEntrySummary(stornoDetail({ fiscal_year: 7 })).fiscalYearId).toBe('7');
    for (const fiscalYear of [undefined, null, 0, -1, '1', 1.5]) {
      expect(() => parseEntrySummary(stornoDetail({ fiscal_year: fiscalYear }))).toThrow(
        ContractError,
      );
    }
  });

  it('la foto fija usa last_posting_number; el alias debe coincidir', () => {
    const body = (extra: Record<string, unknown>) => ({
      date_from: '2026-01-01',
      date_to: '2026-12-31',
      currency: 'XAF',
      generated_at: '2026-12-09T10:00:00Z',
      order: 'registration',
      count: 1,
      page: 1,
      page_size: 50,
      num_pages: 1,
      totals: { debit: '-500000', credit: '-500000' },
      results: [
        {
          id: 3,
          registration_number: 1,
          fiscal_year: 2,
          number: 'OD-2026-000002',
          journal_code: 'OD',
          date: '2026-04-02',
          description: 'Storno',
          document_reference: 'R-1',
          document_date: null,
          reversal_of: 2,
          reversal_of_number: 'OD-2026-000001',
          lines: [{ ...rawLine(1, '-500000', '0') }, { ...rawLine(2, '0', '-500000'), account: 8 }],
        },
      ],
      ...extra,
    });
    const report = parseGeneralJournal(
      body({ last_posting_number: 40, last_registration_number: 40 }),
    );
    expect(report.snapshot.lastPostingNumber).toBe(40);
    expect(report.entries[0]).toMatchObject({
      registrationNumber: 1,
      fiscalYearId: '2',
      storno: true,
    });
    expect(report.totals).toEqual({ debit: '-500000', credit: '-500000' });
    // Sin el alias también vale; sin el número de contabilización, no.
    expect(parseGeneralJournal(body({ last_posting_number: 40 })).snapshot.lastPostingNumber).toBe(
      40,
    );
    expect(() => parseGeneralJournal(body({ last_registration_number: 40 }))).toThrow(
      ContractError,
    );
    expect(() =>
      parseGeneralJournal(body({ last_posting_number: 40, last_registration_number: 39 })),
    ).toThrow(ContractError);
    expect(() => parseGeneralJournal(body({ last_posting_number: -1 }))).toThrow(ContractError);
  });
});

describe('informes con importes negativos', () => {
  it('mayor: la línea de un storno resta en su columna; un número de registro bajo no es error', () => {
    const q = { ...period, code: '5', page: 1 };
    const storno = {
      ...line,
      entry: 9,
      entry_number: 'OD-2026-000009',
      // El número de registro es del ejercicio: puede ser menor que la foto fija o mayor.
      registration_number: 12,
      fiscal_year: 2,
      reversal_of_number: 'OD-2026-000004',
      debit: '-75000',
      balance: '0',
    };
    const parsed = parseLedger(
      {
        ...ledger,
        closing_balance: '0',
        totals: { debit: '0', credit: '0' },
        count: 2,
        results: [line, storno],
      },
      q,
      'XAF',
    );
    expect(parsed.lines[1]).toMatchObject({
      debit: '-75000',
      fiscalYearId: '2',
      registrationNumber: 12,
    });
    expect(parsed.snapshot.lastPostingNumber).toBe(4);
  });

  it('mayor: un negativo sin reversión o una línea sin ejercicio no cumplen el contrato', () => {
    expect(() => parseLedgerLine({ ...line, debit: '-1' })).toThrow(ContractError);
    expect(() => parseLedgerLine({ ...line, credit: '-1' })).toThrow(ContractError);
    expect(() => parseLedgerLine({ ...line, fiscal_year: undefined })).toThrow(ContractError);
    expect(
      parseLedgerLine({ ...line, credit: '-1', reversal_of_number: 'OD-2026-000001' }).credit,
    ).toBe('-1');
  });

  it('balance de comprobación: movimientos del periodo negativos; saldos inicial y final no', () => {
    const filters = { ...period, includeZero: false, maxLevel: null };
    // Solo correcciones en el periodo: Debe −75.000 y Haber −75.000; saldo final 0.
    const net = {
      opening_debit: '75000',
      opening_credit: '0',
      period_debit: '-75000',
      period_credit: '0',
      closing_debit: '0',
      closing_credit: '0',
    };
    const netTotals = { ...net, opening_credit: '75000', period_credit: '-75000' };
    const parsed = parseTrialBalance(
      { ...balance, totals: netTotals, rows: [{ ...row, ...net }] },
      filters,
      'XAF',
    );
    expect(parsed.rows[0]?.amounts.periodDebit).toBe('-75000');
    expect(parsed.totals.periodCredit).toBe('-75000');
    for (const key of ['opening_debit', 'closing_credit'] as const) {
      expect(() =>
        parseTrialBalance(
          { ...balance, rows: [{ ...row, ...totals, [key]: '-1' }] },
          filters,
          'XAF',
        ),
      ).toThrow(ContractError);
    }
  });

  it('saldos por tercero y libro de recibidas: foto fija con last_posting_number y manuales negativos', () => {
    const zero = {
      opening_debit: '0',
      opening_credit: '0',
      period_debit: '-100',
      period_credit: '-100',
      closing_debit: '0',
      closing_credit: '0',
    };
    const partyBalance = parsePartyBalancePage({
      date_from: '2026-01-01',
      date_to: '2026-12-31',
      currency: 'XAF',
      last_posting_number: 81,
      last_registration_number: 81,
      generated_at: '2026-12-09T10:00:00+00:00',
      count: 0,
      page: 1,
      page_size: 50,
      num_pages: 1,
      results: [],
      totals: zero,
    });
    expect(partyBalance.lastPostingNumber).toBe(81);

    const book = parseReceivedInvoicesBook({
      notice: 'x',
      date_from: '2026-01-01',
      date_to: '2026-12-11',
      currency: 'XAF',
      last_posting_number: 12,
      last_registration_number: 12,
      generated_at: '2026-12-11T10:00:00Z',
      count: 0,
      page: 1,
      page_size: 100,
      num_pages: 1,
      totals: { count: 0, base: '0', total: '0' },
      out_of_date_order: { count: 0, notice: null },
      ledger_check: {
        book_total: '0',
        invoice_entries_credit: '0',
        difference: '0',
        balanced: true,
        journal_code: 'CO',
        manual_movements: {
          journal_codes: ['CO'],
          count: 2,
          debit_total: '0',
          credit_total: '0',
          net: '0',
          truncated: false,
          results: [
            {
              entry: 7,
              entry_number: 'CO-2026-000007',
              date: '2026-05-01',
              document_reference: 'AJ-1',
              account_code: '401',
              party_name: null,
              debit: '0',
              credit: '5000',
            },
            {
              entry: 8,
              entry_number: 'CO-2026-000008',
              date: '2026-05-02',
              document_reference: 'Corrección de CO-2026-000007',
              account_code: '401',
              party_name: null,
              debit: '0',
              credit: '-5000',
            },
          ],
        },
      },
      results: [],
    });
    expect(book.lastPostingNumber).toBe(12);
    expect(book.ledgerCheck.manual.results[1]?.credit).toBe('-5000');
  });
});
