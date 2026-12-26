import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';
import { ROLES } from '../api/contract';
import { INVITABLE_ROLES } from '../api/usersContract';
import { can, PERMISSION_NAMES } from '../company/permissions';
import i18n from '../i18n';
import en from '../i18n/locales/en.json';
import es from '../i18n/locales/es.json';
import fr from '../i18n/locales/fr.json';
import { json } from '../test/fakeApi';
import { FakeUsers, sampleMembers } from '../test/fakeUsers';
import { renderApp } from '../test/renderApp';
import {
  addedCapabilities,
  hasCapability,
  ROLE_CAPABILITIES,
  ROLE_HELP_ORDER,
} from './roleCapabilities';

/** D-194: botón de ayuda de roles en Usuarios. */

function setup() {
  const fake = new FakeUsers({ members: { '1': sampleMembers() }, invitations: { '1': [] } });
  return renderApp({ '/auth/refresh/': () => json({ access: 'R1' }), ...fake.routes() }, '/users');
}

const helpButton = () => screen.findByRole('button', { name: 'Ayuda sobre los roles' });

afterEach(async () => {
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Ayuda de roles: contenido sacado de la tabla de permisos', () => {
  it('cada capacidad agrupa permisos con exactamente los mismos roles', () => {
    for (const capability of ROLE_CAPABILITIES) {
      for (const role of ROLES) {
        const values = capability.permissions.map((permission) => can(role, permission));
        expect(new Set(values).size, `${capability.key} / ${role}`).toBe(1);
      }
    }
  });

  it('entre todas cubren cada permiso de permissions.ts una sola vez', () => {
    const covered = ROLE_CAPABILITIES.flatMap((capability) => [...capability.permissions]);
    expect([...covered].sort()).toEqual([...PERMISSION_NAMES].sort());
  });

  it('cada rol contable amplía el anterior y lo que añade coincide con can()', () => {
    expect([...ROLE_HELP_ORDER].sort()).toEqual([...ROLES].sort());
    for (const [index, role] of ROLE_HELP_ORDER.entries()) {
      const previous = role === 'hr' ? undefined : ROLE_HELP_ORDER[index - 1];
      for (const capability of ROLE_CAPABILITIES) {
        if (previous !== undefined && hasCapability(previous, capability)) {
          // Nada de lo que tiene un rol menor le falta al siguiente.
          expect(hasCapability(role, capability), `${role} / ${capability.key}`).toBe(true);
        }
        const expected =
          hasCapability(role, capability) &&
          (previous === undefined || !hasCapability(previous, capability));
        expect(addedCapabilities(role).includes(capability.key)).toBe(expected);
      }
    }
  });

  it('con la tabla actual: qué añade cada rol', () => {
    expect(addedCapabilities('hr')).toEqual(['payroll']);
    expect(addedCapabilities('viewer')).toEqual(['read']);
    expect(addedCapabilities('accountant')).toEqual([
      'entries',
      'notes',
      'accounts',
      'parties',
      'sales',
      'purchases',
      'invoiceSettings',
      'internalData',
    ]);
    expect(addedCapabilities('admin')).toEqual([
      'chartSetup',
      'journals',
      'fiscalYears',
      'declaration',
      'company',
      'audit',
      'notices',
      'users',
      'dashboard',
      'payroll',
    ]);
    // Lo que el texto de Consulta dice que no ve.
    for (const permission of [
      'viewPartyContact',
      'viewSalesInternalData',
      'viewPurchaseInternalData',
      'viewInternalUserEmail',
    ] as const) {
      expect(can('viewer', permission)).toBe(false);
    }
  });

  it('«Gestionar los usuarios» nombra exactamente los roles que se pueden invitar', () => {
    const names = { es: es.roles, fr: fr.roles, en: en.roles };
    for (const [language, locale] of Object.entries({ es, fr, en })) {
      const text = locale.users.rolesHelp.capabilities.users;
      const roleNames = names[language as keyof typeof names];
      for (const role of INVITABLE_ROLES) expect(text, language).toContain(roleNames[role]);
    }
    expect(INVITABLE_ROLES).not.toContain('admin');
  });

  it('hay texto para cada capacidad en los tres idiomas', () => {
    for (const locale of [es, fr, en]) {
      for (const capability of ROLE_CAPABILITIES) {
        expect(locale.users.rolesHelp.capabilities[capability.key]).toBeTruthy();
      }
    }
  });
});

describe('Ayuda de roles en la pantalla Usuarios', () => {
  it('el botón tiene nombre accesible y abre un diálogo con los cuatro roles', async () => {
    setup();
    const user = userEvent.setup();
    const button = await helpButton();
    expect(button).toHaveAttribute('aria-haspopup', 'dialog');
    await user.click(button);
    const dialog = screen.getByRole('dialog', { name: 'Qué puede hacer cada rol' });
    const headings = within(dialog)
      .getAllByRole('heading', { level: 3 })
      .map((heading) => heading.textContent);
    expect(headings).toEqual(['Consulta', 'Contador', 'Administrador', 'Recursos Humanos']);

    for (const role of ROLE_HELP_ORDER) {
      const section = within(dialog).getByRole('region', {
        name: es.roles[role],
      });
      const shown = Array.from(section.querySelectorAll('[data-capability]')).map((item) =>
        item.getAttribute('data-capability'),
      );
      expect(shown, role).toEqual(addedCapabilities(role));
    }
    expect(dialog).toHaveTextContent('Copia de consulta');
    expect(dialog).toHaveTextContent('invitar como Contador, Recursos Humanos o Consulta');
    expect(dialog).toHaveTextContent('Configurar la facturación y las compras');
    expect(dialog).toHaveTextContent('Consultar el registro de auditoría');
    // El foco entra en el diálogo (botón «Cerrar»).
    await waitFor(() =>
      expect(within(dialog).getByRole('button', { name: 'Cerrar' })).toHaveFocus(),
    );
  });

  it('se abre con el teclado, Esc lo cierra y el foco vuelve al botón', async () => {
    setup();
    const user = userEvent.setup();
    const button = await helpButton();
    button.focus();
    await user.keyboard('{Enter}');
    const dialog = screen.getByRole('dialog', { name: 'Qué puede hacer cada rol' });
    // jsdom no implementa Esc en <dialog>: el navegador lanza «cancel».
    fireEvent(dialog, new Event('cancel', { cancelable: true }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(button).toHaveFocus();

    await user.keyboard(' ');
    const again = screen.getByRole('dialog', { name: 'Qué puede hacer cada rol' });
    await user.click(within(again).getByRole('button', { name: 'Cerrar' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it('abrir y cerrar rápido varias veces: nunca hay dos diálogos y el foco vuelve siempre al botón', async () => {
    setup();
    const user = userEvent.setup();
    const button = await helpButton();
    for (let i = 0; i < 5; i += 1) {
      await user.click(button);
      expect(screen.getAllByRole('dialog')).toHaveLength(1);
      const dialog = screen.getByRole('dialog', { name: 'Qué puede hacer cada rol' });
      if (i % 2 === 0) fireEvent(dialog, new Event('cancel', { cancelable: true }));
      else await user.click(within(dialog).getByRole('button', { name: 'Cerrar' }));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(button).toHaveFocus();
    }
    // Teclado: Intro y Esc sin pausa, varias veces.
    for (let i = 0; i < 3; i += 1) {
      await user.keyboard('{Enter}');
      fireEvent(screen.getByRole('dialog'), new Event('cancel', { cancelable: true }));
      expect(button).toHaveFocus();
    }
    // (El buscador global tiene su <dialog> siempre montado y cerrado.)
    expect(document.querySelectorAll('dialog[open]')).toHaveLength(0);
  });

  it('doble clic en el botón abre un solo diálogo', async () => {
    setup();
    const user = userEvent.setup();
    await user.dblClick(await helpButton());
    expect(screen.getAllByRole('dialog')).toHaveLength(1);
  });

  it('en francés', async () => {
    await i18n.changeLanguage('fr');
    setup();
    await userEvent
      .setup()
      .click(await screen.findByRole('button', { name: 'Aide sur les rôles' }));
    const dialog = screen.getByRole('dialog', { name: 'Ce que peut faire chaque rôle' });
    expect(within(dialog).getByRole('heading', { name: 'Comptable' })).toBeInTheDocument();
  });
});
