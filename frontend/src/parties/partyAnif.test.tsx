/**
 * Código ANIF del tercero (Agencia Nacional de Investigación Financiera, distinto del NIF):
 * texto libre de hasta 50 caracteres, opcional, que ven todos los roles. Su formato está
 * POR VERIFICAR, así que la interfaz no lo valida (solo la longitud del modelo).
 */
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { defined, json, meFor, type TestCompanyId } from '../test/fakeApi';
import { FakeParties, party, sampleParties } from '../test/fakeParties';
import { renderApp } from '../test/renderApp';

function fakeFor() {
  return new FakeParties({
    parties: {
      '1': sampleParties(),
      '2': [party(20, 'Beta Cliente Único', { is_customer: true, anif_code: 'ANIF/B-20' })],
      '3': sampleParties(),
    },
    roles: { '1': 'admin', '2': 'viewer', '3': 'accountant' },
    currencies: { '2': 'EUR' },
  });
}

function setup(fake: FakeParties, path = '/parties/1', company: TestCompanyId = '1') {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meFor(company)),
      ...fake.routes(),
    },
    path,
    { company },
  );
}

const heading = (name: string) => screen.findByRole('heading', { level: 1, name });

function dataValue(label: string) {
  const data = screen.getByRole('region', {
    name: /^(Datos del tercero|Données du tiers|Partner details)$/,
  });
  return within(data).getByText(label, { selector: 'dt' }).nextElementSibling?.textContent;
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-09T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Código ANIF del tercero', () => {
  it('la ficha lo muestra, distinto del NIF', async () => {
    setup(fakeFor());
    await heading('Construcciones Malabo SA');
    expect(dataValue('Código ANIF')).toBe('ANIF-2021-0045');
    expect(dataValue('NIF')).toBe('GQ123456');
  });

  it('sin código: «Sin indicar»', async () => {
    setup(fakeFor(), '/parties/2');
    await heading('Distribuciones Bata SL');
    expect(dataValue('Código ANIF')).toBe('Sin indicar');
  });

  it('también lo ve el lector', async () => {
    setup(fakeFor(), '/parties/20', '2');
    await heading('Beta Cliente Único');
    expect(dataValue('Código ANIF')).toBe('ANIF/B-20');
  });

  it('editar: cualquier formato (sin validar), recortado y solo si cambia', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await heading('Construcciones Malabo SA');
    await user.click(screen.getByRole('button', { name: 'Editar datos' }));
    const dialog = within(screen.getByRole('dialog'));
    const field = dialog.getByLabelText('Código ANIF');
    expect(field).toHaveValue('ANIF-2021-0045');
    expect(field).toHaveAccessibleDescription(/No es el NIF\. Opcional\./);
    await user.clear(field);
    await user.type(field, '  añ 12/x.Z  ');
    await user.click(dialog.getByRole('button', { name: 'Guardar cambios' }));
    expect(
      await screen.findByText('Tercero «Construcciones Malabo SA» guardado.'),
    ).toBeInTheDocument();
    const post = defined(requests.find((r) => r.url === '/api/parties/1/edit/'));
    expect(JSON.parse(post.body ?? '{}')).toEqual({ anif_code: 'añ 12/x.Z' });
    expect(dataValue('Código ANIF')).toBe('añ 12/x.Z');
  });

  it('más de 50 caracteres: error bajo el campo y no se envía', async () => {
    const { requests } = setup(fakeFor());
    const user = userEvent.setup();
    await heading('Construcciones Malabo SA');
    await user.click(screen.getByRole('button', { name: 'Editar datos' }));
    const dialog = within(screen.getByRole('dialog'));
    const field = dialog.getByLabelText('Código ANIF');
    await user.clear(field);
    await user.type(field, 'A'.repeat(51));
    await user.click(dialog.getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(field).toHaveAccessibleDescription(/Como máximo 50 caracteres/));
    expect(requests.some((r) => r.url.endsWith('/edit/'))).toBe(false);
  });

  it('etiqueta en francés e inglés', async () => {
    await i18n.changeLanguage('fr');
    setup(fakeFor());
    await screen.findByRole('heading', { level: 1, name: 'Construcciones Malabo SA' });
    expect(dataValue('Code ANIF')).toBe('ANIF-2021-0045');
    await i18n.changeLanguage('en');
    await waitFor(() => expect(dataValue('ANIF code')).toBe('ANIF-2021-0045'));
  });
});
