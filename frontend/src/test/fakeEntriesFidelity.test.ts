/**
 * Fidelidad del backend falso de asientos (fakeEntries.ts) frente a las reglas REALES de
 * backend/apps/accounting (serializers.py, views.py, services.py, report_views.py y
 * reports.py).
 *
 * Cada prueba describe lo que hace el backend real. El último bloque comprueba que los
 * mensajes que devuelve el falso siguen escritos así en el código Python: si el backend
 * cambia un mensaje, las pruebas de pantalla dejarían de reflejarlo.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import serializersPyRaw from '../../../backend/apps/accounting/serializers.py?raw';
import servicesPyRaw from '../../../backend/apps/accounting/services.py?raw';
import reportsPyRaw from '../../../backend/apps/accounting/reports.py?raw';
import viewsPyRaw from '../../../backend/apps/accounting/views.py?raw';
import { entriesWorld, entryChart, type EntriesWorld, worldRoutes } from './entryFixtures';
import { fiscalYear, type RawAccount } from './fakeAccounting';
import { entryLine, type RawJournal, rawEntry, sampleJournals } from './fakeEntries';
import { defined, hostFor, type RecordedRequest, type TestCompanyId } from './fakeApi';

type Role = 'admin' | 'accountant' | 'viewer';

/** Fuentes de Python con saltos de línea normalizados (en Windows llegan con CRLF). */
const lf = (text: string) => text.replace(/\r\n/g, '\n');
const serializersPy = lf(serializersPyRaw);
const servicesPy = lf(servicesPyRaw);
const reportsPy = lf(reportsPyRaw);
const viewsPy = lf(viewsPyRaw);

function call(
  world: EntriesWorld,
  method: 'GET' | 'POST',
  url: string,
  body?: unknown,
  headers: Record<string, string> = {},
  company: TestCompanyId = '1',
): Response {
  const routes = worldRoutes(world);
  const path = url.split('?')[0] ?? url;
  const request: RecordedRequest = {
    url: `/api${url}`,
    method,
    headers,
    body: body === undefined ? null : JSON.stringify(body),
    host: hostFor(company),
  };
  const segments = path.split('/').filter(Boolean);
  const route =
    routes[path] ??
    (segments[1] === 'entries' && segments.length === 3
      ? routes['/accounting/entries/*/']
      : routes['/accounting/entries/*/*/']);
  return defined(route)(request);
}

async function bodyOf(response: Response): Promise<Record<string, unknown>> {
  return (await response.json()) as Record<string, unknown>;
}

function world(role: Role = 'admin') {
  return entriesWorld({ '1': role, '2': 'viewer', '3': 'accountant' });
}

/** Asiento válido: 57 Caja al Debe y 701 Ventas al Haber, en el diario OD. */
function valid(overrides: Record<string, unknown> = {}) {
  return {
    journal: 2,
    date: '2026-12-01',
    description: 'Venta del día',
    document_reference: 'TK-99',
    lines: [
      { account: 6, debit: '1000' },
      { account: 8, credit: '1000' },
    ],
    ...overrides,
  };
}

async function detailOf(response: Response) {
  expect(response.status).toBe(400);
  return (await bodyOf(response))['detail'];
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-09T10:00:00Z'));
});

afterEach(() => {
  vi.useRealTimers();
});

describe('backend falso de asientos: lista (EntryFilterSerializer, get_queryset)', () => {
  const numbers = async (response: Response) =>
    ((await bodyOf(response))['results'] as { number: string }[]).map((e) => e.number);

  it('por defecto ordena por año, diario y número; registration y date también', async () => {
    const w = world();
    expect(await numbers(call(w, 'GET', '/accounting/entries/?page=1'))).toEqual([
      'BQ-2026-000001',
      'OD-2026-000001',
      'OD-2026-000002',
      'OD-2026-000003',
      'VE-2026-000001',
    ]);
    expect(await numbers(call(w, 'GET', '/accounting/entries/?order=registration'))).toEqual([
      'VE-2026-000001',
      'OD-2026-000001',
      'OD-2026-000002',
      'OD-2026-000003',
      'BQ-2026-000001',
    ]);
    expect(
      await numbers(
        call(w, 'GET', '/accounting/entries/?order=date&date_from=2026-03-15&date_to=2026-04-20'),
      ),
    ).toEqual(['OD-2026-000001', 'OD-2026-000002', 'OD-2026-000003']);
  });

  it('la lista no lleva líneas, importes ni el email de quien contabilizó', async () => {
    const body = await bodyOf(call(world(), 'GET', '/accounting/entries/'));
    const first = (body['results'] as Record<string, unknown>[])[0] ?? {};
    expect(Object.keys(first).sort()).toEqual(
      [
        'id',
        'number',
        'registration_number',
        'fiscal_year',
        'journal',
        'journal_code',
        'year',
        'sequence_number',
        'date',
        'description',
        'document_reference',
        'document_date',
        'line_count',
        'reversal_of',
        'reversal_of_number',
        'reversed_by',
        'reversed_by_number',
        'created_at',
      ].sort(),
    );
    expect(serializersPy).toContain('"line_count",\n            "reversal_of",');
    expect(serializersPy).toContain('"registration_number",\n            # Ejercicio del asiento');
    expect(serializersPy).toContain('"fiscal_year",\n            "journal",');
    // El número de contabilización no se publica en los asientos.
    expect(first).not.toHaveProperty('posting_number');
    expect(serializersPy).not.toContain('"posting_number"');
  });

  it('parámetros estrictos y periodo invertido', async () => {
    const w = world();
    let response = call(w, 'GET', '/accounting/entries/?foo=1');
    expect(response.status).toBe(400);
    expect(await bodyOf(response)).toEqual({ foo: ['Parámetro no admitido.'] });
    response = call(w, 'GET', '/accounting/entries/?order=amount');
    expect(await bodyOf(response)).toEqual({
      order: ['Orden no válido: usa number, registration o date.'],
    });
    response = call(w, 'GET', '/accounting/entries/?date_from=2026-05-01&date_to=2026-04-01');
    expect(await bodyOf(response)).toEqual({
      non_field_errors: ['date_from no puede ser posterior a date_to.'],
    });
    response = call(w, 'GET', '/accounting/entries/?page=9');
    expect(response.status).toBe(404);
  });
});

describe('backend falso de asientos: detalle', () => {
  it('líneas con moneda extranjera y email de quien contabilizó; el lector no lo recibe', async () => {
    const admin = await bodyOf(call(world(), 'GET', '/accounting/entries/4/'));
    expect(admin['created_by_email']).toBe('ana@example.com');
    const [first] = admin['lines'] as Record<string, unknown>[];
    expect(first).toMatchObject({
      debit: '655957.00',
      credit: '0.00',
      currency: 'EUR',
      amount_currency: '1000.00',
      exchange_rate: '655.95700000',
    });
    const viewer = await bodyOf(call(world('viewer'), 'GET', '/accounting/entries/4/'));
    expect(viewer).not.toHaveProperty('created_by_email');
    expect(viewer).not.toHaveProperty('invoice_number');
    expect(serializersPy).toContain('internal_user_email_fields = ("created_by_email",)');
  });

  it('un asiento de otra empresa o inexistente: 404', () => {
    expect(call(world(), 'GET', '/accounting/entries/20/').status).toBe(404);
    expect(call(world(), 'GET', '/accounting/entries/20/', undefined, {}, '2').status).toBe(200);
  });
});

describe('backend falso de asientos: alta (EntryCreateSerializer y services)', () => {
  it('el lector no contabiliza (403); admin y contador sí', () => {
    expect(call(world('viewer'), 'POST', '/accounting/entries/', valid()).status).toBe(403);
    const response = call(world('accountant'), 'POST', '/accounting/entries/', valid());
    expect(response.status).toBe(201);
    expect(viewsPy).toContain('"create": permissions.POST_ENTRY_ROLES');
    expect(viewsPy).toContain('"reverse": permissions.REVERSE_ENTRY_ROLES');
  });

  it('numeración por diario y año y número de registro de la empresa', async () => {
    const created = await bodyOf(call(world(), 'POST', '/accounting/entries/', valid()));
    expect(created).toMatchObject({
      number: 'OD-2026-000004',
      registration_number: 6,
      fiscal_year: 1,
      journal_code: 'OD',
      line_count: 2,
      reversal_of: null,
      reversed_by: null,
    });
    const lines = created['lines'] as Record<string, unknown>[];
    expect(lines[0]).toMatchObject({ debit: '1000.00', credit: '0.00', currency: null });
  });

  it('número de registro por ejercicio: vuelve a 1 en un ejercicio sin asientos (0021)', async () => {
    const w = world();
    w.accounting.fiscalYears.get('1')?.push(fiscalYear(2, '2025-01-01', '2025-12-31'));
    const created = await bodyOf(
      call(w, 'POST', '/accounting/entries/', valid({ date: '2025-06-02' })),
    );
    expect(created).toMatchObject({ registration_number: 1, fiscal_year: 2 });
    expect(created).not.toHaveProperty('posting_number');
    const next = await bodyOf(call(w, 'POST', '/accounting/entries/', valid()));
    expect(next).toMatchObject({ registration_number: 6, fiscal_year: 1 });
    // Orden de registro: ejercicio (por su inicio) y número.
    const ordered = await bodyOf(call(w, 'GET', '/accounting/entries/?order=registration'));
    const rows = ordered['results'] as { fiscal_year: number; registration_number: number }[];
    expect(rows.map((row) => [row.fiscal_year, row.registration_number])).toEqual([
      [2, 1],
      [1, 1],
      [1, 2],
      [1, 3],
      [1, 4],
      [1, 5],
      [1, 6],
    ]);
    // La foto fija de los informes usa el número de contabilización global (7 asientos).
    const report = await bodyOf(call(w, 'GET', '/accounting/reports/general-journal/'));
    expect(report).toMatchObject({ last_posting_number: 7, last_registration_number: 7 });
    expect(viewsPy).toContain('qs.order_by("fiscal_year__start_date", "registration_number")');
  });

  it('importe negativo en el alta: 400 con el motivo del storno, en la línea', async () => {
    const response = call(
      world(),
      'POST',
      '/accounting/entries/',
      valid({
        lines: [
          { account: 6, debit: '-1000' },
          { account: 8, credit: '\u22121000' },
        ],
      }),
    );
    const negative =
      'Los importes negativos no se admiten al registrar un asiento: solo los genera la corrección (storno) de un asiento. Para anular un asiento, usa «Revertir».';
    expect(await bodyOf(response)).toEqual({
      lines: { '0': { debit: [negative] }, '1': { credit: [negative] } },
    });
    expect(serializersPy).toContain(
      '"Los importes negativos no se admiten al registrar un asiento: solo los genera "',
    );
    expect(serializersPy).toContain(
      '"la corrección (storno) de un asiento. Para anular un asiento, usa «Revertir»."',
    );
    expect(serializersPy).toContain(
      'NEGATIVE_RE = re.compile(r"[-\\u2212][0-9]{1,18}(\\.[0-9]{1,10})?")',
    );
  });

  it('errores de forma por campo y por línea (índice desde 0)', async () => {
    const w = world();
    let response = call(w, 'POST', '/accounting/entries/', { ...valid(), extra: 1 });
    expect(await bodyOf(response)).toEqual({ extra: ['Campo no admitido.'] });
    response = call(w, 'POST', '/accounting/entries/', valid({ journal: 99 }));
    expect(await bodyOf(response)).toEqual({ journal: ['El diario no existe.'] });
    response = call(
      w,
      'POST',
      '/accounting/entries/',
      valid({
        lines: [
          { account: 999, debit: '1000' },
          { account: 8, credit: '10,5', party: 77 },
        ],
      }),
    );
    expect(await bodyOf(response)).toEqual({
      lines: {
        '0': { account: ['La cuenta no existe.'] },
        '1': {
          credit: ['Importe no válido: solo dígitos, como máximo 18 enteros y 2 decimales.'],
          party: ['El tercero no existe.'],
        },
      },
    });
    response = call(w, 'POST', '/accounting/entries/', valid({ lines: [{ account: 6 }] }));
    expect(await bodyOf(response)).toEqual({ lines: ['Un asiento necesita al menos dos líneas.'] });
    expect(serializersPy).toContain('"min_length": "Un asiento necesita al menos dos líneas."');
    expect(serializersPy).toContain('["La cuenta no existe."]');
    expect(serializersPy).toContain('["El tercero no existe."]');
  });

  it('fecha: no futura (Malabo) y en un periodo abierto', async () => {
    const w = world();
    expect(
      await detailOf(call(w, 'POST', '/accounting/entries/', valid({ date: '2026-12-10' }))),
    ).toBe('La fecha del asiento (2026-12-10) no puede ser posterior a hoy (2026-12-09).');
    expect(
      await detailOf(call(w, 'POST', '/accounting/entries/', valid({ date: '2026-01-15' }))),
    ).toBe(
      'No se puede contabilizar con fecha 2026-01-15: el periodo del 2026-01-01 al 2026-01-31 está cerrado y el cierre es definitivo.',
    );
    expect(
      await detailOf(call(w, 'POST', '/accounting/entries/', valid({ date: '2026-02-15' }))),
    ).toBe(
      'No se puede contabilizar con fecha 2026-02-15: el periodo del 2026-02-01 al 2026-02-28 está bloqueado. Un administrador puede desbloquearlo.',
    );
    expect(
      await detailOf(call(w, 'POST', '/accounting/entries/', valid({ date: '2025-12-31' }))),
    ).toMatch(/^No se puede contabilizar con fecha 2025-12-31: ningún ejercicio contable/);
  });

  it('cabecera: diario activo, justificante no reservado y fecha del justificante', async () => {
    const w = world();
    expect(await detailOf(call(w, 'POST', '/accounting/entries/', valid({ journal: 1 })))).toBe(
      'El diario BQ está desactivado.',
    );
    expect(
      await detailOf(
        call(w, 'POST', '/accounting/entries/', valid({ document_reference: 'fv 2026-000123' })),
      ),
    ).toMatch(/^El justificante fv 2026-000123 se parece a un número de factura de venta/);
    expect(
      await detailOf(
        call(w, 'POST', '/accounting/entries/', valid({ document_date: '2026-12-31' })),
      ),
    ).toBe('La fecha del justificante (2026-12-31) no puede ser posterior a hoy (2026-12-09).');
    const blank = call(w, 'POST', '/accounting/entries/', valid({ document_reference: '  ' }));
    expect(await bodyOf(blank)).toEqual({
      document_reference: ['Este campo no puede estar en blanco.'],
    });
  });

  it('líneas: cuenta de movimiento y activa, tercero, decimales de XAF, un lado y cuadre', async () => {
    const w = world();
    const lines = (first: Record<string, unknown>) =>
      valid({ lines: [first, { account: 8, credit: '1000' }] });
    const post = (body: unknown) => detailOf(call(w, 'POST', '/accounting/entries/', body));
    expect(await post(lines({ account: 2, debit: '1000' }))).toBe(
      'Línea 1: la cuenta 41 tiene subcuentas; usa una subcuenta.',
    );
    expect(await post(lines({ account: 5, debit: '1000' }))).toBe(
      'Línea 1: la cuenta 52 está desactivada.',
    );
    expect(await post(lines({ account: 3, debit: '1000' }))).toBe(
      'Línea 1: la cuenta 411 exige un tercero (cliente, proveedor...).',
    );
    expect(await post(lines({ account: 6, debit: '1000', party: 1 }))).toBe(
      'Línea 1: la cuenta 57 no admite tercero.',
    );
    expect(await post(lines({ account: 3, debit: '1000', party: 3 }))).toBe(
      'Línea 1: el tercero Eyang Obiang, Pedro está desactivado.',
    );
    expect(await post(lines({ account: 6, debit: '999.5' }))).toBe(
      'Línea 1: Debe admite como máximo 0 decimales en XAF.',
    );
    expect(await post(lines({ account: 6, debit: '1000', credit: '5' }))).toBe(
      'Línea 1: indica un importe en el Debe o en el Haber, no ambos.',
    );
    expect(await post(lines({ account: 6, debit: '900' }))).toBe(
      'El asiento no cuadra: Debe 900 y Haber 1000.',
    );
    // «1000.00» en XAF: mismo valor que 1000, se acepta.
    const ok = call(
      w,
      'POST',
      '/accounting/entries/',
      lines({ account: 3, debit: '1000.00', party: 1 }),
    );
    expect(ok.status).toBe(201);
  });

  it('Idempotency-Key: mismo contenido repite la respuesta; otro contenido, 422', async () => {
    const w = world();
    const headers = { 'idempotency-key': 'k-1' };
    const first = await bodyOf(call(w, 'POST', '/accounting/entries/', valid(), headers));
    const again = call(w, 'POST', '/accounting/entries/', valid(), headers);
    expect(again.status).toBe(201);
    expect(again.headers.get('Idempotent-Replayed')).toBe('true');
    expect((await bodyOf(again))['id']).toBe(first['id']);
    expect(w.entries.entriesOf('1')).toHaveLength(6);
    const other = call(w, 'POST', '/accounting/entries/', valid({ description: 'Otra' }), headers);
    expect(other.status).toBe(422);
    // Un error no gasta la clave.
    const bad = call(w, 'POST', '/accounting/entries/', valid({ date: '2026-12-31' }), {
      'idempotency-key': 'k-2',
    });
    expect(bad.status).toBe(400);
    expect(
      call(w, 'POST', '/accounting/entries/', valid(), { 'idempotency-key': 'k-2' }).status,
    ).toBe(201);
  });
});

describe('backend falso de asientos: reversión (reverse_entry)', () => {
  const body = (overrides: Record<string, unknown> = {}) => ({
    date: '2026-12-01',
    document_reference: 'Corrección',
    ...overrides,
  });

  it('el lector recibe 403 antes de buscar el asiento', () => {
    expect(call(world('viewer'), 'POST', '/accounting/entries/999/reverse/', body()).status).toBe(
      403,
    );
    expect(call(world(), 'POST', '/accounting/entries/999/reverse/', body()).status).toBe(404);
  });

  it('no se revierte una reversión, un asiento ya revertido ni el de una factura', async () => {
    const w = world();
    expect(await detailOf(call(w, 'POST', '/accounting/entries/3/reverse/', body()))).toBe(
      'El asiento OD-2026-000002 ya es una reversión; no se puede revertir.',
    );
    expect(await detailOf(call(w, 'POST', '/accounting/entries/2/reverse/', body()))).toBe(
      'El asiento OD-2026-000001 ya está revertido.',
    );
    expect(await detailOf(call(w, 'POST', '/accounting/entries/1/reverse/', body()))).toBe(
      'El asiento VE-2026-000001 es el de la factura FV-2026-000001: no se revierte. Una factura emitida se corrige con un abono.',
    );
    expect(
      await detailOf(
        call(w, 'POST', '/accounting/entries/4/reverse/', body({ date: '2026-04-19' })),
      ),
    ).toBe('La reversión no puede tener fecha anterior al asiento original.');
    const missing = call(w, 'POST', '/accounting/entries/4/reverse/', { date: '2026-12-01' });
    expect(await bodyOf(missing)).toEqual({ document_reference: ['Este campo es requerido.'] });
  });

  it('storno de las líneas (mismas columnas, en negativo), concepto por defecto y marca en el original; diario desactivado admitido', async () => {
    const w = world();
    const created = await bodyOf(call(w, 'POST', '/accounting/entries/4/reverse/', body()));
    expect(created).toMatchObject({
      number: 'OD-2026-000004',
      reversal_of: 4,
      reversal_of_number: 'OD-2026-000003',
      description: 'Reversión del asiento OD-2026-000003',
      document_reference: 'Corrección',
    });
    const [first, second] = created['lines'] as Record<string, unknown>[];
    expect(first).toMatchObject({
      debit: '-655957.00',
      credit: '0.00',
      currency: 'EUR',
      amount_currency: '-1000.00',
      exchange_rate: '655.95700000',
    });
    expect(second).toMatchObject({ debit: '0.00', credit: '-655957.00' });
    const original = await bodyOf(call(w, 'GET', '/accounting/entries/4/'));
    expect(original['reversed_by_number']).toBe('OD-2026-000004');
    const bank = call(w, 'POST', '/accounting/entries/5/reverse/', body());
    expect(bank.status).toBe(201);
  });

  it('sin storno en otro ejercicio: fecha posterior al fin del ejercicio del asiento', async () => {
    const w = world();
    w.accounting.fiscalYears.get('1')?.push(fiscalYear(2, '2027-01-01', '2027-12-31'));
    vi.setSystemTime(new Date('2027-01-05T10:00:00Z'));
    expect(
      await detailOf(
        call(w, 'POST', '/accounting/entries/4/reverse/', body({ date: '2027-01-04' })),
      ),
    ).toBe(
      'El asiento OD-2026-000003 es del ejercicio que terminó el 31/12/2026: no se puede corregir con un storno en otro ejercicio. Registra un asiento de corrección contra la cuenta 12 (errores de ejercicios anteriores).',
    );
    expect(
      call(w, 'POST', '/accounting/entries/4/reverse/', body({ date: '2026-12-31' })).status,
    ).toBe(201);
    expect(servicesPy).toContain('f"Reversión del asiento {entry.number}"');
  });
});

describe('backend falso de asientos: informes', () => {
  it('libro diario: periodo por defecto, totales del periodo, orden y página inexistente', async () => {
    const w = world();
    const body = await bodyOf(
      call(w, 'GET', '/accounting/reports/general-journal/?order=date&page=1'),
    );
    expect(body).toMatchObject({
      date_from: '2026-01-01',
      date_to: '2026-12-09',
      currency: 'XAF',
      last_posting_number: 5,
      last_registration_number: 5,
      order: 'date',
      count: 5,
      page: 1,
      page_size: 50,
      num_pages: 1,
      // El storno (asiento 3) resta en su columna: 3.593.457 − 2 × 500.000.
      totals: { debit: '2593457', credit: '2593457' },
    });
    const first = (body['results'] as Record<string, unknown>[])[0] ?? {};
    expect((first['lines'] as Record<string, unknown>[])[0]).toMatchObject({ debit: '1837500' });
    const missing = call(w, 'GET', '/accounting/reports/general-journal/?page=3');
    expect(missing.status).toBe(404);
    expect(await bodyOf(missing)).toEqual({ detail: 'La página 3 no existe: hay 1.' });
    const reversed = call(
      w,
      'GET',
      '/accounting/reports/general-journal/?date_from=2026-05-01&date_to=2026-04-01',
    );
    expect(await bodyOf(reversed)).toEqual({
      detail: 'La fecha inicial (date_from) no puede ser posterior a la final (date_to).',
    });
    expect(call(w, 'GET', '/accounting/reports/general-journal/?account=1').status).toBe(400);
    expect(reportsPy).toContain('f"La página {page} no existe: hay {num_pages}."');
  });

  it('centralización: meses con sus diarios, marca partial y diario desactivado', async () => {
    const body = await bodyOf(
      call(
        world(),
        'GET',
        '/accounting/reports/centralization/?date_from=2026-03-12&date_to=2026-04-30',
      ),
    );
    expect(body['months']).toEqual([
      {
        year: 2026,
        month: 3,
        partial: true,
        journals: [
          {
            journal: 2,
            journal_code: 'OD',
            journal_name: 'Operaciones diversas',
            journal_is_active: true,
            debit: '500000',
            credit: '500000',
          },
        ],
        totals: { debit: '500000', credit: '500000' },
      },
      {
        year: 2026,
        month: 4,
        partial: false,
        journals: [
          {
            journal: 2,
            journal_code: 'OD',
            journal_name: 'Operaciones diversas',
            journal_is_active: true,
            // Storno de −500.000 (asiento 3) y cobro de 655.957 (asiento 4).
            debit: '155957',
            credit: '155957',
          },
        ],
        totals: { debit: '155957', credit: '155957' },
      },
    ]);
    const all = await bodyOf(call(world(), 'GET', '/accounting/reports/centralization/'));
    const journals = all['journals'] as Record<string, unknown>[];
    expect(journals.map((row) => [row['journal_code'], row['journal_is_active']])).toEqual([
      ['BQ', false],
      ['OD', true],
      ['VE', true],
    ]);
  });

  it('format_amount no redondea: un céntimo en una empresa en XAF hace fallar el informe', () => {
    const [, od] = sampleJournals() as [RawJournal, RawJournal];
    const chart = entryChart();
    const [cash, sales] = ['57', '701'].map((code) =>
      defined(chart.find((account) => account.code === code)),
    ) as [RawAccount, RawAccount];
    const odd = rawEntry(1, od, 1, '2026-03-10', [
      entryLine(1, cash, '100.50', '0'),
      entryLine(2, sales, '0', '100.50'),
    ]);
    const w = entriesWorld({ '1': 'admin', '2': 'viewer', '3': 'accountant' }, { alfa: [odd] });
    expect(() => call(w, 'GET', '/accounting/reports/general-journal/')).toThrow(/Inexact/);
    expect(reportsPy).toContain('ctx.traps[Inexact] = True');
    // Con ceros descartados (100.00 en XAF) no hay nada que redondear.
    const round = rawEntry(1, od, 1, '2026-03-10', [
      entryLine(1, cash, '100', '0'),
      entryLine(2, sales, '0', '100'),
    ]);
    const ok = entriesWorld({ '1': 'admin', '2': 'viewer', '3': 'accountant' }, { alfa: [round] });
    expect(call(ok, 'GET', '/accounting/reports/general-journal/').status).toBe(200);
  });
});

describe('los mensajes del falso siguen en el backend', () => {
  it.each([
    'no puede ser posterior a hoy',
    'No se puede contabilizar con fecha',
    'ningún ejercicio "\n            "contable de la empresa cubre esa fecha',
    'está bloqueado. Un administrador puede desbloquearlo.',
    'está cerrado y el cierre es definitivo.',
    'f"El diario {journal.code} está desactivado."',
    '"La referencia del justificante es obligatoria."',
    'se parece a un número de factura de "\n            "venta (FV-AAAA-NNNNNN)',
    '"El concepto del asiento es obligatorio."',
    'f"Línea {n}: la cuenta {account.code} está desactivada."',
    'tiene subcuentas; usa una subcuenta.',
    'es solo de agrupación y no admite "\n            "movimientos; usa una subcuenta.',
    'exige un tercero (cliente, proveedor...).',
    'f"Línea {n}: la cuenta {account.code} no admite tercero."',
    'f"Línea {n}: el tercero {party} está desactivado."',
    'f"Línea {n}: {label} admite como máximo {decimals} decimales en {currency}."',
    'f"Línea {n}: indica un importe en el Debe o en el Haber, no ambos."',
    'f"El asiento no cuadra: Debe {total_debit} y Haber {total_credit}."',
    'ya es una reversión; no se puede revertir.',
    'f"El asiento {entry.number} ya está revertido."',
    'no se revierte. "\n            "Una factura emitida se corrige con un abono.',
    '"La reversión no puede tener fecha anterior al asiento original."',
    'f"El asiento {entry.number} es del ejercicio que terminó el "',
    ': no se puede corregir con un storno en "\n            "otro ejercicio. Registra un asiento de corrección contra la cuenta 12 "\n            "(errores de ejercicios anteriores).',
  ])('services.py: %s', (fragment) => {
    expect(servicesPy).toContain(fragment);
  });

  it('serializers.py y reports.py', () => {
    expect(serializersPy).toContain('"date_from no puede ser posterior a date_to."');
    expect(serializersPy).toContain('"Orden no válido: usa number, registration o date."');
    expect(serializersPy).toContain('"Orden no válido: usa date o registration."');
    expect(serializersPy).toContain('hint="solo dígitos, como máximo 18 enteros y 2 decimales"');
    expect(serializersPy).toContain('"invalid": "Importe no válido: {hint}."');
    expect(reportsPy).toContain(
      '"La fecha inicial (date_from) no puede ser posterior a la final (date_to)."',
    );
  });
});
