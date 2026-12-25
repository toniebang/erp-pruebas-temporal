/**
 * Contratos con respuestas manipuladas tras la migración 0021 (storno y número de registro
 * por ejercicio). Complementa `stornoContract.test.ts`: negativos donde no tocan (en
 * asientos normales, en saldos que siempre van sin signo, en formatos raros), el alias
 * `last_registration_number` distinto de `last_posting_number` en todos los informes que
 * usan la foto fija y `fiscal_year` ausente o mal formado en todos los sitios que lo traen.
 */
import { describe, expect, it } from 'vitest';
import { parseLedger, parseTrialBalance } from './accountReports';
import { ContractError, parseLedgerLine, parsePartyBalancePage } from './contract';
import {
  parseCentralization,
  parseEntryDetail,
  parseEntrySummary,
  parseGeneralJournal,
} from './entryContract';
import { balance, ledger, line, period, row } from '../journalReports/reportFixtures';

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

function detail(overrides: Record<string, unknown> = {}) {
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
      rawLine(1, '-500000.00', '0.00'),
      rawLine(2, '0.00', '-500000.00', { account: 8, account_code: '701' }),
    ],
    ...overrides,
  };
}

const NORMAL = { reversal_of: null, reversal_of_number: null };

function journalBody(extra: Record<string, unknown> = {}, entry: Record<string, unknown> = {}) {
  return {
    date_from: '2026-01-01',
    date_to: '2026-12-31',
    currency: 'XAF',
    generated_at: '2026-12-09T10:00:00Z',
    last_posting_number: 40,
    last_registration_number: 40,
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
        lines: [rawLine(1, '-500000', '0'), { ...rawLine(2, '0', '-500000'), account: 8 }],
        ...entry,
      },
    ],
    ...extra,
  };
}

function centralizationBody(extra: Record<string, unknown> = {}) {
  const journal = {
    journal: 2,
    journal_code: 'OD',
    journal_name: 'Operaciones diversas',
    journal_is_active: true,
    debit: '-500000',
    credit: '-500000',
  };
  return {
    date_from: '2026-01-01',
    date_to: '2026-12-31',
    currency: 'XAF',
    generated_at: '2026-12-09T10:00:00Z',
    last_posting_number: 40,
    last_registration_number: 40,
    months: [
      {
        year: 2026,
        month: 4,
        partial: false,
        journals: [journal],
        totals: { debit: '-500000', credit: '-500000' },
      },
    ],
    journals: [journal],
    totals: { debit: '-500000', credit: '-500000' },
    ...extra,
  };
}

const ZERO = {
  opening_debit: '0',
  opening_credit: '0',
  period_debit: '0',
  period_credit: '0',
  closing_debit: '0',
  closing_credit: '0',
};

function partyBalanceBody(extra: Record<string, unknown> = {}, amounts = ZERO) {
  return {
    date_from: '2026-01-01',
    date_to: '2026-12-31',
    currency: 'XAF',
    last_posting_number: 81,
    last_registration_number: 81,
    generated_at: '2026-12-09T10:00:00+00:00',
    count: 1,
    page: 1,
    page_size: 50,
    num_pages: 1,
    results: [
      {
        party: {
          id: 1,
          code: 'C1',
          name: 'Cliente',
          tax_id: '',
          is_customer: true,
          is_supplier: false,
          is_active: true,
        },
        accounts: [{ account: 4, code: '411', name: 'Clientes', ...amounts }],
        totals: amounts,
      },
    ],
    totals: amounts,
    ...extra,
  };
}

// ------------------------------------------------------------------ negativos

describe('negativos donde no tocan', () => {
  it.each([
    ['Debe negativo', [rawLine(1, '-1', '0'), rawLine(2, '0', '1')]],
    ['Haber negativo', [rawLine(1, '1', '0'), rawLine(2, '0', '-1')]],
    ['negativo con céntimos', [rawLine(1, '-0.01', '0'), rawLine(2, '0', '-0.01')]],
  ])('asiento normal con %s: el detalle no se acepta', (_label, lines) => {
    const body = detail({ ...NORMAL, total_debit: '1', total_credit: '1', lines });
    expect(() => parseEntryDetail(body)).toThrow(ContractError);
  });

  it('asiento normal con totales negativos: ni el resumen ni el detalle', () => {
    expect(() => parseEntrySummary(detail(NORMAL))).toThrow(ContractError);
    expect(() =>
      parseEntryDetail(
        detail({
          ...NORMAL,
          lines: [rawLine(1, '500000.00', '0.00'), rawLine(2, '0.00', '500000.00')],
        }),
      ),
    ).toThrow(ContractError);
  });

  it('«-0.00» no es negativo: un asiento normal con un cero con signo sigue siendo válido', () => {
    const body = detail({
      ...NORMAL,
      total_debit: '1.00',
      total_credit: '1.00',
      lines: [rawLine(1, '1.00', '-0.00'), rawLine(2, '-0.00', '1.00')],
    });
    expect(parseEntryDetail(body).storno).toBe(false);
  });

  it.each(['−500000.00', '-5e5', '+500000.00', '--500000.00', '- 500000.00', '-500000,00', ''])(
    'formato no decimal «%s» en una línea de storno: no se acepta',
    (value) => {
      const body = detail({ lines: [rawLine(1, value, '0.00'), rawLine(2, '0.00', '-500000.00')] });
      expect(() => parseEntryDetail(body)).toThrow(ContractError);
    },
  );

  it('storno con un importe en moneda positivo o un lado positivo: mezclado, no se acepta', () => {
    const foreign = { currency: 'EUR', amount_currency: '762.25', exchange_rate: '655.957' };
    expect(() =>
      parseEntryDetail(
        detail({
          lines: [rawLine(1, '-500000.00', '0.00', foreign), rawLine(2, '0.00', '-500000.00')],
        }),
      ),
    ).toThrow(ContractError);
    expect(() =>
      parseEntryDetail(
        detail({ lines: [rawLine(1, '-500000.00', '1.00'), rawLine(2, '0.00', '-500001.00')] }),
      ),
    ).toThrow(ContractError);
  });

  it('storno con totales a cero o positivos frente a líneas negativas: incoherente', () => {
    for (const total of ['0.00', '500000.00']) {
      expect(() => parseEntryDetail(detail({ total_debit: total, total_credit: total }))).toThrow(
        ContractError,
      );
    }
    expect(() => parseEntrySummary(detail({ total_debit: '0.00', total_credit: '0.00' }))).toThrow(
      ContractError,
    );
  });

  it('libro diario: negativos en un asiento que no es reversión o mezclados en un storno', () => {
    expect(() => parseGeneralJournal(journalBody({}, NORMAL))).toThrow(ContractError);
    expect(() =>
      parseGeneralJournal(
        journalBody({}, { lines: [rawLine(1, '-500000', '0'), rawLine(2, '500000', '0')] }),
      ),
    ).toThrow(ContractError);
    // Reversión con número pero sin id (o al revés): incoherente.
    expect(() => parseGeneralJournal(journalBody({}, { reversal_of: null }))).toThrow(
      ContractError,
    );
  });

  it('mayor: un negativo en una línea sin reversión hace fallar todo el informe', () => {
    const q = { ...period, code: '5', page: 1 };
    const bad = { ...line, debit: '-75000', balance: '-75000' };
    expect(() =>
      parseLedger(
        {
          ...ledger,
          closing_balance: '-75000',
          totals: { debit: '-75000', credit: '0' },
          results: [bad],
        },
        q,
        'XAF',
      ),
    ).toThrow(ContractError);
  });

  it('balance de comprobación: saldos inicial o final negativos no se aceptan', () => {
    const filters = { ...period, includeZero: false, maxLevel: null };
    for (const key of ['opening_credit', 'closing_debit'] as const) {
      expect(() =>
        parseTrialBalance({ ...balance, rows: [{ ...row, [key]: '-1' }] }, filters, 'XAF'),
      ).toThrow(ContractError);
    }
  });

  it('saldos por tercero: movimientos del periodo negativos sí (storno); saldos negativos no', () => {
    const net = { ...ZERO, period_debit: '-100', period_credit: '-100' };
    expect(parsePartyBalancePage(partyBalanceBody({}, net)).rows[0]?.totals.periodDebit).toBe(
      '-100',
    );
    for (const key of ['opening_debit', 'opening_credit', 'closing_debit', 'closing_credit']) {
      const bad = { ...ZERO, [key]: '-100' };
      expect(() => parsePartyBalancePage(partyBalanceBody({}, bad)), key).toThrow(ContractError);
    }
  });
});

// ------------------------------------------------------------------ foto fija

describe('alias last_registration_number distinto de last_posting_number', () => {
  const mismatch = { last_posting_number: 40, last_registration_number: 41 };

  it('libro diario y centralización', () => {
    expect(() => parseGeneralJournal(journalBody(mismatch))).toThrow(ContractError);
    expect(() => parseCentralization(centralizationBody(mismatch))).toThrow(ContractError);
    expect(parseCentralization(centralizationBody()).snapshot.lastPostingNumber).toBe(40);
  });

  it('mayor y balance de comprobación', () => {
    const q = { ...period, code: '5', page: 1 };
    const filters = { ...period, includeZero: false, maxLevel: null };
    expect(() => parseLedger({ ...ledger, ...mismatch }, q, 'XAF')).toThrow(ContractError);
    expect(() => parseTrialBalance({ ...balance, ...mismatch }, filters, 'XAF')).toThrow(
      ContractError,
    );
  });

  it('saldos por tercero', () => {
    expect(() => parsePartyBalancePage(partyBalanceBody(mismatch))).toThrow(ContractError);
  });

  it.each([null, '40', 40.5, -40, true])('alias con un valor no entero o distinto: %s', (value) => {
    expect(() => parseGeneralJournal(journalBody({ last_registration_number: value }))).toThrow(
      ContractError,
    );
  });

  it('el número de registro por ejercicio puede ser menor que la foto fija (no se compara)', () => {
    const report = parseGeneralJournal(
      journalBody(
        { last_posting_number: 2, last_registration_number: 2 },
        { registration_number: 99 },
      ),
    );
    expect(report.entries[0]?.registrationNumber).toBe(99);
  });
});

// ------------------------------------------------------------------ ejercicio

describe('fiscal_year ausente o mal formado', () => {
  const bad: unknown[] = [undefined, null, 0, -1, '1', 1.5, true, Number.MAX_SAFE_INTEGER + 2];

  it.each(bad)('detalle del asiento con fiscal_year %s', (value) => {
    expect(() => parseEntryDetail(detail({ fiscal_year: value }))).toThrow(ContractError);
  });

  it.each(bad)('libro diario con fiscal_year %s', (value) => {
    expect(() => parseGeneralJournal(journalBody({}, { fiscal_year: value }))).toThrow(
      ContractError,
    );
  });

  it.each(bad)('línea del mayor con fiscal_year %s', (value) => {
    expect(() => parseLedgerLine({ ...line, fiscal_year: value })).toThrow(ContractError);
  });

  it('sin la clave (no solo con valor vacío)', () => {
    const withoutKey: Record<string, unknown> = detail();
    delete withoutKey['fiscal_year'];
    expect('fiscal_year' in withoutKey).toBe(false);
    expect(() => parseEntryDetail(withoutKey)).toThrow(ContractError);
    expect(() => parseEntrySummary(withoutKey)).toThrow(ContractError);
  });
});
