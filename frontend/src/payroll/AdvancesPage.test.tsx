import { screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { json, meFor } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

const row = {
  id: 1,
  employee_id: 3,
  name: 'Empleado de prueba',
  code: 'EM-3',
  amount: '90000',
  paid: '0',
  remaining: '90000',
  status: 'open',
  date: '2025-01-01',
  last_date: '2025-01-01',
  version: 0,
  note: '',
  author: 'admin@example.com',
  created_at: '2025-01-01T10:00:00Z',
};
const page = { count: 0, results: [], next: null, previous: null };
const routes = { '/auth/refresh/': () => json({ access: 'R1' }), '/me/': () => json(meFor('1')) };

it('selecciona al empleado y registra un anticipo con clave de reintento', async () => {
  const user = userEvent.setup();
  let payload: unknown;
  renderApp(
    {
      ...routes,
      '/payroll/employees/lookup/': () => json({ ...page, count: 1, results: [row] }),
      '/payroll/advances/': (req) => {
        if (req.method === 'POST') {
          payload = JSON.parse(req.body ?? 'null');
          return json(row, 201);
        }
        return json(payload ? { ...page, count: 1, results: [row] } : page);
      },
    },
    '/payroll/advances',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: 'Nuevo anticipo' }));
  const dialog = within(screen.getByRole('dialog'));
  await user.click(dialog.getByRole('combobox', { name: 'Empleado' }));
  await user.click(await dialog.findByRole('option', { name: /Empleado de prueba/ }));
  await user.type(dialog.getByLabelText('Importe (XAF)'), '90000');
  await user.click(dialog.getByRole('button', { name: 'Guardar anticipo' }));
  expect(await screen.findByRole('button', { name: row.name })).toBeVisible();
  expect(payload).toMatchObject({
    employee_id: 3,
    amount: '90000',
  });
  expect(payload).toHaveProperty('request_key', expect.stringMatching(/^[a-f0-9]{32}$/));
});

it('limita la devolución al pendiente y muestra el saldo resultante', async () => {
  const user = userEvent.setup();
  const result = { ...row, paid: '30000', remaining: '60000', version: 1 };
  let payload: unknown;
  renderApp(
    {
      ...routes,
      '/payroll/advances/': () => json({ ...page, count: 1, results: [payload ? result : row] }),
      '/payroll/advances/1/history/': () => json({ ...page, advance: row }),
      '/payroll/advances/1/move/': (req) => {
        payload = JSON.parse(req.body ?? 'null');
        return json(result);
      },
    },
    '/payroll/advances',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: row.name }));
  const repay = await screen.findByRole('button', { name: 'Registrar devolución' });
  await waitFor(() => expect(repay).toBeEnabled());
  await user.click(repay);
  const amount = screen.getByLabelText('Importe (XAF)');
  const confirm = screen.getByRole('button', { name: 'Confirmar devolución' });
  await user.type(amount, '90001');
  expect(confirm).toBeDisabled();
  await user.clear(amount);
  await user.type(amount, '30000');
  expect(screen.getByText(/Saldo pendiente tras el movimiento · 60.000/)).toBeVisible();
  await user.click(confirm);
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(payload).toMatchObject({ version: 0, amount: '30000', kind: 'repay' });
  expect(screen.getByText('60.000')).toBeVisible();
});

it('separa préstamos de anticipos y calcula el último descuento', async () => {
  const user = userEvent.setup();
  let payload: unknown;
  const loan = {
    ...row,
    amount: '100000',
    remaining: '100000',
    manual: '0',
    installment: '40000',
    first_month: '2025-02-01',
  };
  renderApp(
    {
      ...routes,
      '/payroll/advances/': () => json(page),
      '/payroll/employees/lookup/': () => json({ ...page, count: 1, results: [row] }),
      '/payroll/loans/': (req) => {
        if (req.method === 'POST') {
          payload = JSON.parse(req.body ?? 'null');
          return json(loan, 201);
        }
        return json(payload ? { ...page, count: 1, results: [loan] } : page);
      },
    },
    '/payroll/advances',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: 'Préstamos' }));
  await user.click(await screen.findByRole('button', { name: 'Nuevo préstamo' }));
  const dialog = within(screen.getByRole('dialog'));
  await user.click(dialog.getByRole('combobox', { name: 'Empleado' }));
  await user.click(await dialog.findByRole('option', { name: /Empleado de prueba/ }));
  await user.type(dialog.getByLabelText('Importe (XAF)'), '100000');
  await user.type(dialog.getByLabelText('Cuota mensual (XAF)'), '40000');
  expect(dialog.getByText('3')).toBeVisible();
  expect(dialog.getByText(/20.000/)).toBeVisible();
  await user.click(dialog.getByRole('button', { name: 'Guardar préstamo' }));
  await waitFor(() =>
    expect(payload).toMatchObject({
      employee_id: 3,
      amount: '100000',
      installment: '40000',
    }),
  );
  expect(payload).toHaveProperty('first_month', expect.stringMatching(/-01$/));
  expect(await screen.findByRole('button', { name: row.name })).toBeVisible();
});
