/**
 * «Exportar CSV» del libro diario, el mayor y el balance de comprobación: filtros e
 * idioma enviados, descarga con la sesión, nombre de `Content-Disposition`, ObjectURL
 * liberado, estado ocupado y errores traducidos.
 */
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { filenameFromDisposition } from '../api/reportExports';
import i18n from '../i18n';
import { entriesWorld } from '../test/entryFixtures';
import { json, ME_BODY, type RecordedRequest } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';
import { renderEntries } from '../test/renderEntries';
import { balance, ledger, period } from './reportFixtures';

const JOURNAL = '/accounting/reports/general-journal/export/';
const LEDGER = '/accounting/reports/ledger/export/';
const BALANCE = '/accounting/reports/trial-balance/export/';

const routes = {
  '/auth/refresh/': () => json({ access: 'R1' }),
  '/me/': () => json({ ...ME_BODY, today: period.dateTo, role: 'viewer' }),
  '/accounting/fiscal-years/': () => json({ count: 0, next: null, results: [] }),
  '/accounting/reports/ledger/': () => json(ledger),
  '/accounting/reports/trial-balance/': () => json(balance),
};

function csv(name: string) {
  return () =>
    new Response('Cuenta;Debe\n', {
      status: 200,
      headers: {
        'content-type': 'text/csv; charset=utf-8',
        'content-disposition': `attachment; filename="${name}"`,
      },
    });
}

const exportsTo = (requests: RecordedRequest[], path: string) =>
  requests.filter((r) => r.url.split('?')[0] === `/api${path}`);
const query = (request: RecordedRequest | undefined) =>
  new URLSearchParams(request?.url.split('?')[1] ?? '');

let saved: { name: string; href: string }[] = [];
const create = vi.fn(() => 'blob:csv-1');
const revoke = vi.fn();

beforeEach(() => {
  saved = [];
  create.mockClear();
  revoke.mockClear();
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-06-30T10:00:00Z'));
  Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke });
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    saved.push({ name: this.download, href: this.href });
  });
});

afterEach(async () => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Exportar CSV: balance de comprobación', () => {
  it('envía los filtros aplicados y el idioma, con la sesión, y guarda con el nombre del servidor', async () => {
    const user = userEvent.setup();
    const view = renderApp(
      { ...routes, [BALANCE]: csv('alfa_balance_2026-01-01_2026-06-30.csv') },
      '/trial-balance?date_from=2026-01-01&date_to=2026-06-30&max_level=2&include_zero=true',
    );
    await user.click(await screen.findByRole('button', { name: 'Exportar CSV' }));
    await waitFor(() => expect(saved).toHaveLength(1));
    const [request] = exportsTo(view.requests, BALANCE);
    expect(Object.fromEntries(query(request))).toEqual({
      date_from: '2026-01-01',
      date_to: '2026-06-30',
      include_zero: 'true',
      max_level: '2',
      language: 'es',
    });
    expect(request?.headers['authorization']).toMatch(/^Bearer /);
    expect(saved[0]).toEqual({
      name: 'alfa_balance_2026-01-01_2026-06-30.csv',
      href: 'blob:csv-1',
    });
    await waitFor(() => expect(revoke).toHaveBeenCalledWith('blob:csv-1'));
  });

  it('más de 50 000 líneas: mensaje propio y el botón vuelve a estar activo', async () => {
    const user = userEvent.setup();
    renderApp(
      {
        ...routes,
        [BALANCE]: () => json({ detail: 'Demasiadas líneas.', code: 'export_too_large' }, 400),
      },
      '/trial-balance',
    );
    await user.click(await screen.findByRole('button', { name: 'Exportar CSV' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Demasiadas líneas para exportar: acota el periodo.',
    );
    expect(screen.getByRole('button', { name: 'Exportar CSV' })).toBeEnabled();
    expect(saved).toHaveLength(0);
  });

  it('429 y 503: mensajes traducidos', async () => {
    const user = userEvent.setup();
    let status = 429;
    renderApp({ ...routes, [BALANCE]: () => json({ detail: 'x' }, status) }, '/trial-balance');
    await user.click(await screen.findByRole('button', { name: 'Exportar CSV' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Demasiadas exportaciones seguidas.',
    );
    status = 503;
    await user.click(screen.getByRole('button', { name: 'Exportar CSV' }));
    expect(await screen.findByText(/El servidor ha tardado demasiado/)).toBeInTheDocument();
  });

  it('mientras descarga: ocupado, deshabilitado y una sola petición', async () => {
    const user = userEvent.setup();
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const view = renderApp(
      {
        ...routes,
        [BALANCE]: async () => {
          await gate;
          return csv('b.csv')();
        },
      },
      '/trial-balance',
    );
    await user.click(await screen.findByRole('button', { name: 'Exportar CSV' }));
    const busy = await screen.findByRole('button', { name: 'Preparando el CSV…' });
    expect(busy).toBeDisabled();
    expect(busy).toHaveAttribute('aria-busy', 'true');
    await user.click(busy);
    release();
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(screen.getByRole('button', { name: 'Exportar CSV' })).toBeEnabled();
    expect(exportsTo(view.requests, BALANCE)).toHaveLength(1);
  });

  it('en francés: botón traducido y `language=fr`', async () => {
    await i18n.changeLanguage('fr');
    const user = userEvent.setup();
    const view = renderApp({ ...routes, [BALANCE]: csv('b.csv') }, '/trial-balance');
    await user.click(await screen.findByRole('button', { name: 'Exporter en CSV' }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(query(exportsTo(view.requests, BALANCE)[0]).get('language')).toBe('fr');
  });
});

describe('Exportar CSV: libro mayor', () => {
  it('sin cuenta elegida no hay botón; con cuenta exporta su código y el periodo', async () => {
    const user = userEvent.setup();
    const first = renderApp({ ...routes }, '/ledger');
    await screen.findByRole('heading', { level: 1 });
    expect(screen.queryByRole('button', { name: 'Exportar CSV' })).toBeNull();
    first.unmount();

    const view = renderApp(
      { ...routes, [LEDGER]: csv('alfa_mayor_5.csv') },
      '/ledger?date_from=2026-01-01&date_to=2026-06-30&account_code=5',
    );
    await user.click(await screen.findByRole('button', { name: 'Exportar CSV' }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(Object.fromEntries(query(exportsTo(view.requests, LEDGER)[0]))).toEqual({
      date_from: '2026-01-01',
      date_to: '2026-06-30',
      account_code: '5',
      language: 'es',
    });
    expect(saved[0]?.name).toBe('alfa_mayor_5.csv');
  });
});

describe('Exportar CSV: libro diario', () => {
  it('exporta con el orden elegido; sin periodo aplicado, el del servidor', async () => {
    const user = userEvent.setup();
    const view = renderEntries(entriesWorld(), '/journal', '1', {
      [JOURNAL]: csv('alfa_diario.csv'),
    });
    await screen.findByRole('button', { name: 'Exportar CSV' });
    const order = await screen.findByLabelText('Orden');
    const option = [...(order as HTMLSelectElement).options].find((o) => o.value !== 'date');
    await user.selectOptions(order, option?.value ?? 'date');
    await user.click(screen.getByRole('button', { name: 'Exportar CSV' }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(Object.fromEntries(query(exportsTo(view.requests, JOURNAL)[0]))).toEqual({
      order: option?.value,
      language: 'es',
    });
    expect(saved[0]?.name).toBe('alfa_diario.csv');
  });

  it('la centralización no tiene exportación', async () => {
    renderEntries(entriesWorld(), '/journal?tab=centralization');
    await screen.findByRole('heading', { level: 1, name: 'Libro diario' });
    expect(screen.queryByRole('button', { name: 'Exportar CSV' })).toBeNull();
  });
});

describe('filenameFromDisposition', () => {
  it('lee filename y filename*, quita rutas y controles y da un nombre por defecto', () => {
    expect(filenameFromDisposition('attachment; filename="a b.csv"')).toBe('a b.csv');
    expect(filenameFromDisposition("attachment; filename*=UTF-8''balan%C3%A7o.csv")).toBe(
      'balanço.csv',
    );
    expect(filenameFromDisposition('attachment; filename="../../x\u0007.csv"')).toBe('x.csv');
    expect(filenameFromDisposition(null)).toBe('informe.csv');
    expect(filenameFromDisposition('attachment')).toBe('informe.csv');
  });
});
