import { describe, expect, it } from 'vitest';
import servicesPyRaw from '../../../backend/apps/accounting/services.py?raw';
import { canOfferReversal } from '../entries/entryLabels';
import type { ApiClient } from './client';
import { ContractError } from './contract';
import { reverseEntry } from './entries';
import {
  ENTRY_DETAIL_HEADER_PREFIXES,
  ENTRY_DETAIL_LINE_PREFIXES,
  entryCreateBody,
  entryListParams,
  entryReverseBody,
  parseEntryDetail,
  parseEntryErrors,
  parseEntrySummary,
  parseGeneralJournal,
  parseJournal,
} from './entryContract';

const servicesPy = servicesPyRaw.replace(/\r\n/g, '\n');

function rawDetail(overrides: Record<string, unknown> = {}) {
  return {
    id: 4,
    number: 'OD-2026-000003',
    registration_number: 4,
    fiscal_year: 1,
    journal: 2,
    journal_code: 'OD',
    year: 2026,
    sequence_number: 3,
    date: '2026-04-20',
    description: 'Venta en euros',
    document_reference: 'TK-EUR-1',
    document_date: null,
    line_count: 2,
    reversal_of: null,
    reversal_of_number: null,
    reversed_by: null,
    reversed_by_number: null,
    created_at: '2026-04-20T09:00:00Z',
    created_by_email: 'ana@example.com',
    lines: [
      {
        line_no: 1,
        account: 6,
        account_code: '57',
        account_name: 'Caja',
        debit: '655957.00',
        credit: '0.00',
        description: '',
        currency: 'EUR',
        amount_currency: '1000.00',
        exchange_rate: '655.95700000',
        party: null,
        party_code: null,
        party_name: null,
      },
      {
        line_no: 2,
        account: 3,
        account_code: '411',
        account_name: 'Clientes',
        debit: '0.00',
        credit: '655957.00',
        description: 'Cobro',
        currency: null,
        amount_currency: null,
        exchange_rate: null,
        party: 2,
        party_code: '',
        party_name: 'Sin código SL',
      },
    ],
    ...overrides,
  };
}

describe('contrato de asientos', () => {
  it('valida los totales y descarta la reversión de asientos de facturas', () => {
    const values = { total_debit: '655957.00', total_credit: '655957.00' };
    for (const source of ['sales_invoice', 'purchase_invoice', null]) {
      const entry = parseEntryDetail(rawDetail({ ...values, source }));
      expect(entry.totals).toEqual({ debit: '655957.00', credit: '655957.00' });
      expect(canOfferReversal(entry)).toBe(source === null);
    }
    for (const change of [{ total_credit: '1' }, { total_debit: undefined }, { source: 'otro' }])
      expect(() => parseEntrySummary(rawDetail({ ...values, ...change }))).toThrow(ContractError);
  });

  it('detalle: moneda extranjera, tercero y email; el lector sin email', () => {
    const entry = parseEntryDetail(rawDetail());
    expect(entry.lines[0]?.foreign).toEqual({
      currency: 'EUR',
      amount: '1000.00',
      exchangeRate: '655.95700000',
    });
    expect(entry.lines[1]?.foreign).toBeNull();
    expect(entry.lines[1]?.party).toEqual({ id: '2', code: '', name: 'Sin código SL' });
    expect(entry.createdByEmail).toBe('ana@example.com');
    const viewer: Record<string, unknown> = rawDetail();
    delete viewer['created_by_email'];
    expect(parseEntryDetail(viewer).createdByEmail).toBeNull();
  });

  it('rechaza números de asiento, monedas incompletas y reversiones sin número', () => {
    expect(() => parseEntrySummary(rawDetail({ number: 'OD-26-3' }))).toThrow(ContractError);
    expect(() => parseEntrySummary(rawDetail({ reversal_of: 2 }))).toThrow(ContractError);
    const lines = rawDetail().lines;
    const broken = [{ ...lines[0], exchange_rate: null }, lines[1]];
    expect(() => parseEntryDetail(rawDetail({ lines: broken }))).toThrow(ContractError);
    expect(() => parseEntryDetail(rawDetail({ lines: [{ ...lines[0], debit: 1000 }] }))).toThrow(
      ContractError,
    );
  });

  it('ids enteros positivos, código de diario válido y líneas completas y numeradas 1..n', () => {
    for (const id of ['4', 0, -1, 1.5]) {
      expect(() => parseEntryDetail(rawDetail({ id }))).toThrow(ContractError);
    }
    expect(() => parseEntryDetail(rawDetail({ journal: '2' }))).toThrow(ContractError);
    expect(() =>
      parseEntryDetail(rawDetail({ reversed_by: 0, reversed_by_number: 'OD-2026-000004' })),
    ).toThrow(ContractError);
    for (const code of ['od', 'O', 'OD-1', 'ABCDEF', '1OD']) {
      expect(() => parseEntrySummary(rawDetail({ journal_code: code }))).toThrow(ContractError);
    }
    expect(parseEntrySummary(rawDetail({ journal_code: 'B2' })).journalCode).toBe('B2');
    expect(() =>
      parseJournal({
        id: 1,
        code: 'od',
        name: 'X',
        is_active: true,
        created_at: '2026-01-01T00:00:00Z',
      }),
    ).toThrow(ContractError);
    const [first, second] = rawDetail().lines as unknown as [
      Record<string, unknown>,
      Record<string, unknown>,
    ];
    expect(() => parseEntryDetail(rawDetail({ lines: [first] }))).toThrow(ContractError);
    expect(() =>
      parseEntryDetail(rawDetail({ lines: [first, { ...second, line_no: 1 }] })),
    ).toThrow(ContractError);
    expect(() =>
      parseEntryDetail(rawDetail({ lines: [first, { ...second, line_no: 3 }] })),
    ).toThrow(ContractError);
    expect(() =>
      parseEntryDetail(rawDetail({ lines: [first, { ...second, account: 0 }] })),
    ).toThrow(ContractError);
  });

  it('libro diario: reversal_of y reversal_of_number van juntos; líneas numeradas', () => {
    const line = (lineNo: number, debit: string, credit: string) => ({
      line_no: lineNo,
      account: 6,
      account_code: '57',
      account_name: 'Caja',
      debit,
      credit,
      description: '',
    });
    const entry = (overrides: Record<string, unknown> = {}) => ({
      id: 4,
      registration_number: 4,
      fiscal_year: 1,
      number: 'OD-2026-000004',
      journal_code: 'OD',
      date: '2026-04-20',
      description: 'Reversión',
      document_reference: 'R-1',
      document_date: null,
      reversal_of: 3,
      reversal_of_number: 'OD-2026-000003',
      lines: [line(1, '100', '0'), line(2, '0', '100')],
      ...overrides,
    });
    const body = (results: unknown[]) => ({
      date_from: '2026-01-01',
      date_to: '2026-12-31',
      currency: 'XAF',
      last_posting_number: 4,
      last_registration_number: 4,
      generated_at: '2026-12-09T10:00:00Z',
      order: 'date',
      count: results.length,
      page: 1,
      page_size: 50,
      num_pages: 1,
      totals: { debit: '100', credit: '100' },
      results,
    });
    expect(parseGeneralJournal(body([entry()])).entries[0]?.reversalOfId).toBe('3');
    expect(() => parseGeneralJournal(body([entry({ reversal_of_number: null })]))).toThrow(
      ContractError,
    );
    expect(() => parseGeneralJournal(body([entry({ reversal_of: null })]))).toThrow(ContractError);
    expect(() => parseGeneralJournal(body([entry({ journal_code: 'od' })]))).toThrow(ContractError);
    expect(() =>
      parseGeneralJournal(body([entry({ lines: [line(2, '100', '0'), line(1, '0', '100')] })])),
    ).toThrow(ContractError);
  });

  it('parámetros de la lista: solo los que conoce el backend', () => {
    expect(entryListParams({ dateFrom: '', dateTo: '', order: 'number', page: 1 }).toString()).toBe(
      'page=1',
    );
    expect(
      entryListParams({
        dateFrom: '2026-01-01',
        dateTo: '2026-03-31',
        order: 'date',
        page: 2,
      }).toString(),
    ).toBe('date_from=2026-01-01&date_to=2026-03-31&order=date&page=2');
  });

  it('cuerpos del alta y de la reversión: sin moneda extranjera ni campos vacíos', () => {
    expect(
      entryCreateBody({
        journalId: '2',
        date: '2026-12-01',
        description: 'Venta',
        documentReference: 'TK-1',
        documentDate: '',
        lines: [
          { accountId: '6', debit: '1000', credit: '', description: '', partyId: null },
          { accountId: '3', debit: '', credit: '1000', description: 'Cobro', partyId: '1' },
        ],
      }),
    ).toEqual({
      journal: 2,
      date: '2026-12-01',
      description: 'Venta',
      document_reference: 'TK-1',
      lines: [
        { account: 6, debit: '1000' },
        { account: 3, credit: '1000', description: 'Cobro', party: 1 },
      ],
    });
    expect(
      entryReverseBody({
        date: '2026-12-01',
        documentReference: 'Corrección',
        documentDate: '2026-11-30',
        description: '',
      }),
    ).toEqual({
      date: '2026-12-01',
      document_reference: 'Corrección',
      document_date: '2026-11-30',
    });
  });
});

describe('errores del servidor junto al campo o a la línea', () => {
  it('errores de campo, por índice de línea y listas', () => {
    expect(
      parseEntryErrors({
        journal: ['El diario no existe.'],
        lines: {
          '0': { account: ['La cuenta no existe.'] },
          '1': { credit: ['Importe no válido.'] },
        },
      }),
    ).toEqual({
      header: { journal: 'El diario no existe.' },
      lines: { 0: { account: 'La cuenta no existe.' }, 1: { amount: 'Importe no válido.' } },
      general: [],
    });
    expect(
      parseEntryErrors({ lines: ['Un asiento necesita al menos dos líneas.'] }).general,
    ).toEqual(['Un asiento necesita al menos dos líneas.']);
  });

  it('reglas del servicio («detail»): «Línea N: …» a su línea y el resto por prefijo', () => {
    expect(
      parseEntryErrors({
        detail: 'Línea 3: la cuenta 411 exige un tercero (cliente, proveedor...).',
      }),
    ).toEqual({
      header: {},
      lines: { 2: { account: 'la cuenta 411 exige un tercero (cliente, proveedor...).' } },
      general: [],
    });
    expect(
      parseEntryErrors({ detail: 'Línea 1: Debe admite como máximo 0 decimales en XAF.' }).lines,
    ).toEqual({ 0: { amount: 'Debe admite como máximo 0 decimales en XAF.' } });
    expect(
      parseEntryErrors({
        detail:
          'No se puede contabilizar con fecha 2026-02-15: el periodo del 2026-02-01 al 2026-02-28 está bloqueado. Un administrador puede desbloquearlo.',
      }).header.date,
    ).toMatch(/^No se puede contabilizar/);
    expect(parseEntryErrors({ detail: 'El diario BQ está desactivado.' }).header).toEqual({
      journal: 'El diario BQ está desactivado.',
    });
    expect(
      parseEntryErrors({ detail: 'El asiento no cuadra: Debe 900 y Haber 1000.' }).general,
    ).toEqual(['El asiento no cuadra: Debe 900 y Haber 1000.']);
    expect(parseEntryErrors('no es un objeto')).toEqual({ header: {}, lines: {}, general: [] });
  });

  it.each(ENTRY_DETAIL_HEADER_PREFIXES.map(([prefix]) => prefix))(
    'el prefijo de cabecera «%s» sigue en services.py',
    (prefix) => {
      // Los mensajes son f-strings: el prefijo aparece tras la comilla de apertura.
      expect(servicesPy).toMatch(new RegExp(`f?"${prefix.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`));
    },
  );

  it.each(ENTRY_DETAIL_LINE_PREFIXES.map(([prefix]) => prefix))(
    'el prefijo de línea «%s» sigue en services.py tras «Línea {n}: »',
    (prefix) => {
      const pattern = prefix === 'Debe' || prefix === 'Haber' ? '{label}' : prefix;
      expect(servicesPy).toContain(`f"Línea {n}: ${pattern}`);
      if (pattern === '{label}') expect(servicesPy).toContain(`("${prefix}", line.`);
    },
  );
});

describe('reversión devuelta', () => {
  it('rechaza una respuesta que no es la reversión del asiento pedido', async () => {
    const answer = (reversalOf: number) =>
      ({
        request: () =>
          Promise.resolve(
            rawDetail({ id: 9, reversal_of: reversalOf, reversal_of_number: 'OD-2026-000003' }),
          ),
      }) as unknown as ApiClient;
    const input = { date: '2026-12-01', documentReference: 'R', documentDate: '', description: '' };
    await expect(reverseEntry(answer(4), '4', input, 'k')).resolves.toMatchObject({
      id: '9',
      reversalOfId: '4',
    });
    await expect(reverseEntry(answer(5), '4', input, 'k')).rejects.toThrow(ContractError);
  });
});
