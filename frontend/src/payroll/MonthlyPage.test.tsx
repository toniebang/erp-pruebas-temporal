import { fields } from '../api/monthly';
import { screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { json, meFor } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

const totals = { gross: '750000', deductions: '0', net: '750000' };
const row = {
  id: 1,
  changes: [],
  manual_by: null,
  reviewed_by: null,
  paid: '0',
  payment_version: 0,
  reviewed: false,
  inputs: { salary: '750000' },
  source: {
    name: 'Persona ficticia',
    code: 'EM1',
    base: '750000',
    start: '2025-01-01',
    end: '',
    registered: false,
    day_overtime: '0',
    night_overtime: '0',
    absence: '0',
    late: '0',
    bonus: '0',
    deduction: '0',
  },
  ...totals,
};
it('RR. HH. prepara una nómina en efectivo sin permisos de administración ni contabilidad', async () => {
  const user = userEvent.setup();
  let payload: unknown;
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json({ ...meFor('1'), role: 'hr' }),
      '/payroll/monthly/': () =>
        json({
          count: 1,
          employees: 1,
          paid: '0',
          results: [row],
          next: null,
          previous: null,
          approved: false,
          reviewed: 0,
          own_reviews: 0,
          version: 1,
          totals,
        }),
      '/payroll/monthly/1/review/': (req) => {
        payload = JSON.parse(req.body ?? 'null');
        return json(row);
      },
    },
    '/payroll/monthly',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: row.source.name }));
  expect(screen.queryByRole('link', { name: 'Plan de cuentas' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Delegar RR. HH.' })).not.toBeInTheDocument();
  const dialog = within(screen.getByRole('dialog'));
  const save = dialog.getByRole('button', { name: 'Guardar revisión' });
  expect(save).toBeDisabled();
  await user.click(dialog.getByRole('button', { name: 'Efectivo' }));
  await user.click(save);
  await waitFor(() => expect(payload).toMatchObject({ method: 'cash', tax: '0' }));
  expect(payload).not.toHaveProperty('salary');
});

it('registra el saldo sin poder editarlo y separa los lotes por método', async () => {
  const user = userEvent.setup();
  let payload: unknown;
  const inputs = {
    ...Object.fromEntries(fields.map((k) => [k, '0'])),
    salary: '750000',
    method: 'cash',
  };
  const results = [
    { ...row, inputs, reviewed: true },
    {
      ...row,
      id: 2,
      source: { ...row.source, name: 'Otro empleado', code: 'EM2' },
      inputs: { ...inputs, method: 'transfer' },
      reviewed: true,
    },
  ];
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/monthly/': () =>
        json({
          count: 2,
          employees: 2,
          results,
          next: null,
          previous: null,
          approved: true,
          reviewed: 2,
          own_reviews: 0,
          version: 2,
          totals,
          paid: '0',
        }),
      '/payroll/monthly/pay/': (req) => {
        payload = JSON.parse(req.body ?? 'null');
        return json({ count: 1 });
      },
    },
    '/payroll/monthly',
    { company: '1' },
  );
  await user.click(await screen.findByRole('checkbox', { name: 'Seleccionar Persona ficticia' }));
  expect(screen.getByRole('checkbox', { name: 'Seleccionar Otro empleado' })).toBeDisabled();
  await user.click(screen.getByRole('button', { name: /Registrar lote/ }));
  const dialog = within(screen.getByRole('dialog'));
  await user.type(dialog.getByLabelText('N.º de comprobante de caja'), 'Caja-1');
  // El importe solo se revisa: los únicos campos son la fecha y la referencia.
  expect(dialog.getByText('EM1')).toBeVisible();
  expect(dialog.getAllByRole('textbox')).toHaveLength(2);
  await user.click(dialog.getByRole('button', { name: 'Registrar pago' }));
  await waitFor(() =>
    expect(payload).toMatchObject({
      reference: 'Caja-1',
      method: 'cash',
      lines: [{ id: 1, version: 0, amount: '750000' }],
    }),
  );
  expect(payload).not.toHaveProperty('code');
  expect(await screen.findByText('Pago registrado')).toBeVisible();
});

it('avisa al pagar por transferencia si la cuenta cambió tras aprobar (D-281)', async () => {
  const user = userEvent.setup();
  const inputs = Object.fromEntries(fields.map((k) => [k, '0']));
  const account = {
    field: 'account',
    before: 'Banco A · 1',
    after: 'Banco A · 9',
    author: 'rrhh@ejemplo.test',
    at: '2026-07-20T10:00:00Z',
  };
  const slip = (id: number, name: string, method: string) => ({
    ...row,
    id,
    source: { ...row.source, name, code: `EM${id}` },
    inputs: { ...inputs, salary: '750000', method },
    reviewed: true,
    changes: [account],
  });
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/monthly/': () =>
        json({
          count: 2,
          employees: 2,
          results: [slip(1, 'Por transferencia', 'transfer'), slip(2, 'En efectivo', 'cash')],
          next: null,
          previous: null,
          approved: true,
          reviewed: 2,
          own_reviews: 0,
          version: 2,
          totals,
          paid: '0',
        }),
    },
    '/payroll/monthly',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: /pago · Por transferencia/ }));
  let dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText(/La cuenta de Por transferencia cambió/)).toBeVisible();
  expect(dialog.getByText(/Banco A · 1 → Banco A · 9 · rrhh@ejemplo\.test/)).toBeVisible();
  await user.type(dialog.getByLabelText('Referencia bancaria'), 'TR-1');
  // Salir con la referencia escrita pregunta antes de perderla.
  await user.click(dialog.getByRole('button', { name: 'Cancelar' }));
  await user.click(screen.getByRole('button', { name: 'Salir sin guardar' }));
  await user.click(screen.getByRole('button', { name: /pago · En efectivo/ }));
  dialog = within(screen.getByRole('dialog'));
  expect(dialog.queryByText(/cambió después/)).not.toBeInTheDocument();
});

it('sin la verificación en dos pasos, lleva a activarla y sigue con la aprobación (D-299)', async () => {
  const user = userEvent.setup();
  const inputs = Object.fromEntries(fields.map((k) => [k, '0']));
  let enabled = false;
  const summary = () => ({ enabled, required: true, deadline: null, setup_required: false });
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json({ ...meFor('1'), two_factor: summary() }),
      '/auth/2fa/': () => json({ ...summary(), recovery_codes_left: 0, trusted_devices: 0 }),
      '/auth/2fa/setup/': () =>
        json({
          secret: 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP',
          uri: 'otpauth://totp/x',
          qr: Array.from({ length: 21 }, () => '10'.repeat(10) + '1'),
        }),
      '/auth/2fa/confirm/': () => {
        enabled = true;
        return json({ recovery_codes: ['AAAA-BBBB-CCCC-DDDD'] });
      },
      '/payroll/monthly/': () =>
        json({
          count: 1,
          employees: 1,
          results: [{ ...row, inputs: { ...inputs, method: 'cash' }, reviewed: true }],
          next: null,
          previous: null,
          approved: false,
          reviewed: 1,
          own_reviews: 0,
          version: 1,
          totals,
          paid: '0',
        }),
    },
    '/payroll/monthly',
    { company: '1' },
  );
  const open = await screen.findByRole('button', { name: 'Aprobar mes' });
  await waitFor(() => expect(open).toBeEnabled());
  await user.click(open);
  let dialog = within(screen.getByRole('dialog'));
  expect(dialog.queryByText('La aprobación no se puede deshacer.')).not.toBeInTheDocument();
  await user.click(dialog.getByRole('button', { name: 'Empezar' }));
  dialog = within(screen.getByRole('dialog'));
  await user.type(dialog.getByLabelText('Tu contraseña'), 'secreta');
  await user.click(dialog.getByRole('button', { name: 'Continuar' }));
  await user.type(await dialog.findByLabelText('Código de 6 cifras'), '123456');
  await user.click(dialog.getByRole('button', { name: 'Activar' }));
  expect(await dialog.findByText('AAAA-BBBB-CCCC-DDDD')).toBeVisible();
  await user.click(dialog.getByRole('button', { name: 'Ya los he guardado' }));
  expect(await screen.findByText('La aprobación no se puede deshacer.')).toBeVisible();
});

it('«Pagar a todos» paga de una vez los saldos pendientes del mes', async () => {
  const user = userEvent.setup();
  const sent: Record<string, unknown>[] = [];
  let months: (string | null)[] = [];
  const inputs = { ...Object.fromEntries(fields.map((k) => [k, '0'])), method: 'cash' };
  const change = {
    field: 'account',
    before: 'Banco A · 1',
    after: 'Banco A · 9',
    author: 'rrhh@ejemplo.test',
    at: '2026-07-20T10:00:00Z',
  };
  const pending = [
    { id: 1, name: 'Ana', code: 'EM1', method: 'cash', due: '100000', changes: [change] },
    { id: 2, name: 'Bea', code: 'EM2', method: 'transfer', due: '250000', changes: [change] },
    { id: 3, name: 'Caro', code: 'EM3', method: 'transfer', due: '50000', changes: [] },
  ];
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/monthly/': () =>
        json({
          ...page({ ...row, inputs, reviewed: true }),
          reviewed: 1,
          approved: true,
          paid: '0',
        }),
      '/payroll/monthly/pending/': (req) => {
        months = [...months, new URL(req.url, 'http://x').searchParams.get('month')];
        return json({ count: 3, total: '400000', fingerprint: 'f1', results: pending });
      },
      '/payroll/monthly/pay-all/': (req) => {
        sent.push(JSON.parse(req.body ?? 'null') as Record<string, unknown>);
        // La primera vez, alguien ha pagado mientras tanto: no se paga nada y se dice.
        return sent.length === 1
          ? json({ detail: 'Los pendientes han cambiado.', code: 'version_conflict' }, 409)
          : json({ count: 3 });
      },
    },
    '/payroll/monthly',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: 'Pagar a todos' }));
  const dialog = within(screen.getByRole('dialog'));
  expect(await dialog.findByText('3 empleados pendientes')).toBeVisible();
  for (const { name } of pending) expect(dialog.getByText(name)).toBeVisible();
  // Solo se avisa del cambio de cuenta de quien cobra por transferencia (D-281).
  expect(dialog.getByText(/La cuenta de Bea cambió/)).toBeVisible();
  expect(dialog.queryByText(/La cuenta de Ana cambió/)).toBeNull();
  // Fecha y una referencia por forma de pago; ningún importe editable.
  expect(dialog.getAllByRole('textbox')).toHaveLength(3);
  const save = dialog.getByRole('button', { name: 'Registrar pagos' });
  await user.type(dialog.getByLabelText('Referencia bancaria'), 'TR-1');
  expect(save).toBeDisabled();
  await user.type(dialog.getByLabelText('N.º de comprobante de caja'), 'CAJA-1');
  await user.click(save);
  expect(await dialog.findByRole('alert')).toBeVisible();
  // Se vuelve a pedir quién queda antes de poder repetir.
  await waitFor(() => expect(months.length).toBeGreaterThan(1));
  await waitFor(() => expect(save).toBeEnabled());
  await user.click(save);
  expect(await screen.findByText('Pago registrado')).toBeVisible();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(new Set(months).size).toBe(1);
  expect(sent[1]).toMatchObject({
    month: months[0],
    references: { cash: 'CAJA-1', transfer: 'TR-1' },
    count: 3,
    total: '400000',
    fingerprint: 'f1',
  });
});

it.each(['admin', 'hr'])('historial y permisos de reversión para %s', async (role) => {
  const user = userEvent.setup();
  const inputs = {
    ...Object.fromEntries(fields.map((k) => [k, '0'])),
    salary: '750000',
    method: 'cash',
  };
  const item = {
    id: 8,
    amount: '750000',
    month: '2026-06-01',
    date: '2026-06-30',
    reference: 'CAJA-44',
    author: 'admin@example.com',
    method: 'cash',
  };
  let reversal: null | { reason: string; author: string; created_at: string } = null;
  let calls = 0;
  const page = { count: 1, employees: 1, next: null, previous: null };
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json({ ...meFor('1'), role }),
      '/payroll/monthly/': () => {
        const paid = reversal ? '0' : '750000';
        return json({
          ...page,
          approved: true,
          reviewed: 1,
          own_reviews: 0,
          version: 1,
          totals,
          paid,
          results: [{ ...row, inputs, paid, reviewed: true, payment_version: reversal ? 9 : 8 }],
        });
      },
      '/payroll/monthly/1/payments/': () => json({ ...page, results: [{ ...item, reversal }] }),
      '/payroll/monthly/8/reverse/': (req) => {
        calls++;
        const body: unknown = JSON.parse(req.body ?? 'null');
        expect(body).toEqual({ reason: 'Entrega duplicada' });
        reversal = {
          reason: 'Entrega duplicada',
          author: 'admin@example.com',
          created_at: '2026-06-30T12:00:00Z',
        };
        return json(reversal, 201);
      },
    },
    '/payroll/monthly',
    { company: '1' },
  );
  // Con todo pagado se dice en el mes; al revertir un pago, deja de decirse.
  expect((await screen.findAllByText('Mes pagado')).length).toBe(2);
  expect(screen.queryByText(/Selecciona nóminas con la misma forma/)).toBeNull();
  expect(screen.queryByRole('button', { name: 'Pagar a todos' })).toBeNull();
  await user.click(await screen.findByRole('button', { name: 'Pagado' }));
  let dialog = within(screen.getByRole('dialog'));
  await dialog.findByText(/CAJA-44/);
  const action = () => dialog.queryByRole('button', { name: /Revertir pago/ });
  if (role === 'hr') {
    expect(action()).toBeNull();
    return;
  }
  await user.click(dialog.getByRole('button', { name: /Revertir pago/ }));
  dialog = within(screen.getByRole('dialog'));
  const confirm = dialog.getByRole('button', { name: 'Confirmar reversión' });
  expect(confirm).toBeDisabled();
  await user.type(dialog.getByLabelText('Motivo de la reversión'), 'Entrega duplicada');
  await user.click(confirm);
  await screen.findByText('Reversión registrada. Se ha actualizado el saldo.');
  dialog = within(screen.getByRole('dialog'));
  expect(await dialog.findByText('Entrega duplicada')).toBeVisible();
  expect(action()).toBeNull();
  expect(calls).toBe(1);
  await user.keyboard('{Escape}');
  expect(await screen.findByRole('button', { name: 'Pendiente' })).toBeVisible();
  expect(screen.queryByText('Mes pagado')).toBeNull();
});

it('permite aplazar una cuota sin duplicar las demás deducciones', async () => {
  const user = userEvent.setup();
  let payload: unknown;
  const slip = {
    ...row,
    inputs: { salary: '750000', loan_ids: [3] },
    source: { ...row.source, loans: [{ id: 3, remaining: '100000', due: '40000' }] },
  };
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/monthly/': () =>
        json({
          count: 1,
          employees: 1,
          results: [slip],
          next: null,
          previous: null,
          approved: false,
          reviewed: 0,
          own_reviews: 0,
          version: 1,
          totals,
          paid: '0',
        }),
      '/payroll/monthly/1/review/': (req) => {
        payload = JSON.parse(req.body ?? 'null');
        return json(slip);
      },
    },
    '/payroll/monthly',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: row.source.name }));
  const dialog = within(screen.getByRole('dialog'));
  const checkbox = dialog.getByRole('checkbox', { name: /Préstamo #3/ });
  expect(checkbox).toBeChecked();
  await user.click(checkbox);
  await user.click(dialog.getByRole('button', { name: 'Efectivo' }));
  await user.click(dialog.getByRole('button', { name: 'Guardar revisión' }));
  await waitFor(() => expect(payload).toMatchObject({ loan_ids: [], other: '0' }));
});

const page = (slip: unknown) => ({
  count: 1,
  employees: 1,
  results: [slip],
  next: null,
  previous: null,
  approved: false,
  reviewed: 0,
  own_reviews: 0,
  version: 1,
  totals,
  paid: '0',
});
const computedInputs = {
  salary: '110000',
  day_rate: '2500',
  night_rate: '3000',
  social: '4950',
  fund: '550',
  employer: '0',
};

it('muestra los importes calculados sin editarlos y permite excluir horas extra (D-233, D-234)', async () => {
  const user = userEvent.setup();
  let payload: unknown;
  const slip = {
    ...row,
    inputs: computedInputs,
    source: {
      ...row.source,
      base: '300000',
      days: 11,
      period: ['2026-02-16', '2026-03-15'],
      rates: {
        day_overtime_rate: '2500',
        night_overtime_rate: '3000',
        social_rate: '4.500',
        fund_rate: '0.500',
        employer_rate: '10.000',
      },
      day_overtime: '5',
      overtime: [
        [41, 'day_overtime', '2026-02-20', '2', 7],
        [42, 'day_overtime', '2026-03-01', '3', 8],
      ],
    },
  };
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/monthly/': () => json(page(slip)),
      '/payroll/monthly/1/review/': (req) => {
        payload = JSON.parse(req.body ?? 'null');
        return json(slip);
      },
    },
    '/payroll/monthly',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: row.source.name }));
  const dialog = within(screen.getByRole('dialog'));
  expect(
    dialog.getByRole('heading', { name: new RegExp(`^Nómina de .+ ${row.source.name}$`) }),
  ).toBeVisible();
  expect(dialog.queryByLabelText(/Salario del período/)).toBeNull();
  expect(dialog.queryByLabelText(/Seguridad social/)).toBeNull();
  expect(dialog.getByText(/11\/30 días/)).toBeVisible();
  expect(dialog.getByText(/4,5 % del salario/)).toBeVisible();
  expect(dialog.getByText(/Periodo del/)).toBeVisible();
  expect(dialog.getByText(/5 h ·/)).toBeVisible();
  const first = dialog.getByRole('checkbox', { name: /20\/02\/2026/ });
  expect(first).toBeChecked();
  await user.click(first);
  expect(dialog.getByText(/3 h ·/)).toBeVisible();
  // 110.000 + 3 h × 2.500 − 4.950 − 550, y baja al escribir una deducción.
  expect(dialog.getByText(/^112.000 XAF$/)).toBeVisible();
  const other = dialog.getByLabelText('Otras deducciones');
  await user.clear(other);
  await user.type(other, '2000');
  expect(dialog.getByText(/^110.000 XAF$/)).toBeVisible();
  const cash = dialog.getByRole('button', { name: 'Efectivo' });
  expect(cash).toHaveAttribute('aria-pressed', 'false');
  await user.click(cash);
  expect(cash).toHaveAttribute('aria-pressed', 'true');
  await user.click(dialog.getByRole('button', { name: 'Guardar revisión' }));
  await waitFor(() =>
    expect(payload).toMatchObject({ method: 'cash', excluded_overtime: [41], other: '2000' }),
  );
  for (const key of Object.keys(computedInputs)) expect(payload).not.toHaveProperty(key);
});

it('avisa de los ajustes sin configurar, que cuentan 0, sin bloquear la revisión', async () => {
  const user = userEvent.setup();
  const slip = {
    ...row,
    inputs: { ...computedInputs, employer: '0', night_rate: '0' },
    source: {
      ...row.source,
      days: 30,
      rates: {
        day_overtime_rate: '2500',
        night_overtime_rate: null,
        social_rate: '4.500',
        fund_rate: '0.500',
        employer_rate: null,
      },
      night_overtime: '2',
      overtime: [[50, 'night_overtime', '2026-03-02', '2', 9]],
    },
  };
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/monthly/': () => json(page(slip)),
    },
    '/payroll/monthly',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: row.source.name }));
  const dialog = within(screen.getByRole('dialog'));
  expect(
    dialog.getByText(/Ajustes de nómina sin configurar \(Extra nocturna, Patronal\)/),
  ).toBeVisible();
  await user.click(dialog.getByRole('checkbox', { name: /02\/03\/2026/ }));
  expect(dialog.getByText(/sin configurar \(Patronal\)/)).toBeVisible();
  await user.click(dialog.getByRole('button', { name: 'Transferencia' }));
  expect(dialog.getByRole('button', { name: 'Guardar revisión' })).toBeEnabled();
});

it('muestra un recibo aprobado antes de los ajustes de nómina con sus horas guardadas', async () => {
  const user = userEvent.setup();
  const inputs = {
    ...Object.fromEntries(fields.map((k) => [k, '0'])),
    salary: '300000',
    day_rate: '2000',
    night_rate: '3001',
    social: '13500',
    method: 'cash',
  };
  const old = {
    ...row,
    reviewed: true,
    inputs,
    gross: '311502',
    deductions: '13500',
    net: '298002',
    source: { ...row.source, base: '300000', day_overtime: '3', night_overtime: '1.5' },
  };
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/monthly/': () =>
        json({ ...page(old), approved: true, reviewed: 1, totals: amountsOf(old) }),
    },
    '/payroll/monthly',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: row.source.name }));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText(/^3 h ·/)).toBeVisible();
  expect(dialog.getByText(/^1.5 h ·/)).toBeVisible();
  expect(dialog.queryByRole('checkbox')).toBeNull();
  expect(dialog.queryByText(/sin configurar/)).toBeNull();
  expect(dialog.queryByRole('button', { name: 'Guardar revisión' })).toBeNull();
  expect(dialog.getAllByText(/298.?002 XAF/).length).toBeGreaterThan(0);
});

function amountsOf(slip: { gross: string; deductions: string; net: string }) {
  return { gross: slip.gross, deductions: slip.deductions, net: slip.net };
}

it('detalla el salario por tramos cuando cambia dentro del mes', async () => {
  const user = userEvent.setup();
  const slip = {
    ...row,
    inputs: { ...computedInputs, salary: '330000' },
    source: {
      ...row.source,
      base: '360000',
      days: 30,
      segments: [
        ['300000', 15],
        ['360000', 15],
      ],
    },
  };
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/monthly/': () => json(page(slip)),
    },
    '/payroll/monthly',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: row.source.name }));
  const dialog = within(screen.getByRole('dialog'));
  expect(
    dialog.getByText(/Cambio de salario en el mes: 300.000 XAF × 15\/30 \+ 360.000 XAF × 15\/30/),
  ).toBeVisible();
});

it.each([
  [0, true],
  [1, false],
])('con %i revisiones propias, aprobar el mes habilitado: %s (D-252)', async (own, enabled) => {
  const inputs = { ...Object.fromEntries(fields.map((k) => [k, '0'])), method: 'cash' };
  const reviewed = { ...row, reviewed: true, inputs };
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/monthly/': () => json({ ...page(reviewed), reviewed: 1, own_reviews: own }),
    },
    '/payroll/monthly',
    { company: '1' },
  );
  const approve = await screen.findByRole('button', { name: 'Aprobar mes' });
  if (enabled) {
    await waitFor(() => expect(approve).toBeEnabled());
    expect(screen.queryByText(/no puedes aprobarlo/)).toBeNull();
  } else {
    expect(await screen.findByText(/Has revisado 1 nómina de este mes/)).toBeVisible();
    expect(approve).toBeDisabled();
  }
});

it('avisa a quien revisa de los cambios y los importes de otros, sin bloquear (D-252)', async () => {
  const user = userEvent.setup();
  const mark = { author: 'jefe@example.com', at: '2026-04-02T09:00:00Z' };
  const slip = {
    ...row,
    inputs: { ...computedInputs, extra: '500', method: 'cash' },
    manual_by: mark,
    changes: [
      { field: 'salary', before: '300000', after: '900000', ...mark },
      { field: 'social_rate', before: null, after: '4.500', ...mark },
    ],
  };
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json({ ...meFor('1'), role: 'hr' }),
      '/payroll/monthly/': () => json(page(slip)),
    },
    '/payroll/monthly',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: row.source.name }));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText('Cambios desde la última nómina aprobada')).toBeVisible();
  expect(
    dialog.getByText(/Salario base: 300.000 XAF → 900.000 XAF · jefe@example.com/),
  ).toBeVisible();
  expect(dialog.getByText(/Seguridad social del trabajador: sin configurar → 4,5 %/)).toBeVisible();
  expect(dialog.getByText(/revisión de jefe@example.com .*Otros ingresos 500 XAF/)).toBeVisible();
  expect(dialog.getByRole('button', { name: 'Guardar revisión' })).toBeEnabled();
});

it('propone la forma de pago de la ficha y avisa de una cuenta nueva (D-281)', async () => {
  const user = userEvent.setup();
  const mark = { author: 'jefe@example.com', at: '2026-04-02T09:00:00Z' };
  const slip = {
    ...row,
    inputs: computedInputs,
    usual_method: 'transfer',
    changes: [{ field: 'account', before: 'Banco A · 1', after: '', ...mark }],
  };
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/monthly/': () => json(page(slip)),
    },
    '/payroll/monthly',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: row.source.name }));
  const dialog = within(screen.getByRole('dialog'));
  expect(
    dialog.getByText(/Número de cuenta: Banco A · 1 → Sin indicar · jefe@example.com/),
  ).toBeVisible();
  expect(dialog.getByRole('button', { name: /Transferencia/ })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  expect(dialog.getByRole('button', { name: 'Guardar revisión' })).toBeEnabled();
  // Solo es una propuesta: cerrar sin tocar nada no pregunta por cambios sin guardar.
  await user.keyboard('{Escape}');
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

const confirmable = () => {
  const inputs = { ...Object.fromEntries(fields.map((k) => [k, '0'])), method: 'cash' };
  return { ...page({ ...row, reviewed: true, inputs }), reviewed: 1 };
};

it.each([
  ['Recalcular', 'generate', { month: expect.stringMatching(/-01$/) as string }],
  [
    'Aprobar mes',
    'approve',
    { month: expect.stringMatching(/-01$/) as string, version: 1, code: '123456' },
  ],
])('«%s» explica qué se confirma y no envía nada hasta confirmar', async (name, path, body) => {
  const user = userEvent.setup();
  const sent: unknown[] = [];
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/monthly/': () => json({ ...confirmable(), version: 1 }),
      [`/payroll/monthly/${path}/`]: (req) => {
        const data = JSON.parse(req.body ?? 'null') as { code?: string };
        if (data.code === '000000') return json({ detail: 'No', code: 'invalid_code' }, 400);
        sent.push(data);
        return json({ changed: 0 });
      },
    },
    '/payroll/monthly',
    { company: '1' },
  );
  const open = await screen.findByRole('button', { name });
  await waitFor(() => expect(open).toBeEnabled());
  await user.click(open);
  let dialog = within(screen.getByRole('dialog'));
  expect(
    dialog.getByText(
      path === 'generate' ? /vuelven a «Pendiente»/ : 'La aprobación no se puede deshacer.',
    ),
  ).toBeVisible();
  await user.click(dialog.getByRole('button', { name: 'Cancelar' }));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(sent).toEqual([]);
  await user.click(open);
  dialog = within(screen.getByRole('dialog'));
  if (path === 'approve') {
    await user.click(dialog.getByRole('button', { name }));
    expect(dialog.getByText('Escribe el código.')).toBeVisible();
    // Un código erróneo no cierra el cuadro ni aprueba (D-299).
    await user.type(dialog.getByLabelText('Código de 6 cifras'), '000000');
    await user.click(dialog.getByRole('button', { name }));
    expect(await dialog.findByText(/El código no es válido/)).toBeVisible();
    expect(sent).toEqual([]);
    await user.clear(dialog.getByLabelText('Código de 6 cifras'));
    await user.type(dialog.getByLabelText('Código de 6 cifras'), '123456');
  }
  await user.click(dialog.getByRole('button', { name }));
  await waitFor(() => expect(sent).toEqual([body]));
  expect(await screen.findByText('Cambios guardados')).toBeVisible();
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

it('las filas revisadas se distinguen de las pendientes hasta aprobar el mes (D-290, D-292)', async () => {
  const user = userEvent.setup();
  let approved = false;
  const checked = {
    ...row,
    reviewed: true,
    inputs: {
      ...Object.fromEntries(fields.map((k) => [k, '0'])),
      salary: '750000',
      method: 'cash',
    },
  };
  const mark = {
    author: 'Ana Nsue',
    email: 'ana@ejemplo.test',
    at: '2026-07-20T10:00:00Z',
    own: false,
  };
  const results = [
    { ...checked, id: 1, reviewed_by: { ...mark, own: true } },
    {
      ...checked,
      id: 3,
      source: { ...row.source, name: 'Tercera', code: 'EM3' },
      reviewed_by: mark,
    },
    { ...row, id: 2, source: { ...row.source, name: 'Otra persona', code: 'EM2' } },
  ];
  const show = () =>
    renderApp(
      {
        '/auth/refresh/': () => json({ access: 'R1' }),
        '/me/': () => json(meFor('1')),
        '/payroll/monthly/': () =>
          json({
            count: 2,
            employees: 2,
            results: approved ? results.slice(0, 2) : results,
            next: null,
            previous: null,
            approved,
            reviewed: approved ? 2 : 1,
            own_reviews: 0,
            version: 1,
            totals,
            paid: '0',
          }),
      },
      '/payroll/monthly',
      { company: '1' },
    );
  const { unmount } = show();
  expect((await screen.findByRole('row', { name: /EM1/ })).className).toMatch(/reviewedRow/);
  const pending = screen.getByRole('row', { name: /EM2/ });
  expect(pending.className).toMatch(/pendingRow/);
  expect(within(pending).queryByText(/^por /)).not.toBeInTheDocument();
  // Quién la revisó (D-292): «por ti» si es quien consulta.
  expect(screen.getByRole('row', { name: /EM1/ })).toHaveTextContent('Revisadapor ti');
  expect(screen.getByRole('row', { name: /EM3/ })).toHaveTextContent('Revisadapor Ana Nsue');
  await user.click(screen.getByRole('button', { name: 'Tercera' }));
  expect(
    within(screen.getByRole('dialog')).getByText(/^Revisada por Ana Nsue · 20\/07\/2026/),
  ).toBeVisible();
  unmount();
  approved = true;
  show();
  expect((await screen.findByRole('row', { name: /EM1/ })).className).not.toMatch(/reviewedRow/);
});

it('la primera vez calcula el mes sin pedir confirmación', async () => {
  const user = userEvent.setup();
  let sent = 0;
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/monthly/': () =>
        json({ ...page(row), count: 0, employees: 0, results: [], version: 0 }),
      '/payroll/monthly/generate/': () => {
        sent += 1;
        return json({ changed: 1 });
      },
    },
    '/payroll/monthly',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: 'Calcular mes' }));
  await waitFor(() => expect(sent).toBe(1));
  expect(screen.queryByRole('dialog')).toBeNull();
});
