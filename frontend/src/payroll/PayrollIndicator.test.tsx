import { screen, waitFor } from '@testing-library/react';
import { expect, it } from 'vitest';
import { json, meBody } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

/** Aviso de nóminas de la barra superior (D-294). */
const READY = { month: '2026-11-01', employees: 4, own: false };
const UNPAID = { month: '2026-10-01', employees: 3 };

type Role = 'admin' | 'hr' | 'accountant' | 'viewer';

function open(role: Role, pending: unknown) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'T' }),
      '/me/': () => json({ ...meBody(), role }),
      '/payroll/monthly/pending/': () => json(pending),
    },
    role === 'hr' ? '/payroll' : '/ledger',
  );
}

const asked = (view: ReturnType<typeof open>) =>
  view.requests.some((r) => r.url.includes('/payroll/monthly/pending/'));

it('el mes revisado sale como listo para aprobar y lleva a ese mes', async () => {
  open('admin', { ready: [READY], unpaid: [UNPAID] });
  const link = await screen.findByRole('link', { name: /noviembre.*2026.*aprobar/i });
  expect(link).toHaveAttribute('href', '/payroll/monthly?month=2026-11');
  expect(link).toHaveAttribute('data-state', 'ready');
  expect(link).toHaveTextContent('4');
});

it('ya aprobado y sin pagar: lo ve el administrador, no RR. HH.', async () => {
  open('admin', { ready: [], unpaid: [UNPAID] });
  const link = await screen.findByRole('link', { name: /octubre.*2026/i });
  expect(link).toHaveAttribute('data-state', 'unpaid');
});

it('a RR. HH. no le avisa de los pagos, que hace el administrador', async () => {
  const view = open('hr', { ready: [], unpaid: [UNPAID] });
  await waitFor(() => expect(asked(view)).toBe(true));
  expect(screen.queryByRole('link', { name: /octubre.*2026/i })).toBeNull();
});

it('sin nada pendiente no hay aviso, y un contador ni lo consulta', async () => {
  const admin = open('admin', { ready: [], unpaid: [] });
  await waitFor(() => expect(asked(admin)).toBe(true));
  expect(document.querySelector('[data-state="ready"], [data-state="unpaid"]')).toBeNull();
  admin.unmount();
  const accountant = open('accountant', { ready: [READY], unpaid: [] });
  await screen.findByRole('navigation', { name: 'Menú principal' });
  expect(asked(accountant)).toBe(false);
});
