import { act, fireEvent, screen, within, waitFor } from '@testing-library/react';
import i18n from '../i18n';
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
  contract_status: 'unregistered',
  event: 'conditions',
  contract_start: null,
  contract_end: null,
  inactive_from: null,
  exit_reason: '',
};
const page = {
  count: 1,
  next: null,
  previous: null,
  results: [employee],
  total_base_salary: '850000',
  departments: ['Compras', 'Ventas'],
};

it('combina filtros y alterna el orden desde los encabezados sin editar contratos en la tabla', async () => {
  let params = new URLSearchParams();
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/employees/': (request) => {
        params = new URL(request.url, 'https://example.test').searchParams;
        return json(page);
      },
    },
    '/payroll/employees',
    { company: '1' },
  );
  const user = userEvent.setup();
  const table = within(await screen.findByRole('table'));
  expect(table.getByText('Sin registrar').closest('button')).toBeNull();
  expect(table.getByRole('columnheader', { name: 'Nombre completo' })).toHaveAttribute(
    'aria-sort',
    'ascending',
  );
  await user.selectOptions(screen.getByLabelText('Departamento'), 'Compras');
  await user.selectOptions(screen.getByLabelText('Jornada'), 'day');
  const salary = table.getByRole('button', { name: 'Salario base (XAF)' });
  await user.click(salary);
  await waitFor(() => expect(params.get('ordering')).toBe('salary'));
  await user.click(salary);
  await waitFor(() => expect(params.get('ordering')).toBe('-salary'));
  expect(params.get('department')).toBe('Compras');
  expect(params.get('schedule')).toBe('day');
  expect(salary.closest('th')).toHaveAttribute('aria-sort', 'descending');
  const clearFilters = screen.getByRole('button', { name: 'Limpiar filtros' });
  expect(clearFilters).toHaveTextContent(/^$/);
  expect(clearFilters).toHaveAttribute('title', 'Limpiar filtros');
  await user.click(clearFilters);
  await waitFor(() => expect(params.has('department')).toBe(false));
  expect(params.has('schedule')).toBe(false);
  expect(params.get('ordering')).toBe('-salary');
});

it('registra un contrato indefinido y exige motivo y confirmación para la baja', async () => {
  const changes: unknown[] = [];
  const active = {
    ...employee,
    contract_status: 'active',
    contract_start: '2024-01-01',
    version: 9,
    event: 'register',
  };
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/employees/': () => json({ ...page, results: [changes.length ? active : employee] }),
      '/payroll/employees/3/history/': () => json(page),
      '/payroll/employees/3/contract/': (request) => {
        changes.push(JSON.parse(request.body ?? 'null'));
        return json(active);
      },
    },
    '/payroll/employees',
    { company: '1' },
  );
  const user = userEvent.setup();
  const open = async () => {
    await user.click(await screen.findByRole('button', { name: employee.name }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Contrato' }));
  };
  await open();
  fireEvent.change(screen.getByLabelText('Inicio del contrato'), {
    target: { value: '2024-01-01' },
  });
  await user.selectOptions(screen.getByLabelText('Modalidad'), 'permanent');
  await user.click(screen.getByRole('button', { name: 'Registrar contrato' }));
  await screen.findByText('Contrato actualizado.');
  expect(changes).toEqual([{ version: 8, operation: 'register', start: '2024-01-01', end: null }]);
  await open();
  await user.click(screen.getByRole('button', { name: 'Dar de baja' }));
  const confirm = screen.getByRole('button', { name: 'Confirmar baja' });
  expect(confirm).toBeDisabled();
  await user.type(screen.getByLabelText('Motivo de la baja'), 'Fin de contrato');
  expect(changes).toHaveLength(1);
  await user.click(confirm);
  await screen.findByText('Contrato actualizado.');
  expect(changes[1]).toMatchObject({
    operation: 'terminate',
    reason: 'Fin de contrato',
    version: 9,
  });
});

it('abre la ficha desde la plantilla y guarda con su versión', async () => {
  let body: unknown = null;
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/employees/': () => json(page),
      '/payroll/employees/3/history/': () => json(page),
      '/payroll/employees/3/revise/': (request) => {
        body = JSON.parse(request.body ?? 'null');
        return json({ ...employee, version: 9, base_salary: '950000' });
      },
    },
    '/payroll/employees',
    { company: '1' },
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: employee.name }));
  const dialog = within(screen.getByRole('dialog'));
  await user.click(dialog.getByText('Historial de cambios'));
  await dialog.findByText(/Elisa Ejemplo · Analista/);
  const salary = dialog.getByLabelText(/Salario base/);
  await user.clear(salary);
  await user.type(salary, '950000');
  await user.click(dialog.getByRole('button', { name: 'Guardar cambios' }));
  expect(await screen.findByText('Empleado guardado.')).toBeVisible();
  expect(body).toMatchObject({ version: 8, base_salary: '950000' });
});

it('traduce los puestos en todas las vistas y conserva el valor al modificar el salario', async () => {
  const labels = { es: 'Analista contable', fr: 'Analyste comptable', en: 'Accounting analyst' };
  const row = { ...employee, position: labels.es, position_labels: labels };
  const custom = {
    ...employee,
    employee_id: 4,
    name: 'Otra persona',
    position: 'Analista especial',
  };
  let body: unknown;
  const language = async (lang: string) =>
    act(async () => {
      await i18n.changeLanguage(lang);
    });
  try {
    renderApp(
      {
        '/auth/refresh/': () => json({ access: 'R1' }),
        '/me/': () => json(meFor('1')),
        '/payroll/employees/': () => json({ ...page, count: 2, results: [row, custom] }),
        '/payroll/employees/3/history/': () => json({ ...page, results: [row] }),
        '/payroll/employees/3/revise/': (request) => {
          body = JSON.parse(request.body ?? 'null');
          return json({ ...row, version: 9, base_salary: '950000' });
        },
      },
      '/payroll/employees',
      { company: '1' },
    );
    const user = userEvent.setup();
    await screen.findByText(labels.es);
    await language('fr');
    expect(screen.getByText(labels.fr)).toBeVisible();
    expect(screen.getByText(custom.position)).toBeVisible();
    await user.click(screen.getByRole('button', { name: row.name }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Contrat' }));
    const contract = within(screen.getByRole('dialog'));
    expect(contract.getByText('EM-001 · ' + labels.fr)).toBeVisible();
    await user.click(contract.getByRole('button', { name: 'Annuler' }));
    await user.click(screen.getByRole('button', { name: row.name }));
    const dialog = within(screen.getByRole('dialog'));
    expect(dialog.getByDisplayValue(labels.fr)).toBeVisible();
    await language('en');
    expect(dialog.getByDisplayValue(labels.en)).toBeVisible();
    await user.click(dialog.getByText('Change history'));
    await dialog.findByText(/Elisa Ejemplo · Accounting analyst/);
    const salary = dialog.getByLabelText(/Base salary/);
    await user.clear(salary);
    await user.type(salary, '950000');
    await user.click(dialog.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Employee saved.');
    expect(body).toMatchObject({ position: labels.es, base_salary: '950000' });
  } finally {
    await language('es');
  }
});

it('oculta el acceso a contadores', async () => {
  renderApp(
    { '/auth/refresh/': () => json({ access: 'R1' }), '/me/': () => json(meFor('3')) },
    '/payroll/employees',
    { company: '3' },
  );
  const menu = await screen.findByRole('navigation', { name: /principal/i });
  expect(within(menu).queryByText('Empleados')).toBeNull();
});

it('registra horas extra, consulta el historial y confirma la aprobación', async () => {
  const user = userEvent.setup();
  const row = {
    employee_id: 3,
    incident_id: 1,
    version: 9,
    name: employee.name,
    code: employee.code,
    kind: 'day_overtime',
    start: '2026-12-01',
    end: '2026-12-01',
    hours: '2.25',
    amount: null,
    status: 'pending',
    note: '',
    reason: '',
    author: 'admin@example.com',
    own: false,
    created_at: '2026-12-01T09:00:00Z',
  };
  let created = false;
  let approved = false;
  const list = () =>
    json({ count: created ? 1 : 0, next: null, previous: null, results: created ? [row] : [] });
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/employees/lookup/': () => json(page),
      '/payroll/incidents/': (req) => {
        if (req.method === 'POST') {
          expect(JSON.parse(req.body ?? '{}')).toMatchObject({
            employee_id: 3,
            kind: 'day_overtime',
            hours: '2.25',
          });
          created = true;
          return json(row, 201);
        }
        return list();
      },
      '/payroll/incidents/1/history/': list,
      '/payroll/incidents/1/decide/': (req) => {
        expect(JSON.parse(req.body ?? '{}')).toEqual({
          version: 9,
          status: 'approved',
          reason: '',
        });
        row.status = 'approved';
        row.version++;
        approved = true;
        return json(row);
      },
    },
    '/payroll/incidents',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: 'Nueva incidencia' }));
  const dialog = within(await screen.findByRole('dialog'));
  const picker = dialog.getByRole('combobox', { name: 'Empleado' });
  expect(dialog.queryByRole('searchbox')).toBeNull();
  await user.click(picker);
  await user.click(await dialog.findByRole('option', { name: 'Elisa Ejemplo · EM-001' }));
  expect(picker).toHaveValue('Elisa Ejemplo · EM-001');
  expect(picker).toHaveAttribute('aria-expanded', 'false');
  await user.type(dialog.getByLabelText('Horas'), '2.25');
  await user.click(dialog.getByRole('button', { name: 'Guardar incidencia' }));
  await user.click(await screen.findByRole('button', { name: employee.name }));
  const view = within(await screen.findByRole('dialog'));
  for (const name of ['Cerrar', 'Editar', 'Anular', 'Rechazar', 'Aprobar']) {
    const action = view.getByRole('button', { name });
    expect(action).toHaveAttribute('title', name);
    expect(action).toHaveTextContent(/^$/);
    expect(action.querySelector('svg')).toBeInTheDocument();
  }
  await user.click(view.getByText('Historial de cambios'));
  expect(await view.findByText(/admin@example.com/)).toBeVisible();
  await user.click(view.getByRole('button', { name: 'Aprobar' }));
  expect(approved).toBe(false);
  await user.click(view.getByRole('button', { name: 'Confirmar aprobación' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(within(screen.getByRole('table')).getByText('Aprobada')).toBeVisible();
});

it('quien registró una incidencia no ve Aprobar y sí el aviso (D-252)', async () => {
  const user = userEvent.setup();
  const row = {
    employee_id: 3,
    incident_id: 1,
    version: 9,
    name: employee.name,
    code: employee.code,
    kind: 'day_overtime',
    start: '2026-12-01',
    end: '2026-12-01',
    hours: '2.25',
    amount: null,
    status: 'pending',
    note: '',
    reason: '',
    author: 'admin@example.com',
    own: true,
    created_at: '2026-12-01T09:00:00Z',
  };
  const list = () => json({ count: 1, next: null, previous: null, results: [row] });
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/incidents/': list,
      '/payroll/incidents/1/history/': list,
    },
    '/payroll/incidents',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: employee.name }));
  const view = within(await screen.findByRole('dialog'));
  expect(view.getByText(/Debe aprobarla otra persona/)).toBeVisible();
  expect(view.queryByRole('button', { name: 'Aprobar' })).toBeNull();
  for (const name of ['Editar', 'Anular', 'Rechazar'])
    expect(view.getByRole('button', { name })).toBeEnabled();
});

it('usa el calendario de React y limpia las fechas con un botón de icono', async () => {
  const user = userEvent.setup();
  const searches: string[] = [];
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/incidents/': (req) => {
        searches.push(req.url);
        return json({ count: 0, next: null, previous: null, results: [] });
      },
    },
    '/payroll/incidents',
    { company: '1' },
  );
  const clear = await screen.findByRole('button', { name: 'Limpiar filtros' });
  expect(clear).toBeDisabled();
  expect(clear).toHaveTextContent(/^$/);
  expect(clear.querySelector('svg')).toBeInTheDocument();
  const since = screen.getByLabelText('Desde');
  fireEvent.change(since, { target: { value: '31/02/2026' } });
  expect(searches.some((url) => url.includes('since='))).toBe(false);
  fireEvent.change(since, { target: { value: '01/02/2026' } });
  await waitFor(() => expect(searches.some((url) => url.includes('since=2026-02-01'))).toBe(true));
  fireEvent.keyDown(since, { key: 'ArrowDown', altKey: true });
  expect(await screen.findByRole('dialog', { name: 'Calendario' })).toBeVisible();
  await user.keyboard('{Escape}');
  await user.click(clear);
  expect(since).toHaveValue('');
  expect(clear).toBeDisabled();
});

it('pagina dentro de Empleado, busca por código y descarta la selección al editar', async () => {
  const user = userEvent.setup();
  const terms: string[] = [];
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/incidents/': () => json({ count: 0, next: null, previous: null, results: [] }),
      '/payroll/employees/lookup/': (req) => {
        const params = new URL(req.url, 'https://example.test').searchParams;
        const term = params.get('search') ?? '';
        terms.push(term);
        if (term || params.get('page') === '2') return json(page);
        return json({
          ...page,
          next: 'page2',
          results: [{ employee_id: 4, name: 'Ada', code: 'AB' }],
        });
      },
    },
    '/payroll/incidents',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: 'Nueva incidencia' }));
  const dialog = within(await screen.findByRole('dialog'));
  const picker = dialog.getByRole('combobox', { name: 'Empleado' });
  await user.click(picker);
  await dialog.findByRole('option', { name: 'Ada · AB' });
  fireEvent.scroll(dialog.getByRole('listbox'));
  await dialog.findByRole('option', { name: /Elisa/ });
  await user.type(picker, 'EM-001');
  await waitFor(() => expect(terms).toContain('EM-001'));
  await dialog.findByRole('option', { name: /Elisa/ });
  await user.keyboard('{Enter}');
  expect(picker).toHaveValue('Elisa Ejemplo · EM-001');
  const submit = dialog.getByRole('button', { name: 'Guardar incidencia' });
  expect(submit).toBeEnabled();
  await user.clear(picker);
  expect(submit).toBeDisabled();
});

it('requiere que el administrador confirme los días y muestra el saldo resultante', async () => {
  const user = userEvent.setup();
  const row = {
    employee_id: 3,
    incident_id: 7,
    version: 9,
    name: employee.name,
    code: employee.code,
    kind: 'vacation',
    start: '2026-12-28',
    end: '2027-01-05',
    hours: null,
    amount: null,
    status: 'pending',
    note: '',
    reason: '',
    author: 'admin@example.com',
    own: false,
    created_at: '2026-12-01T09:00:00Z',
  };
  let payload: unknown;
  const list = () => json({ ...page, results: [row] });
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/incidents/': list,
      '/payroll/incidents/7/history/': list,
      '/payroll/employees/3/vacations/': () =>
        json({ balance: 7, version: 1, count: 0, results: [], next: null, previous: null }),
      '/payroll/incidents/7/decide/': (req) => {
        payload = JSON.parse(req.body ?? 'null');
        row.status = 'approved';
        return json(row);
      },
    },
    '/payroll/incidents',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: employee.name }));
  await user.click(screen.getByRole('button', { name: 'Aprobar' }));
  const days = await screen.findByLabelText('Días a descontar');
  const confirm = screen.getByRole('button', { name: 'Confirmar aprobación' });
  expect(confirm).toBeDisabled();
  await user.type(days, '8');
  expect(confirm).toBeDisabled();
  await user.clear(days);
  await user.type(days, '5');
  expect(screen.getByText('Saldo resultante · 2')).toBeVisible();
  await user.click(confirm);
  await waitFor(() => expect(payload).toMatchObject({ days: 5, status: 'approved', version: 9 }));
});

it('ajusta el saldo desde la ficha con motivo y versión', async () => {
  const user = userEvent.setup();
  let payload: unknown;
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor('1')),
      '/payroll/employees/': () => json(page),
      '/payroll/employees/3/history/': () => json(page),
      '/payroll/employees/3/vacations/': () =>
        json({
          balance: payload ? 20 : 0,
          version: payload ? 1 : 0,
          count: 0,
          results: [],
          next: null,
          previous: null,
        }),
      '/payroll/employees/3/vacations/adjust/': (req) => {
        payload = JSON.parse(req.body ?? 'null');
        return json({ version: 1, balance: 20 });
      },
    },
    '/payroll/employees',
    { company: '1' },
  );
  await user.click(await screen.findByRole('button', { name: employee.name }));
  await user.click(screen.getByRole('button', { name: 'Saldo de vacaciones' }));
  await user.type(await screen.findByLabelText('Ajuste de días'), '20');
  const button = screen.getByRole('button', { name: 'Guardar ajuste' });
  expect(button).toBeDisabled();
  await user.type(screen.getByLabelText('Motivo'), 'Inicial');
  await user.click(button);
  expect(await screen.findByText('Días disponibles · 20')).toBeVisible();
  expect(payload).toEqual({ version: 0, days: 20, reason: 'Inicial' });
});

function renderDirectory(role: 'admin' | 'hr', rows: unknown[], onVoid?: (body: unknown) => void) {
  let current = rows;
  renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json({ ...meFor('1'), role }),
      '/payroll/employees/': () => json({ ...page, count: current.length, results: current }),
      '/payroll/employees/3/void/': (request) => {
        onVoid?.(JSON.parse(request.body ?? 'null'));
        current = [];
        return new Response(null, { status: 204 });
      },
    },
    '/payroll/employees',
    { company: '1' },
  );
}

it('el menú de la fila edita la ficha y anula un empleado sin historial (D-237)', async () => {
  const user = userEvent.setup();
  let body: unknown;
  renderDirectory('admin', [{ ...employee, voidable: true }], (b) => (body = b));
  await user.click(await screen.findByRole('button', { name: 'Acciones de Elisa Ejemplo' }));
  const menu = within(screen.getByRole('menu'));
  expect(menu.getAllByRole('menuitem').map((item) => item.textContent)).toEqual([
    'Editar ficha',
    'Contrato',
    'Anular empleado',
  ]);
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('menu')).toBeNull();
  expect(screen.getByRole('button', { name: 'Acciones de Elisa Ejemplo' })).toHaveFocus();
  await user.click(screen.getByRole('button', { name: 'Acciones de Elisa Ejemplo' }));
  await user.click(
    within(screen.getByRole('menu')).getByRole('menuitem', { name: 'Anular empleado' }),
  );
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText(/el código EM-001 queda reservado/)).toBeVisible();
  const confirm = dialog.getByRole('button', { name: 'Anular empleado' });
  expect(confirm).toBeDisabled();
  await user.type(dialog.getByLabelText(/Motivo de la anulación/), '  Alta duplicada ');
  await user.click(confirm);
  await waitFor(() => expect(body).toEqual({ version: 8, reason: 'Alta duplicada' }));
  expect(await screen.findByText('Empleado anulado.')).toBeVisible();
});

it('con historial o sin ser administrador, el menú no ofrece anular', async () => {
  const user = userEvent.setup();
  renderDirectory('admin', [
    { ...employee, voidable: false, contract_status: 'active', contract_start: '2024-01-01' },
  ]);
  await user.click(await screen.findByRole('button', { name: 'Acciones de Elisa Ejemplo' }));
  const items = within(screen.getByRole('menu')).getAllByRole('menuitem');
  expect(items.map((item) => item.textContent)).toEqual(['Editar ficha', 'Dar de baja']);
  await user.click(
    within(screen.getByRole('menu')).getByRole('menuitem', { name: 'Editar ficha' }),
  );
  expect(await screen.findByRole('dialog')).toBeVisible();
});

it('RR. HH. no ve «Anular» aunque el empleado no tenga historial', async () => {
  const user = userEvent.setup();
  renderDirectory('hr', [{ ...employee, voidable: true }]);
  await user.click(await screen.findByRole('button', { name: 'Acciones de Elisa Ejemplo' }));
  expect(
    within(screen.getByRole('menu')).queryByRole('menuitem', { name: 'Anular empleado' }),
  ).toBeNull();
});
