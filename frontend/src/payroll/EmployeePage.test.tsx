import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { json, meFor } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

const employee = {
  employee_id: 3,
  version: 8,
  name: 'Elisa Ejemplo',
  code: 'EM-001',
  department: 'Compras',
  position: 'Analista',
  schedule: 'day',
  base_salary: '850000',
  effective_from: '2024-01-01',
  contract_status: 'active',
  event: 'register',
  contract_start: '2024-01-01',
  contract_end: null,
  inactive_from: null,
  exit_reason: '',
};
const blank = {
  version: 0,
  payment_method: '',
  bank: '',
  account_holder: '',
  account_number: '',
  id_document: '',
  tax_id: '',
  inseso_number: '',
  updated_by: null,
  updated_at: null,
};
const filled = {
  ...blank,
  version: 5,
  payment_method: 'transfer',
  bank: 'Banco Ficticio',
  account_holder: 'Elisa Ejemplo',
  account_number: '0001 0002',
  tax_id: 'NIF-1',
  updated_by: 'jefe@example.com',
  updated_at: '2026-12-01T09:00:00Z',
};
const cv = {
  id: '7',
  kind: 'cv',
  filename: 'cv.pdf',
  size: 5,
  content_type: 'application/pdf',
  created_at: '2026-12-01T09:00:00Z',
};
const history = { count: 1, next: null, previous: null, results: [employee] };

type Handler = Parameters<typeof renderApp>[0];

function open(
  record: object,
  extra: Handler = {},
  path = '/payroll/employees/3',
  id: '1' | '3' = '1',
) {
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor(id)),
      '/payroll/employees/3/': () => json({ ...employee, ...record }),
      '/payroll/employees/3/history/': () => json(history),
      '/payroll/employees/3/vacations/': () =>
        json({ balance: 12, version: 1, count: 0, results: [], next: null, previous: null }),
      ...extra,
    },
    path,
    { company: id },
  );
  return userEvent.setup();
}
const card = (name: string) => within(screen.getByRole('region', { name }));

it('reúne contrato, pago, identificación, documentos e historial', async () => {
  open({ profile: filled, documents: [cv] });
  expect(await screen.findByRole('heading', { level: 1, name: 'Elisa Ejemplo' })).toBeVisible();
  const contract = card('Contrato y salario');
  expect(contract.getByText('Activo')).toBeVisible();
  expect(contract.getByText(/850[.\s]000/)).toBeVisible();
  expect(contract.getByText('Indefinido')).toBeVisible();
  expect(await contract.findByText('12 días disponibles')).toBeVisible();
  const payment = card('Datos de pago');
  for (const text of ['Transferencia', 'Banco Ficticio', '0001 0002'])
    expect(payment.getByText(text)).toBeVisible();
  const identification = card('Identificación');
  expect(identification.getByText('NIF-1')).toBeVisible();
  expect(identification.getAllByText('Sin indicar')).toHaveLength(2);
  expect(screen.getByText(/último cambio de jefe@example.com/)).toBeVisible();
  expect(card('Documentos').getByText('cv.pdf')).toBeVisible();
  expect(await card('Historial de cambios').findByText(/Elisa Ejemplo · Analista/)).toBeVisible();
  expect(screen.getByRole('link', { name: 'Volver a empleados' })).toHaveAttribute(
    'href',
    '/payroll/employees',
  );
});

it('guarda el pago con su versión y sin tocar la identificación', async () => {
  let body: unknown;
  let profile: object = { ...blank, version: 4, updated_by: 'a@example.com', tax_id: 'NIF-1' };
  profile = { ...profile, updated_at: '2026-12-01T09:00:00Z' };
  const user = open(
    {},
    {
      '/payroll/employees/3/': () => json({ ...employee, profile, documents: [] }),
      '/payroll/employees/3/profile/': (request) => {
        body = JSON.parse(request.body ?? 'null');
        profile = filled;
        return json(filled);
      },
    },
  );
  await user.click(await screen.findByRole('button', { name: 'Editar los datos de pago' }));
  const dialog = within(screen.getByRole('dialog'));
  const save = dialog.getByRole('button', { name: 'Guardar cambios' });
  expect(save).toBeDisabled();
  await user.selectOptions(dialog.getByLabelText('Forma de pago habitual'), 'transfer');
  // Por transferencia hacen falta el banco y la cuenta.
  expect(save).toBeDisabled();
  await user.type(dialog.getByLabelText(/^Banco/), ' Banco Ficticio ');
  await user.type(dialog.getByLabelText(/^Número de cuenta/), '0001 0002');
  await user.click(save);
  expect(await screen.findByText('Datos guardados.')).toBeVisible();
  expect(body).toEqual({
    version: 4,
    payment_method: 'transfer',
    bank: 'Banco Ficticio',
    account_holder: '',
    account_number: '0001 0002',
    id_document: '',
    tax_id: 'NIF-1',
    inseso_number: '',
  });
  expect(await card('Datos de pago').findByText('0001 0002')).toBeVisible();
});

it('avisa si otra persona cambió los datos', async () => {
  const user = open(
    { profile: filled, documents: [] },
    {
      '/payroll/employees/3/profile/': () =>
        json({ detail: 'x', code: 'version_conflict', current_version: 6 }, 409),
    },
  );
  await user.click(await screen.findByRole('button', { name: 'Editar la identificación' }));
  const dialog = within(screen.getByRole('dialog'));
  await user.type(dialog.getByLabelText('Documento de identidad'), 'DIP-1');
  await user.click(dialog.getByRole('button', { name: 'Guardar cambios' }));
  expect(await dialog.findByText(/La ficha cambió/)).toBeVisible();
  expect(dialog.getByRole('button', { name: 'Guardar cambios' })).toBeDisabled();
});

it('adjunta un documento con su clase y lo retira tras confirmarlo', async () => {
  let documents: object[] = [];
  let sent: unknown;
  let removed = false;
  const user = open(
    {},
    {
      '/payroll/employees/3/': () => json({ ...employee, profile: blank, documents }),
      '/payroll/employees/3/documents/': (request) => {
        sent = (request as { form?: FormData }).form?.get('kind') ?? 'enviado';
        documents = [{ ...cv, kind: 'contract' }];
        return json(documents[0], 201);
      },
      '/payroll/employees/3/documents/7/': () => {
        removed = true;
        documents = [];
        return new Response(null, { status: 204 });
      },
    },
  );
  const file = new File(['%PDF-'], 'cv.pdf', { type: 'application/pdf' });
  await screen.findByRole('region', { name: 'Documentos' });
  const section = card('Documentos');
  expect(section.getByText('Aún no hay documentos.')).toBeVisible();
  await user.upload(
    section.getByLabelText('Adjuntar contrato firmado', { selector: 'input' }),
    file,
  );
  expect(await section.findByText(/Contrato firmado ·/)).toBeVisible();
  expect(sent).toBeTruthy();
  await user.click(section.getByRole('button', { name: 'Quitar cv.pdf' }));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText(/copia privada para auditoría/)).toBeVisible();
  expect(removed).toBe(false);
  await user.click(dialog.getByRole('button', { name: 'Quitar' }));
  expect(await screen.findByText('Documento retirado de la ficha.')).toBeVisible();
  expect(section.queryByText('cv.pdf')).toBeNull();
});

it('ajusta el saldo de vacaciones desde la ficha con motivo y versión', async () => {
  let payload: unknown;
  const user = open(
    { profile: blank, documents: [] },
    {
      '/payroll/employees/3/vacations/': () =>
        json({
          balance: payload ? 20 : 0,
          version: payload ? 1 : 0,
          count: 0,
          results: [],
          next: null,
          previous: null,
        }),
      '/payroll/employees/3/vacations/adjust/': (request) => {
        payload = JSON.parse(request.body ?? 'null');
        return json({ version: 1, balance: 20 });
      },
    },
  );
  await user.click(await screen.findByRole('button', { name: 'Vacaciones' }));
  const dialog = within(screen.getByRole('dialog'));
  await user.type(await dialog.findByLabelText('Ajuste de días'), '20');
  const button = dialog.getByRole('button', { name: 'Guardar ajuste' });
  expect(button).toBeDisabled();
  await user.type(dialog.getByLabelText('Motivo'), 'Inicial');
  await user.click(button);
  expect(await dialog.findByText('Días disponibles · 20')).toBeVisible();
  expect(payload).toEqual({ version: 0, days: 20, reason: 'Inicial' });
  await user.click(dialog.getByRole('button', { name: 'Cerrar' }));
  expect(await screen.findByText('20 días disponibles')).toBeVisible();
});

it('una dirección imposible no se pide al servidor', async () => {
  open({}, {}, '/payroll/employees/abc');
  expect(await screen.findByText('No se ha podido cargar la ficha del empleado.')).toBeVisible();
});

it('quien no gestiona nóminas no entra en la ficha', async () => {
  let asked = false;
  open(
    {},
    {
      '/payroll/employees/3/': () => {
        asked = true;
        return json({}, 403);
      },
    },
    '/payroll/employees/3',
    '3',
  );
  await screen.findByRole('navigation', { name: /principal/i });
  await waitFor(() => expect(screen.queryByText('Datos de pago')).toBeNull());
  expect(asked).toBe(false);
});
