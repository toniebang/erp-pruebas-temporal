/**
 * Datos de las pruebas de asientos: plan, terceros, diarios, ejercicio 2026 y asientos de
 * Alfa (1, XAF, admin), Beta (2, EUR, lectora) y Gamma (3, XAF, contadora).
 *
 * Asientos de Alfa (registro = contabilización = id, todos en el ejercicio 1, 2026):
 *   1 VE-2026-000001  10-03  factura FV-2026-000001 (411 Construcciones / 701)
 *   2 OD-2026-000001  15-03  venta al contado, revertida por el 3
 *   3 OD-2026-000002  02-04  storno del 2 (mismas columnas, importes en negativo)
 *   4 OD-2026-000003  20-04  cobro en euros (línea en EUR con tipo de cambio)
 *   5 BQ-2026-000001  05-05  en el diario BQ, hoy desactivado
 */
import {
  account,
  FakeAccounting,
  fiscalYear,
  type RawAccount,
  sampleChart,
} from './fakeAccounting';
import {
  type RawEntry,
  entryLine,
  FakeEntries,
  journal,
  rawEntry,
  sampleJournals,
} from './fakeEntries';
import { FakeParties, party, sampleParties } from './fakeParties';

type Role = 'admin' | 'accountant' | 'viewer';

/** Plan de ejemplo + 7 Ventas > 701 (movimiento). */
export function entryChart(): RawAccount[] {
  return [
    ...sampleChart(),
    account(7, '7', 'Cuentas de ingresos'),
    account(8, '701', 'Ventas de mercaderías', { parent: 7, allows_posting: true }),
  ];
}

const byCode = (code: string): RawAccount => {
  const found = entryChart().find((item) => item.code === code);
  if (!found) throw new Error(`Cuenta ${code} ausente`);
  return found;
};

const CLIENT = { party: 1, party_code: 'CLI001', party_name: 'Construcciones Malabo SA' };

export function alfaEntries(): RawEntry[] {
  const [bq, od, ve] = sampleJournals() as [
    ReturnType<typeof journal>,
    ReturnType<typeof journal>,
    ReturnType<typeof journal>,
  ];
  const invoice = rawEntry(
    1,
    ve,
    1,
    '2026-03-10',
    [
      entryLine(1, byCode('411'), '1837500', '0', { ...CLIENT, description: 'Factura de obra' }),
      entryLine(2, byCode('701'), '0', '1837500'),
    ],
    {
      description: 'Factura FV-2026-000001',
      document_reference: 'FV-2026-000001',
      document_date: '2026-03-10',
      invoice_number: 'FV-2026-000001',
    },
  );
  const sale = rawEntry(
    2,
    od,
    1,
    '2026-03-15',
    [entryLine(1, byCode('57'), '500000', '0'), entryLine(2, byCode('701'), '0', '500000')],
    {
      description: 'Venta al contado',
      document_reference: 'TK-15',
      reversed_by: 3,
      reversed_by_number: 'OD-2026-000002',
    },
  );
  const reversal = rawEntry(
    3,
    od,
    2,
    '2026-04-02',
    [entryLine(1, byCode('57'), '-500000', '0'), entryLine(2, byCode('701'), '0', '-500000')],
    {
      description: 'Reversión del asiento OD-2026-000001',
      document_reference: 'Corrección de OD-2026-000001',
      reversal_of: 2,
      reversal_of_number: 'OD-2026-000001',
    },
  );
  const foreign = rawEntry(
    4,
    od,
    3,
    '2026-04-20',
    [
      entryLine(1, byCode('57'), '655957', '0', {
        currency: 'EUR',
        amount_currency: '1000.00',
        exchange_rate: '655.95700000',
        description: 'Cobro en euros',
      }),
      entryLine(2, byCode('701'), '0', '655957'),
    ],
    { description: 'Venta en euros', document_reference: 'TK-EUR-1' },
  );
  const bank = rawEntry(
    5,
    bq,
    1,
    '2026-05-05',
    [entryLine(1, byCode('57'), '100000', '0'), entryLine(2, byCode('701'), '0', '100000')],
    { description: 'Traspaso del banco', document_reference: 'BQ-55' },
  );
  return [invoice, sale, reversal, foreign, bank];
}

/** Ejercicio 2026: enero cerrado, febrero bloqueado y el resto abierto. */
export function year2026() {
  return fiscalYear(1, '2026-01-01', '2026-12-31', ['closed', 'locked']);
}

export interface EntriesWorld {
  accounting: FakeAccounting;
  parties: FakeParties;
  entries: FakeEntries;
}

/** Los tres falsos, con los mismos roles en todos (por defecto, los de TEST_ROLES). */
export function entriesWorld(
  roles: Record<string, Role> = { '1': 'admin', '2': 'viewer', '3': 'accountant' },
  options: { alfa?: RawEntry[] } = {},
): EntriesWorld {
  const accounting = new FakeAccounting({
    accounts: { '1': entryChart(), '2': entryChart(), '3': entryChart() },
    fiscalYears: { '1': [year2026()], '2': [year2026()], '3': [year2026()] },
    roles,
  });
  const parties = new FakeParties({
    parties: {
      '1': sampleParties(),
      '2': [party(20, 'Beta Cliente Único', { is_customer: true })],
      '3': sampleParties(),
    },
    roles,
    currencies: { '2': 'EUR' },
  });
  const betaJournal = journal(10, 'OD', 'Opérations diverses');
  const entries = new FakeEntries({
    accounting,
    parties,
    journals: { '1': sampleJournals(), '2': [betaJournal], '3': sampleJournals() },
    entries: {
      '1': options.alfa ?? alfaEntries(),
      '2': [
        rawEntry(
          20,
          betaJournal,
          1,
          '2026-02-10',
          [entryLine(1, byCode('57'), '10.50', '0'), entryLine(2, byCode('701'), '0', '10.50')],
          { description: 'Petite vente', document_reference: 'T-1' },
        ),
      ],
      '3': alfaEntries(),
    },
    roles,
    currencies: { '2': 'EUR' },
  });
  return { accounting, parties, entries };
}

/** Rutas de los tres falsos juntas. */
export function worldRoutes(world: EntriesWorld) {
  return { ...world.accounting.routes(), ...world.parties.routes(), ...world.entries.routes() };
}
