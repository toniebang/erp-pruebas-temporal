import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';
import auditPy from '../../../backend/apps/core/audit_log.py?raw';
import coreModelsPy from '../../../backend/apps/core/models.py?raw';
import { AUDIT_AREAS, auditParams, parseAuditRecord } from '../api/audit';
import i18n from '../i18n';
import es from '../i18n/locales/es.json';
import { assertFrench } from '../test/assertFrench';
import { json, type RecordedRequest } from '../test/fakeApi';
import { FakeUsers, sampleMembers } from '../test/fakeUsers';
import { renderApp } from '../test/renderApp';

const ANA = { id: 1, full_name: 'Ana Nsue', email: 'ana@example.com' };
const base = { user: ANA, names: {}, created_at: '2026-12-24T09:30:00+01:00', object_id: '7' };
const ROLE = {
  ...base,
  id: 90,
  action: 'update',
  area: 'users',
  kind: 'membership',
  object_type: 'core.Membership',
  reference: 'Bea Obiang',
  changes: { role: ['viewer', 'accountant'], user: 4, can_manage_payroll: [true, false] },
  names: { user: { '4': 'Bea Obiang' } },
};
const ENTRY = {
  ...base,
  id: 89,
  action: 'create',
  area: 'accounting',
  kind: 'journal_entry',
  object_type: 'accounting.JournalEntry',
  reference: 'OD-2026-000004',
  user: { id: 9, full_name: '', email: null },
  changes: {
    date: '2026-12-20',
    lines: [
      { account: '601', debit: '10000.00', credit: '0', party: null },
      { account: '401', debit: '0', credit: '10000.00', party: { id: 2, code: 'P1', name: 'Eca' } },
    ],
  },
};
const SUPPORT = {
  ...base,
  id: 88,
  action: 'update',
  area: 'users',
  kind: 'user',
  object_type: 'core.User',
  reference: 'Bea Obiang',
  user: null,
  changes: { password: 'changed', source: 'admin', algo_nuevo: 'x9' },
};
const PAYSLIP = {
  ...base,
  id: 87,
  action: 'create',
  area: 'payroll',
  kind: 'payslip',
  object_type: 'payroll.Payslip',
  reference: 'E-01 · 2026-12',
  changes: { net: ['150000', '162500.00'], month: '2026-12-01', previous: 12 },
};
const ALL = [ROLE, ENTRY, SUPPORT, PAYSLIP];

function setup(
  options: {
    role?: 'admin' | 'accountant';
    list?: (request: RecordedRequest) => Response;
  } = {},
) {
  const members = sampleMembers();
  if (options.role && members[0]) members[0].role = options.role;
  const fake = new FakeUsers({ members: { '1': members }, invitations: {} });
  const list = () => json({ count: ALL.length, next: null, previous: null, results: ALL });
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      ...fake.routes(),
      '/audit-log/people/': () => json({ results: [ANA, { id: 9, full_name: '', email: null }] }),
      '/audit-log/': options.list ?? list,
    },
    '/audit',
  );
}

const table = () => screen.findByRole('table', { name: 'Auditoría' });
const lastQuery = (requests: RecordedRequest[]) =>
  requests
    .filter((r) => r.url.includes('/audit-log/?'))
    .at(-1)
    ?.url.split('?')[1];

afterEach(async () => {
  if (i18n.language !== 'es') {
    await act(async () => {
      await i18n.changeLanguage('es');
    });
  }
});

describe('Auditoría', () => {
  it('cuenta quién hizo qué, en palabras', async () => {
    setup();
    const rows = within(await table()).getAllByRole('row');
    expect(rows).toHaveLength(5);
    expect(rows[1]).toHaveTextContent('Ana Nsue');
    expect(rows[1]).toHaveTextContent('Acceso de usuario');
    expect(rows[1]).toHaveTextContent('Modificación');
    expect(rows[1]).toHaveTextContent('Rol, Gestiona nóminas');
    expect(rows[2]).toHaveTextContent('Antiguo usuario');
    expect(rows[3]).toHaveTextContent('Sistema u OhadaERP');
    expect(rows[4]).toHaveTextContent(/E-01 · diciembre/i);
    expect(screen.getByText('4 registros')).toBeInTheDocument();
  });

  it('al abrir un registro enseña el valor anterior y el nuevo, y al cerrar vuelve a él', async () => {
    setup();
    const user = userEvent.setup();
    const opener = await screen.findByRole('button', { name: /^Acceso de usuario, Bea Obiang/ });
    await user.click(opener);
    const panel = screen.getByRole('dialog', { name: /Acceso de usuario Bea Obiang/ });
    const role = within(panel).getByRole('row', { name: /^Rol/ });
    expect(role).toHaveTextContent('Consulta');
    expect(role).toHaveTextContent('Contador');
    expect(within(panel).getByRole('row', { name: /Gestiona nóminas/ })).toHaveTextContent('SíNo');
    expect(within(panel).getByText('ana@example.com')).toBeInTheDocument();
    // El id de la persona se cambia por su nombre.
    expect(within(panel).getByText('Bea Obiang', { selector: 'dd bdi' })).toBeInTheDocument();
    await user.click(within(panel).getByRole('button', { name: 'Cerrar el registro' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it('las líneas de un asiento se leen una a una, sin ceros ni huecos', async () => {
    setup();
    await userEvent.click(await screen.findByRole('button', { name: /^Asiento/ }));
    const lines = within(screen.getByRole('dialog')).getAllByRole('listitem');
    expect(lines.map((line) => line.textContent)).toEqual([
      'Cuenta: 601 · Debe: 10.000',
      'Cuenta: 401 · Haber: 10.000 · Tercero: Código: P1 · Nombre: Eca',
    ]);
  });

  it('un cambio de OhadaERP dice de dónde vino, y lo desconocido no se esconde', async () => {
    setup();
    await userEvent.click(await screen.findByRole('button', { name: /^Cuenta de usuario/ }));
    const panel = screen.getByRole('dialog');
    expect(panel).toHaveTextContent('Panel interno de OhadaERP');
    expect(panel).toHaveTextContent('Cambiada');
    const technical = within(panel).getByText('Datos técnicos').closest('details');
    expect(technical).not.toHaveAttribute('open');
    expect(technical).toHaveTextContent('algo_nuevo');
    expect(technical).toHaveTextContent('x9');
  });

  it('los filtros se piden al servidor, vuelven a la página 1 y se limpian', async () => {
    const many = () => json({ count: 120, next: 'x', previous: null, results: ALL });
    const { requests } = setup({ list: many });
    const user = userEvent.setup();
    await table();
    expect(lastQuery(requests)).toBe('page=1');
    await user.click(screen.getByRole('button', { name: 'Página siguiente' }));
    await waitFor(() => expect(lastQuery(requests)).toBe('page=2'));
    await user.selectOptions(screen.getByRole('combobox', { name: 'Área' }), 'Nóminas');
    await waitFor(() => expect(lastQuery(requests)).toBe('page=1&area=payroll'));
    const person = screen.getByRole('combobox', { name: 'Persona' });
    await user.selectOptions(person, 'Ana Nsue');
    await waitFor(() => expect(lastQuery(requests)).toBe('page=1&area=payroll&user=1'));
    await user.selectOptions(person, 'Sistema u OhadaERP');
    await waitFor(() => expect(lastQuery(requests)).toBe('page=1&area=payroll&system=true'));
    await user.click(screen.getByRole('button', { name: 'Limpiar filtros' }));
    await waitFor(() => expect(lastQuery(requests)).toBe('page=1'));
  });

  it('sin resultados lo dice, y un error se puede reintentar', async () => {
    let fail = true;
    setup({
      list: () =>
        fail
          ? json({ detail: 'x' }, 500)
          : json({ count: 0, next: null, previous: null, results: [] }),
    });
    expect(await screen.findByText('No se ha podido cargar la auditoría.')).toBeInTheDocument();
    fail = false;
    await userEvent.click(screen.getByRole('button', { name: 'Reintentar' }));
    expect(await screen.findByText('Todavía no hay registros.')).toBeInTheDocument();
  });

  it('solo la ve el administrador', async () => {
    const { requests } = setup({ role: 'accountant' });
    await screen.findByRole('navigation', { name: 'Menú principal' });
    expect(screen.queryByRole('link', { name: 'Auditoría' })).not.toBeInTheDocument();
    expect(requests.some((r) => r.url.includes('/audit-log/'))).toBe(false);
  });

  it('está entera en francés', async () => {
    setup();
    await table();
    await act(async () => {
      await i18n.changeLanguage('fr');
    });
    await userEvent.click(await screen.findByRole('button', { name: /^Accès utilisateur/ }));
    assertFrench('auditoría');
  });
});

describe('Auditoría: contrato con el backend', () => {
  it('las áreas y los tipos del backend tienen su texto', () => {
    const pairs = [
      ...(/^OBJECTS = \{[\s\S]*?^\}/m.exec(auditPy)?.[0] ?? '').matchAll(
        /^ {4}"[a-z]+\.\w+": \("(\w+)", "(\w+)"\)/gm,
      ),
    ];
    expect(pairs.length).toBeGreaterThan(20);
    expect([...new Set(pairs.map((m) => m[1]))]).toEqual([...AUDIT_AREAS]);
    const kinds = [...pairs.map((m) => m[2]), 'payroll_month', 'salary_payment'];
    for (const kind of kinds) expect(es.audit.kinds, kind).toHaveProperty(String(kind));
  });

  it('las acciones de AuditAction tienen su texto', () => {
    const block =
      /class AuditAction[\s\S]*?\n\n\n/.exec(coreModelsPy.replaceAll('\r\n', '\n'))?.[0] ?? '';
    const actions = [...block.matchAll(/ = "(\w+)"/g)].map((m) => m[1]);
    expect(actions.sort()).toEqual(Object.keys(es.audit.actions).sort());
  });

  it('rechaza un registro mal formado y no manda filtros vacíos', () => {
    expect(() => parseAuditRecord({ ...ROLE, created_at: 'ayer' })).toThrow();
    expect(() => parseAuditRecord({ ...ROLE, changes: [] })).toThrow();
    expect(() => parseAuditRecord({ ...ROLE, names: { user: 3 } })).toThrow();
    const query = {
      page: 3,
      area: '',
      person: '',
      dateFrom: '2026-01-01',
      dateTo: '',
      search: '',
    } as const;
    expect(auditParams(query).toString()).toBe('page=3&date_from=2026-01-01');
  });
});
