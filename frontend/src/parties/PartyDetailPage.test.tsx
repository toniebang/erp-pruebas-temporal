import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { assertFrench } from '../test/assertFrench';
import { defined, json, meFor, type RecordedRequest, type TestCompanyId } from '../test/fakeApi';
import { FakeParties, party, partyLine, sampleParties } from '../test/fakeParties';
import { renderApp } from '../test/renderApp';

type Extra = Record<string, (r: RecordedRequest) => Response | Promise<Response>>;

/** Movimientos del cliente 1: saldo anterior de 2025, una factura, un cobro y una reversión. */
function lines() {
  return [
    partyLine(1, 1, '2025-12-20', '1000000', '0'),
    partyLine(1, 2, '2026-02-10', '1837500', '0', {
      description: 'Factura FV-2026-000002',
    }),
    partyLine(1, 3, '2026-03-05', '0', '837500', {
      journal_code: 'BQ',
      entry_number: 'BQ-2026-000001',
      document_reference: 'TRF-88',
      entry_description: 'Cobro por transferencia',
      account: 5,
      account_code: '4111',
      account_name: 'Clientes, cobros',
    }),
    partyLine(1, 4, '2026-03-06', '0', '1837500', {
      entry_number: 'VE-2026-000004',
      entry_description: 'Anulación de la factura',
      reversal_of_number: 'VE-2026-000002',
    }),
  ];
}

function fakeFor() {
  return new FakeParties({
    parties: {
      '1': sampleParties(),
      '2': [party(20, 'Beta Cliente Único', { is_customer: true, address: 'Secreta 1' })],
      '3': sampleParties(),
    },
    lines: { '1': lines(), '2': [partyLine(20, 9, '2026-01-02', '10.50', '0')], '3': lines() },
    roles: { '1': 'admin', '2': 'viewer', '3': 'accountant' },
    currencies: { '2': 'EUR' },
  });
}

/**
 * Ficha abierta en la dirección de la empresa `company`: Alfa (1) admin (XAF), Beta (2)
 * lector (EUR), Gamma (3) contador (XAF).
 */
function setup(
  fake: FakeParties,
  path = '/parties/1',
  company: TestCompanyId = '1',
  extra: Extra = {},
) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor(company)),
      ...fake.routes(),
      ...extra,
    },
    path,
    { company },
  );
}

const heading = (name: string) => screen.findByRole('heading', { level: 1, name });
const ledgerTable = () => screen.findByRole('table', { name: /^Mayor de «/ });
const reportCalls = (requests: RecordedRequest[], report: string) =>
  requests.filter((r) => r.url.startsWith(`/api/accounting/reports/${report}/`));

function rowTexts(table: HTMLElement): string[][] {
  return within(table)
    .getAllByRole('row')
    .slice(1)
    .map((row) =>
      within(row)
        .queryAllByRole('cell')
        .map((cell) => cell.textContent),
    );
}

beforeEach(() => {
  // «Hoy» fijo (Africa/Malabo): el periodo por defecto es del 01-01-2026 al 09-12-2026.
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-09T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Ficha del tercero: datos', () => {
  it('administrador: todos los datos, también contacto y quién lo creó', async () => {
    setup(fakeFor());
    await heading('Construcciones Malabo SA');
    const data = screen.getByRole('region', { name: 'Datos del tercero' });
    const value = (label: string) =>
      within(data).getByText(label, { selector: 'dt' }).nextElementSibling?.textContent;
    expect(value('Tipo de persona')).toBe('Persona jurídica');
    expect(value('Tipo')).toBe('Cliente');
    expect(value('Código')).toBe('CLI001');
    expect(value('NIF')).toBe('GQ123456');
    expect(value('Nombre comercial')).toBe('Comalsa');
    expect(value('País')).toBe('Guinea Ecuatorial (GQ)');
    expect(value('Forma jurídica')).toBe('SA');
    expect(value('Número RCCM o del Registro Mercantil')).toBe('GQ-MAL-2020-B-123');
    expect(value('Plazo de pago (días)')).toBe('30 días');
    expect(value('Ciudad')).toBe('Malabo');
    expect(value('Dirección')).toBe('Calle de la Independencia 4');
    expect(value('Email')).toBe('compras@comalsa.gq');
    expect(value('Teléfono')).toBe('+240 222 111 222');
    expect(value('Notas')).toBe('Pagan por transferencia.');
    expect(value('Creado por')).toBe('ana@example.com');
    expect(within(data).getByText('Activo')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Volver a la lista de terceros' })).toHaveAttribute(
      'href',
      '/parties',
    );
    // El menú marca «Terceros» también en la ficha.
    expect(screen.getByRole('link', { name: 'Terceros' })).toHaveAttribute('aria-current', 'page');
  });

  it('lector: solo lo que envía el backend, sin dirección, email, teléfono, notas ni creador; sin acciones', async () => {
    const { requests } = setup(fakeFor(), '/parties/20', '2');
    await heading('Beta Cliente Único');
    const data = screen.getByRole('region', { name: 'Datos del tercero' });
    for (const label of ['Dirección', 'Email', 'Teléfono', 'Notas', 'Creado por']) {
      expect(within(data).queryByText(label, { selector: 'dt' }), label).not.toBeInTheDocument();
    }
    expect(within(data).getByText('Ciudad', { selector: 'dt' })).toBeInTheDocument();
    expect(screen.queryByText('Secreta 1')).not.toBeInTheDocument();
    expect(data.textContent).not.toContain('undefined');
    expect(screen.queryByRole('button', { name: 'Editar datos' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Desactivar tercero/ })).not.toBeInTheDocument();
    // El mayor sí lo ve (todos los roles leen informes), en EUR con dos decimales.
    const table = await ledgerTable();
    expect(rowTexts(table)[1]?.slice(6)).toEqual(['10,50', '', '10,50']);
    const detail = defined(requests.find((r) => r.url === '/api/parties/20/'));
    expect(detail.host).toBe('beta-sarl.localhost:5173');
    expect(detail.headers['x-company']).toBeUndefined();
  });

  it('valores vacíos: «Sin indicar», no un hueco', async () => {
    setup(fakeFor(), '/parties/2');
    await heading('Distribuciones Bata SL');
    const data = screen.getByRole('region', { name: 'Datos del tercero' });
    const value = (label: string) =>
      within(data).getByText(label, { selector: 'dt' }).nextElementSibling?.textContent;
    expect(value('Nombre comercial')).toBe('Sin indicar');
    expect(value('Plazo de pago (días)')).toBe('Sin indicar');
    expect(value('Email')).toBe('Sin indicar');
  });

  it('tercero que no existe en la empresa: error claro', async () => {
    setup(fakeFor(), '/parties/999');
    expect(await screen.findByText('No se ha podido cargar el tercero.')).toBeInTheDocument();
    expect(
      screen.getByText(/El dato ya no existe o no pertenece a esta empresa/),
    ).toBeInTheDocument();
  });
});

describe('Ficha del tercero: mayor', () => {
  it('pide el mayor del periodo por defecto y muestra los importes formateados y los totales del servidor', async () => {
    const { requests } = setup(fakeFor());
    const table = await ledgerTable();
    expect(table).toHaveAccessibleName(
      'Mayor de «Construcciones Malabo SA» del 01/01/2026 al 09/12/2026',
    );
    const call = defined(reportCalls(requests, 'party-ledger')[0]);
    expect(call.url).toBe(
      '/api/accounting/reports/party-ledger/?date_from=2026-01-01&date_to=2026-12-09&party=1&page=1',
    );
    expect(call.host).toBe('alfa.localhost:5173');
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((h) => h.textContent),
    ).toEqual([
      'Fecha',
      'Diario',
      'Asiento',
      'Justificante',
      'Concepto',
      'Cuenta',
      'Debe',
      'Haber',
      'Saldo',
    ]);
    const rows = rowTexts(table);
    expect(rows[0]).toEqual(['01/01/2026', '', '', '', 'Saldo anterior', '', '', '', '1.000.000']);
    expect(rows[1]).toEqual([
      '10/02/2026',
      'VE',
      'VE-2026-000002',
      'FV-2',
      'Factura FV-2026-000002',
      '411Clientes',
      '1.837.500',
      '',
      '2.837.500',
    ]);
    expect(rows[2]).toEqual([
      '05/03/2026',
      'BQ',
      'BQ-2026-000001',
      'TRF-88',
      'Cobro por transferencia',
      '4111Clientes, cobros',
      '',
      '837.500',
      '2.000.000',
    ]);
    expect(rows[3]?.[2]).toBe('VE-2026-000004Reversión de VE-2026-000002');
    expect(rows[3]?.[8]).toBe('162.500');

    // Totales del periodo (del servidor) con doble subrayado y saldo final.
    const total = within(table).getByRole('rowheader', { name: 'Total del periodo y saldo final' });
    const totalCells = within(defined(total.closest('tr'))).getAllByRole('cell');
    expect(totalCells.map((c) => c.textContent).slice(-3)).toEqual([
      '1.837.500',
      '2.675.000',
      '162.500',
    ]);
    for (const cell of totalCells.slice(-3)) expect(cell.className).toMatch(/total/);
    // Columnas numéricas a la derecha.
    expect(within(table).getByRole('columnheader', { name: 'Debe' }).className).toMatch(/numeric/);
    expect(screen.getByText(/Saldo positivo: deudor; negativo: acreedor/)).toBeInTheDocument();
  });

  it('sin movimientos ni saldo anterior: lo dice con el periodo', async () => {
    setup(fakeFor(), '/parties/2');
    expect(
      await screen.findByText(
        'Este tercero no tiene movimientos ni saldo anterior entre el 01/01/2026 y el 09/12/2026.',
      ),
    ).toBeInTheDocument();
  });

  it('cambiar el periodo: valida las fechas y pide el informe nuevo', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await ledgerTable();
    const from = screen.getByLabelText('Desde');
    const to = screen.getByLabelText('Hasta');
    await user.clear(from);
    await user.type(from, '01/04/2026');
    await user.clear(to);
    await user.type(to, '01/03/2026');
    await user.click(screen.getByRole('button', { name: 'Ver periodo' }));
    expect(
      screen.getByText('La fecha final no puede ser anterior a la inicial.'),
    ).toBeInTheDocument();
    expect(reportCalls(requests, 'party-ledger')).toHaveLength(1);

    await user.clear(from);
    await user.type(from, '01/03/2026');
    await user.clear(to);
    await user.type(to, '31/03/2026');
    await user.click(screen.getByRole('button', { name: 'Ver periodo' }));
    expect(
      await screen.findByText('Periodo: del 01/03/2026 al 31/03/2026, ambos incluidos.'),
    ).toBeInTheDocument();
    const table = await screen.findByRole('table', {
      name: 'Mayor de «Construcciones Malabo SA» del 01/03/2026 al 31/03/2026',
    });
    expect(reportCalls(requests, 'party-ledger').at(-1)?.url).toBe(
      '/api/accounting/reports/party-ledger/?date_from=2026-03-01&date_to=2026-03-31&party=1&page=1',
    );
    // Saldo anterior al 1 de marzo: 1.000.000 + 1.837.500.
    expect(rowTexts(table)[0]?.[8]).toBe('2.837.500');
  });

  it('pagina en el servidor (100 líneas): el saldo anterior solo en la primera página', async () => {
    const many = Array.from({ length: 120 }, (_, i) =>
      partyLine(2, 100 + i, '2026-05-01', '1000', '0', { registration_number: 100 + i }),
    );
    const fake = new FakeParties({ parties: { '1': sampleParties() }, lines: { '1': many } });
    const { requests } = setup(fake, '/parties/2');
    const user = userEvent.setup();
    let table = await ledgerTable();
    expect(rowTexts(table)).toHaveLength(101 + 1);
    expect(screen.getByText('Página 1 de 2')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Página siguiente' }));
    await waitFor(() => expect(screen.getByText('Página 2 de 2')).toBeInTheDocument());
    table = await ledgerTable();
    const rows = rowTexts(table);
    expect(rows).toHaveLength(20 + 1);
    expect(rows[0]?.[4]).not.toBe('Saldo anterior');
    // Saldo acumulado correcto en la página 2 y totales de todo el periodo.
    expect(rows[19]?.[8]).toBe('120.000');
    expect(rows[20]?.slice(-3)).toEqual(['120.000', '0', '120.000']);
    expect(reportCalls(requests, 'party-ledger').at(-1)?.url).toContain('page=2');
  });
});

describe('Ficha del tercero: saldo', () => {
  it('pestaña «Saldo»: saldo por cuenta con los totales del servidor; la pestaña va en la URL', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await ledgerTable();
    const tabs = screen.getByRole('tablist', { name: 'Informes del tercero' });
    expect(within(tabs).getByRole('tab', { name: 'Mayor' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    await user.click(within(tabs).getByRole('tab', { name: 'Saldo' }));
    const table = await screen.findByRole('table', {
      name: 'Saldo de «Construcciones Malabo SA» por cuenta del 01/01/2026 al 09/12/2026',
    });
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((h) => h.textContent),
    ).toEqual([
      'Cuenta',
      'Saldo inicial deudor',
      'Saldo inicial acreedor',
      'Debe del periodo',
      'Haber del periodo',
      'Saldo final deudor',
      'Saldo final acreedor',
    ]);
    const rows = rowTexts(table);
    expect(rows[0]).toEqual([
      '411Clientes',
      '1.000.000',
      '',
      '1.837.500',
      '1.837.500',
      '1.000.000',
      '',
    ]);
    expect(rows[1]).toEqual(['4111Clientes, cobros', '', '', '', '837.500', '', '837.500']);
    const total = within(table).getByRole('rowheader', { name: 'Total del tercero' });
    expect(
      within(defined(total.closest('tr')))
        .getAllByRole('cell')
        .map((c) => c.textContent),
    ).toEqual(['1.000.000', '0', '1.837.500', '2.675.000', '1.000.000', '837.500']);
    const call = defined(reportCalls(requests, 'party-balance')[0]);
    expect(call.url).toBe(
      '/api/accounting/reports/party-balance/?date_from=2026-01-01&date_to=2026-12-09&is_customer=true&is_supplier=false&page=1&page_size=500',
    );
    expect(call.host).toBe('alfa.localhost:5173');
    expect(within(tabs).getByRole('tab', { name: 'Saldo' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });

  it('se abre directamente con ?tab=balance y las flechas cambian de pestaña', async () => {
    setup(fakeFor(), '/parties/1?tab=balance');
    const user = userEvent.setup();
    await screen.findByRole('table', { name: /^Saldo de «/ });
    const tab = screen.getByRole('tab', { name: 'Saldo' });
    tab.focus();
    await user.keyboard('{ArrowLeft}');
    expect(screen.getByRole('tab', { name: 'Mayor' })).toHaveFocus();
    expect(await ledgerTable()).toBeInTheDocument();
  });

  it('tercero sin saldo ni movimientos en el periodo: mensaje con el periodo', async () => {
    setup(fakeFor(), '/parties/2?tab=balance');
    expect(
      await screen.findByText(
        'Este tercero no tiene saldo ni movimientos entre el 01/01/2026 y el 09/12/2026.',
      ),
    ).toBeInTheDocument();
  });
});

describe('Ficha del tercero: edición y activación', () => {
  it('editar: solo se envía lo que cambia y la ficha se actualiza', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await heading('Construcciones Malabo SA');
    await user.click(screen.getByRole('button', { name: 'Editar datos' }));
    const dialog = within(
      screen.getByRole('dialog', { name: 'Editar el tercero «Construcciones Malabo SA»' }),
    );
    expect(dialog.getByLabelText('NIF')).toHaveValue('GQ123456');
    expect(dialog.getByLabelText('Dirección')).toHaveValue('Calle de la Independencia 4');
    await user.clear(dialog.getByLabelText('Ciudad'));
    await user.type(dialog.getByLabelText('Ciudad'), 'Bata');
    await user.clear(dialog.getByLabelText('Plazo de pago (días)'));
    await user.click(dialog.getByRole('button', { name: 'Guardar cambios' }));
    expect(
      await screen.findByText('Tercero «Construcciones Malabo SA» guardado.'),
    ).toBeInTheDocument();
    const post = defined(requests.find((r) => r.url === '/api/parties/1/edit/'));
    expect(JSON.parse(post.body ?? '{}')).toEqual({ city: 'Bata', payment_term_days: null });
    const data = screen.getByRole('region', { name: 'Datos del tercero' });
    expect(
      within(data).getByText('Ciudad', { selector: 'dt' }).nextElementSibling?.textContent,
    ).toBe('Bata');
  });

  it('editar sin cambios: lo dice y no envía nada', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await heading('Construcciones Malabo SA');
    await user.click(screen.getByRole('button', { name: 'Editar datos' }));
    const dialog = within(screen.getByRole('dialog'));
    await user.click(dialog.getByRole('button', { name: 'Guardar cambios' }));
    expect(dialog.getByText('No has cambiado nada.')).toBeInTheDocument();
    expect(requests.some((r) => r.url.endsWith('/edit/'))).toBe(false);
  });

  it('editar con un NIF de otro tercero: el error del servidor bajo el campo NIF', async () => {
    setup(fakeFor());
    const user = userEvent.setup();
    await heading('Construcciones Malabo SA');
    await user.click(screen.getByRole('button', { name: 'Editar datos' }));
    const dialog = within(screen.getByRole('dialog'));
    await user.clear(dialog.getByLabelText('NIF'));
    await user.type(dialog.getByLabelText('NIF'), 'gq654321');
    await user.click(dialog.getByRole('button', { name: 'Guardar cambios' }));
    const taxId = dialog.getByLabelText('NIF');
    await waitFor(() =>
      expect(taxId).toHaveAccessibleDescription(/Ya existe un tercero con el NIF GQ654321\./),
    );
    expect(taxId).toHaveValue('gq654321');
  });

  it('desactivar con saldo: confirmación, motivo del servidor y sigue activo', async () => {
    const fake = fakeFor();
    setup(fake);
    const user = userEvent.setup();
    await heading('Construcciones Malabo SA');
    await user.click(screen.getByRole('button', { name: 'Desactivar tercero' }));
    const dialog = within(
      screen.getByRole('dialog', { name: 'Desactivar el tercero «Construcciones Malabo SA»' }),
    );
    expect(dialog.getByText(/Solo se puede desactivar si su saldo es cero/)).toBeInTheDocument();
    await user.click(dialog.getByRole('button', { name: 'Desactivar tercero' }));
    expect(await dialog.findByRole('alert')).toHaveTextContent(
      'tiene saldo en la cuenta 411 (1000000): no se puede desactivar hasta saldarlo.',
    );
    expect(fake.parties.get('1')?.[0]?.is_active).toBe(true);
  });

  it('desactivar sin saldo y volver a activar', async () => {
    setup(fakeFor(), '/parties/2');
    const user = userEvent.setup();
    await heading('Distribuciones Bata SL');
    await user.click(screen.getByRole('button', { name: 'Desactivar tercero' }));
    await user.click(
      within(screen.getByRole('dialog')).getByRole('button', { name: 'Desactivar tercero' }),
    );
    expect(
      await screen.findByText('Tercero «Distribuciones Bata SL» desactivado.'),
    ).toBeInTheDocument();
    const data = screen.getByRole('region', { name: 'Datos del tercero' });
    expect(within(data).getByText('Desactivado')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Activar tercero' }));
    await user.click(
      within(screen.getByRole('dialog')).getByRole('button', { name: 'Activar tercero' }),
    );
    expect(
      await screen.findByText('Tercero «Distribuciones Bata SL» activado.'),
    ).toBeInTheDocument();
  });

  it('contador: edita y desactiva, con los datos de contacto en el formulario', async () => {
    setup(fakeFor(), '/parties/1', '3');
    const user = userEvent.setup();
    await heading('Construcciones Malabo SA');
    expect(screen.getByRole('button', { name: 'Desactivar tercero' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Editar datos' }));
    expect(within(screen.getByRole('dialog')).getByLabelText('Email')).toHaveValue(
      'compras@comalsa.gq',
    );
  });
});

describe('Ficha del tercero: empresa y errores', () => {
  it('un tercero de otra empresa (id de Alfa en la dirección de Beta) no se encuentra', async () => {
    const { services } = setup(fakeFor(), '/parties/1', '2');
    expect(await screen.findByText('No se ha podido cargar el tercero.')).toBeInTheDocument();
    expect(screen.queryByText('Construcciones Malabo SA')).not.toBeInTheDocument();
    const cache = services.queryClient.getQueryCache().getAll();
    expect(JSON.stringify(cache.map((query) => query.state.data))).not.toContain('Malabo');
  });

  it('429 al actualizar la ficha y el mayor: los datos siguen a la vista, con aviso', async () => {
    const fake = fakeFor();
    const routes = fake.routes();
    let limited = false;
    const limit = (route: string) => (request: RecordedRequest) =>
      limited
        ? json({ detail: 'Petición limitada.' }, 429, { 'Retry-After': '30' })
        : defined(routes[route])(request);
    const { services } = setup(fake, '/parties/1', '1', {
      '/parties/*/': limit('/parties/*/'),
      '/accounting/reports/party-ledger/': limit('/accounting/reports/party-ledger/'),
    });
    const table = await ledgerTable();
    limited = true;
    await act(() => services.queryClient.invalidateQueries());
    await waitFor(() =>
      expect(screen.getAllByText(/Espera 30 segundos antes de reintentar/)).toHaveLength(2),
    );
    expect(
      screen.getByRole('heading', { level: 1, name: 'Construcciones Malabo SA' }),
    ).toBeInTheDocument();
    expect(rowTexts(table)[1]?.[6]).toBe('1.837.500');
  });

  it('error del mayor sin datos: título y «Reintentar»; los datos del tercero siguen', async () => {
    setup(fakeFor(), '/parties/1', '1', {
      '/accounting/reports/party-ledger/': () =>
        json({ detail: 'El informe tarda demasiado: reduce el periodo.' }, 503, {
          'Retry-After': '60',
        }),
    });
    expect(
      await screen.findByText('No se ha podido cargar el mayor del tercero.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Datos del tercero' })).toBeInTheDocument();
  });
});

describe('Ficha del tercero en francés', () => {
  it('ninguna clave sin traducir ni texto en español: datos, grand-livre, solde y edición', async () => {
    await i18n.changeLanguage('fr');
    setup(fakeFor());
    const user = userEvent.setup();
    const table = await screen.findByRole('table', { name: /^Grand-livre de « / });
    expect(within(table).getByRole('columnheader', { name: 'Débit' })).toBeInTheDocument();
    expect(within(table).getByRole('columnheader', { name: 'Crédit' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Grand-livre' })).toBeInTheDocument();
    assertFrench('ficha y grand-livre');
    await user.click(screen.getByRole('tab', { name: 'Solde' }));
    await screen.findByRole('table', { name: /^Solde de « / });
    assertFrench('solde');
    await user.click(screen.getByRole('button', { name: 'Modifier les données' }));
    assertFrench('edición');
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Annuler' }));
    await user.click(screen.getByRole('button', { name: 'Désactiver le tiers' }));
    assertFrench('desactivar');
  });
});
