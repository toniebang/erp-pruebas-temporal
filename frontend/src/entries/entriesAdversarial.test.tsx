/**
 * Pruebas adversariales de las pantallas de asientos (alta, detalle y reversión):
 * cuadre y líneas, cuentas y terceros, errores del backend, envíos dobles, permisos y
 * borrador. Los defectos encontrados van con `it.fails` y una nota «DEFECTO».
 */
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { queryKeys } from '../data/queryKeys';
import i18n from '../i18n';
import { entriesWorld } from '../test/entryFixtures';
import { defined, json, meBody, type RecordedRequest } from '../test/fakeApi';
import { callsTo, type ExtraRoutes, renderEntries } from '../test/renderEntries';
import { emptyEntryForm, emptyLine, type EntryFormValues } from './entryForm';

type User = ReturnType<typeof userEvent.setup>;

const POSTS = (requests: RecordedRequest[]) => callsTo(requests, '/accounting/entries/', 'POST');
async function wait(ms: number) {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, ms));
  });
}

async function open(
  world = entriesWorld(),
  company: '1' | '2' | '3' = '1',
  extra: ExtraRoutes = {},
) {
  const view = renderEntries(world, '/entries/new', company, extra);
  await screen.findByRole('heading', { level: 1, name: 'Nuevo asiento' });
  await screen.findByRole('option', { name: 'OD — Operaciones diversas' });
  const user = userEvent.setup();
  return { ...view, user, world };
}

const accountInput = (line: number) =>
  screen.getByRole('combobox', { name: `Cuenta de la línea ${String(line)}` });
const partyInput = (line: number) =>
  screen.queryByRole('combobox', { name: `Tercero de la línea ${String(line)}` });
const debit = (line: number) => screen.getByLabelText(`Debe de la línea ${String(line)}`);
const credit = (line: number) => screen.getByLabelText(`Haber de la línea ${String(line)}`);
const listOf = (input: HTMLElement) =>
  defined(document.getElementById(defined(input.getAttribute('aria-controls'))));

async function pickAccount(user: User, line: number, text: string, option: RegExp) {
  const input = accountInput(line);
  await user.click(input);
  await user.clear(input);
  await user.type(input, text);
  await user.click(within(listOf(input)).getByRole('option', { name: option }));
}

async function pickParty(user: User, line: number, text: string, option: RegExp) {
  const input = defined(partyInput(line));
  await user.click(input);
  await user.type(input, text);
  await user.click(await within(listOf(input)).findByRole('option', { name: option }));
}

async function fillCash(user: User, amount = '500000') {
  await user.selectOptions(screen.getByLabelText('Diario'), 'OD — Operaciones diversas');
  fireEvent.change(screen.getByLabelText('Justificante'), { target: { value: 'TK-99' } });
  fireEvent.change(screen.getByLabelText('Concepto'), { target: { value: 'Venta al contado' } });
  await pickAccount(user, 1, '57', /^57 Caja/);
  await user.type(debit(1), amount);
  await pickAccount(user, 2, '701', /^701/);
  await user.type(credit(2), amount);
}

async function openConfirm(user: User) {
  await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
  return within(await screen.findByRole('dialog', { name: 'Contabilizar el asiento' }));
}

async function postOnce(user: User) {
  const dialog = await openConfirm(user);
  await user.click(dialog.getByRole('button', { name: 'Contabilizar asiento' }));
}

/** Respuesta fija a los POST del alta; los GET van al falso. */
function postReturns(
  world: ReturnType<typeof entriesWorld>,
  respond: (n: number, r: RecordedRequest) => Response,
) {
  const routes = world.entries.routes();
  let n = 0;
  return {
    '/accounting/entries/': (request: RecordedRequest) => {
      if (request.method !== 'POST') return defined(routes['/accounting/entries/'])(request);
      n += 1;
      return respond(n, request);
    },
  };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-09T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') {
    await act(async () => {
      await i18n.changeLanguage('es');
    });
  }
});

// ------------------------------------------------------------------------ cuadre

describe('Alta: cuadre y líneas', () => {
  it('quitar una línea con importe y añadir otra actualiza los totales y el cuadre', async () => {
    const { user } = await open();
    await fillCash(user, '1000');
    expect(screen.getByText('Debe y Haber cuadran.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Añadir línea' }));
    await pickAccount(user, 3, '57', /^57 Caja/);
    await user.type(debit(3), '250');
    expect(
      screen.getByText('Descuadre de 250 XAF: el Debe suma 1.250 y el Haber 1.000.'),
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Quitar la línea 1' }));
    expect(
      screen.getByText('Descuadre de 750 XAF: el Debe suma 250 y el Haber 1.000.'),
    ).toBeInTheDocument();
    // Con dos líneas no se puede quitar ninguna (mínimo de un asiento).
    expect(screen.getByRole('button', { name: 'Quitar la línea 1' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Quitar la línea 2' })).toBeDisabled();
    // La línea que queda conserva su importe en su sitio (no se desplaza el de otra fila).
    expect(credit(1)).toHaveValue('1.000');
    expect(debit(2)).toHaveValue('250');
  });

  it('importes con decimales en XAF, negativos o con exponente: nunca llegan al servidor', async () => {
    const { user, requests } = await open();
    await fillCash(user, '1000');
    for (const bad of ['1000,5', '-1000', '1e3', '0x3E8', '١٠٠٠']) {
      await user.clear(credit(2));
      await user.type(credit(2), bad);
      await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(debit(2)).toHaveAttribute('aria-invalid', 'true');
    }
    expect(POSTS(requests)).toHaveLength(0);
  });

  it('una línea con Debe y Haber a cero no se envía aunque el total cuadre a cero', async () => {
    const { user, requests } = await open();
    await fillCash(user, '0');
    await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(debit(1)).toHaveAccessibleDescription('Escribe un importe en el Debe o en el Haber.');
    expect(POSTS(requests)).toHaveLength(0);
  });

  it('18 cifras en cada lado: totales exactos en pantalla, sin redondeo', async () => {
    const { user } = await open();
    await fillCash(user, '999999999999999999');
    await user.click(screen.getByRole('button', { name: 'Añadir línea' }));
    await pickAccount(user, 3, '57', /^57 Caja/);
    await user.type(debit(3), '999999999999999999');
    // Debe 1.999.999.999.999.999.998 (19 cifras): exacto; descuadre de 18 nueves.
    expect(
      screen.getByText(
        'Descuadre de 999.999.999.999.999.999 XAF: el Debe suma 1.999.999.999.999.999.998 y el Haber 999.999.999.999.999.999.',
      ),
    ).toBeInTheDocument();
  });

  it(
    // Corregido (antes DEFECTO BAJA, `it.fails`).
    // DEFECTO (BAJA): «Añadir línea» se desactiva con 500 líneas, pero Ctrl Intro llama a
    // addLine() sin comprobar el máximo (NewEntryPage.tsx:141 y :199) y añade la 501.
    'Ctrl Intro no añade la línea 501',
    async () => {
      const world = entriesWorld();
      const view = renderEntries(world, '/entries');
      await screen.findByRole('table', { name: 'Asientos de la empresa' });
      const values: EntryFormValues = {
        ...emptyEntryForm('2026-12-09'),
        lines: Array.from({ length: 500 }, () => emptyLine()),
      };
      view.services.queryClient.setQueryData(queryKeys.entryDraft('1'), {
        values,
        idempotencyKeys: new Map(),
      });
      await userEvent.setup().click(screen.getByRole('button', { name: 'Nuevo asiento' }));
      await screen.findByRole('heading', { level: 1, name: 'Nuevo asiento' });
      expect(screen.getByRole('button', { name: 'Añadir línea' })).toBeDisabled();
      fireEvent.keyDown(screen.getByLabelText('Justificante'), { key: 'Enter', ctrlKey: true });
      expect(
        screen.queryByRole('combobox', { name: 'Cuenta de la línea 501' }),
      ).not.toBeInTheDocument();
    },
    60_000,
  );
});

// ---------------------------------------------------------------- cuentas y terceros

describe('Alta: cuentas y terceros', () => {
  it('las cuentas de agrupación y desactivadas nunca aparecen, ni con lista vacía ni escribiendo su código', async () => {
    const { user } = await open();
    const input = accountInput(1);
    await user.click(input);
    const codesOf = () =>
      within(listOf(input))
        .queryAllByRole('option')
        .map((o) => o.textContent.split(' ')[0]);
    expect(codesOf()).toEqual(['411', '57', '701']);
    for (const code of ['4', '41', '5', '52', '7']) {
      await user.clear(input);
      await user.type(input, code);
      expect(codesOf().every((c) => ['411', '57', '701'].includes(c ?? ''))).toBe(true);
    }
  });

  it('búsqueda de cuentas con caracteres especiales, bidi y muy larga: sin error, sin coincidencias', async () => {
    const { user } = await open();
    const input = accountInput(1);
    await user.click(input);
    for (const text of ['(', '.*', '[a-z]+', '\\', '‮411', '%_', 'x'.repeat(2000)]) {
      fireEvent.change(input, { target: { value: text } });
      expect(
        within(listOf(input)).getByText('Ninguna cuenta que admita asientos coincide.'),
      ).toBeInTheDocument();
    }
    await user.clear(input);
  });

  it('el tercero se borra al cambiar a una cuenta sin tercero y no reaparece al volver a la 411', async () => {
    const { user } = await open();
    await pickAccount(user, 1, '411', /^411/);
    await pickParty(user, 1, 'Constru', /^CLI001/);
    expect(partyInput(1)).toHaveValue('CLI001 Construcciones Malabo SA');
    await pickAccount(user, 1, '57', /^57 Caja/);
    expect(partyInput(1)).not.toBeInTheDocument();
    await pickAccount(user, 1, '411', /^411/);
    expect(partyInput(1)).toHaveValue('');
  });

  it('escribir en la cuenta (sin elegir) borra cuenta y tercero; el envío no lleva el tercero viejo', async () => {
    const { user, requests } = await open();
    await pickAccount(user, 1, '411', /^411/);
    await pickParty(user, 1, 'Constru', /^CLI001/);
    await user.type(accountInput(1), 'x');
    expect(partyInput(1)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Contabilizar asiento' }));
    expect(accountInput(1)).toHaveAccessibleDescription(
      'Elige una cuenta de la lista (escribe el código o el nombre y selecciónala).',
    );
    expect(POSTS(requests)).toHaveLength(0);
  });

  it('búsqueda de terceros con comodines, bidi y 1.000 caracteres: la petición lleva un término acotado y sin caracteres de control', async () => {
    const { user, requests } = await open();
    await pickAccount(user, 1, '411', /^411/);
    const input = defined(partyInput(1));
    await user.click(input);
    fireEvent.change(input, { target: { value: `%_*‮\u0000${'a'.repeat(1000)}` } });
    expect(await within(listOf(input)).findByText('Ningún tercero activo coincide.')).toBeVisible();
    const searches = callsTo(requests, '/parties/')
      .map((r) => new URL(r.url, 'http://x').searchParams.get('search'))
      .filter((s): s is string => s !== null);
    const last = defined(searches.at(-1));
    expect(last).not.toContain('\u0000');
    expect(last.length).toBeLessThanOrEqual(200);
    // Solo terceros activos.
    const partyCalls = callsTo(requests, '/parties/');
    expect(partyCalls.length).toBeGreaterThan(0);
    expect(partyCalls.every((r) => r.url.includes('is_active=true'))).toBe(true);
  });
});

// ---------------------------------------------------------- errores del backend

describe('Alta: errores del backend', () => {
  it(
    // Corregido (antes DEFECTO MEDIA, `it.fails`).
    // DEFECTO (MEDIA): un error del servidor para una línea que no existe en pantalla
    // («Línea 9: …» con 2 líneas, o `lines: {"5": …}`) se cuenta en «Hay 1 error» pero no
    // se muestra en ningún sitio: entryContract.ts:416-419 lo guarda en `lines[8]`,
    // NewEntryPage.tsx:117-121 lo mezcla con las líneas y EntryLinesEditor solo pinta las
    // filas existentes; el aviso (`generalOnly`, NewEntryPage.tsx:48) solo lleva los
    // generales. El usuario ve «Hay 1 error» y nada más.
    '«Línea N» fuera de rango: el mensaje del servidor se ve',
    async () => {
      const world = entriesWorld();
      const { user } = await open(
        world,
        '1',
        postReturns(world, () =>
          json({ detail: 'Línea 9: la cuenta 999 no existe en esta empresa.' }, 400),
        ),
      );
      await fillCash(user);
      await postOnce(user);
      expect(
        await screen.findByText(/la cuenta 999 no existe en esta empresa/),
      ).toBeInTheDocument();
    },
  );

  // Corregido (antes `it.fails`).
  it('índice de `lines` fuera de rango ({"lines": {"5": …}}): el mensaje se ve', async () => {
    const world = entriesWorld();
    const { user } = await open(
      world,
      '1',
      postReturns(world, () =>
        json({ lines: { '5': { account: ['La cuenta no existe.'] } } }, 400),
      ),
    );
    await fillCash(user);
    await postOnce(user);
    expect(await screen.findByText(/La cuenta no existe\./)).toBeInTheDocument();
  });

  it('«Línea 0: …» (índice -1) tampoco rompe la pantalla', async () => {
    const world = entriesWorld();
    const { user } = await open(
      world,
      '1',
      postReturns(world, () => json({ detail: 'Línea 0: rara.' }, 400)),
    );
    await fillCash(user);
    await postOnce(user);
    expect(await screen.findByText('No se ha podido contabilizar el asiento.')).toBeInTheDocument();
    expect(debit(1)).toHaveValue('500.000');
  });

  it('400 por campo de línea y de cabecera: cada mensaje junto a su campo', async () => {
    const world = entriesWorld();
    const { user } = await open(
      world,
      '1',
      postReturns(world, () =>
        json(
          {
            journal: ['El diario no existe.'],
            lines: {
              '1': {
                credit: ['Importe no válido: solo dígitos.'],
                party: ['El tercero no existe.'],
              },
            },
          },
          400,
        ),
      ),
    );
    await fillCash(user);
    await postOnce(user);
    await waitFor(() =>
      expect(screen.getByLabelText('Diario')).toHaveAccessibleDescription(/El diario no existe\./),
    );
    expect(debit(2)).toHaveAccessibleDescription(/Importe no válido: solo dígitos\./);
    expect(credit(2)).toHaveAttribute('aria-invalid', 'true');
  });

  it('mensaje desconocido o campo desconocido: se muestra en el aviso general', async () => {
    const world = entriesWorld();
    const { user } = await open(
      world,
      '1',
      postReturns(world, () =>
        json({ detail: 'Mensaje nuevo que nadie conoce.', currency: ['Campo no permitido.'] }, 400),
      ),
    );
    await fillCash(user);
    await postOnce(user);
    expect(await screen.findByText(/Mensaje nuevo que nadie conoce\./)).toBeInTheDocument();
    expect(screen.getByText(/Campo no permitido\./)).toBeInTheDocument();
  });

  it.each([
    [409, /Hay otra petición con la misma clave/],
    [429, /Demasiadas operaciones seguidas/],
    [503, /El servidor está ocupado/],
  ] as const)('%i conserva el borrador sin reintentos automáticos', async (status, text) => {
    const world = entriesWorld();
    const view = await open(
      world,
      '1',
      postReturns(world, () =>
        json(
          {
            detail:
              'Hay otra petición con la misma clave Idempotency-Key en curso. Espera unos segundos y repítela para obtener su resultado.',
          },
          status,
          { 'Retry-After': '1' },
        ),
      ),
    );
    await fillCash(view.user);
    await postOnce(view.user);
    expect(await screen.findByText(text)).toBeInTheDocument();
    await wait(1300);
    expect(POSTS(view.requests)).toHaveLength(1);
    expect(debit(1)).toHaveValue('500.000');
  });

  it(
    // Corregido (antes DEFECTO MEDIA, `it.fails`).
    // DEFECTO (MEDIA): el 409 de idempotencia («otra petición con la misma clave en
    // curso») se muestra con el texto genérico de `conflict`: «Otro usuario ha cambiado
    // estos datos a la vez. Vuelve a cargar la pantalla…». Recargar borra el borrador y
    // sus claves (useEntryDraft.ts: «se borra al recargar»), y el siguiente envío lleva
    // una clave nueva: si la primera petición termina, el asiento queda duplicado.
    'el 409 de idempotencia no pide recargar la pantalla',
    async () => {
      const world = entriesWorld();
      const { user } = await open(
        world,
        '1',
        postReturns(world, () =>
          json({ detail: 'Hay otra petición con la misma clave Idempotency-Key en curso.' }, 409, {
            'Retry-After': '5',
          }),
        ),
      );
      await fillCash(user);
      await postOnce(user);
      await screen.findByText('No se ha podido contabilizar el asiento.');
      expect(screen.queryByText(/Vuelve a cargar la pantalla/)).not.toBeInTheDocument();
    },
  );

  it(
    // Corregido (antes DEFECTO BAJA, `it.fails`).
    // DEFECTO (BAJA): tras un 422 («la clave ya se usó con otra petición; usa una clave
    // nueva») el formulario sigue usando la misma clave para el mismo contenido
    // (NewEntryPage.tsx:164-168 solo la borra al contabilizar): reintentar da 422 para
    // siempre y el usuario no puede contabilizar ese asiento sin cambiar algo.
    'tras un 422 de idempotencia el reintento lleva una clave nueva',
    async () => {
      const world = entriesWorld();
      const routes = world.entries.routes();
      const { user, requests } = await open(
        world,
        '1',
        postReturns(world, (n, request) =>
          n === 1
            ? json(
                {
                  detail:
                    'La clave Idempotency-Key ya se usó en las últimas 24 horas con una petición distinta.',
                },
                422,
              )
            : defined(routes['/accounting/entries/'])(request),
        ),
      );
      await fillCash(user);
      await postOnce(user);
      await screen.findByText('No se ha podido contabilizar el asiento.');
      await postOnce(user);
      const keys = POSTS(requests).map((r) => r.headers['idempotency-key']);
      expect(keys).toHaveLength(2);
      expect(keys[0]).not.toBe(keys[1]);
    },
  );
});

// --------------------------------------------------------------- envíos dobles

describe('Alta: envíos dobles', () => {
  it('doble clic en «Contabilizar» del diálogo: un solo asiento creado', async () => {
    const world = entriesWorld();
    const { user, requests } = await open(world);
    await fillCash(user);
    const dialog = await openConfirm(user);
    const confirm = dialog.getByRole('button', { name: 'Contabilizar asiento' });
    act(() => {
      fireEvent.click(confirm);
      fireEvent.click(confirm);
    });
    await screen.findByRole('heading', { level: 1, name: /^Asiento OD-2026-/ });
    const keys = POSTS(requests).map((r) => r.headers['idempotency-key']);
    expect(new Set(keys).size).toBe(1);
    expect(
      world.entries.entriesOf('1').filter((e) => e.document_reference === 'TK-99'),
    ).toHaveLength(1);
  });

  it(
    // Corregido (antes DEFECTO BAJA, `it.fails`).
    // DEFECTO (BAJA): `post()` (NewEntryPage.tsx:160-161) se protege con
    // `mutation.isPending`, que no cambia hasta el siguiente render: dos clics seguidos
    // mandan dos POST (con la misma clave, así que el servidor no duplica, pero el segundo
    // puede recibir 409 «en curso» y mostrar un error aunque el asiento se haya creado).
    // La reversión sí usa `useSubmitGuard`.
    'doble clic en «Contabilizar» del diálogo: un solo POST',
    async () => {
      const { user, requests } = await open();
      await fillCash(user);
      const dialog = await openConfirm(user);
      const confirm = dialog.getByRole('button', { name: 'Contabilizar asiento' });
      act(() => {
        fireEvent.click(confirm);
        fireEvent.click(confirm);
      });
      await screen.findByRole('heading', { level: 1, name: /^Asiento OD-2026-/ });
      expect(POSTS(requests)).toHaveLength(1);
    },
  );

  it('Ctrl S repetido solo abre un diálogo y no envía nada', async () => {
    const { user, requests } = await open();
    await fillCash(user);
    await act(() => {
      for (let i = 0; i < 5; i += 1) {
        fireEvent.keyDown(window, { key: 's', ctrlKey: true });
      }
      // Esperar a que React procese el cambio de foco al abrir el diálogo.
      return Promise.resolve();
    });
    expect(await screen.findAllByRole('dialog')).toHaveLength(1);
    fireEvent(screen.getByRole('dialog'), new Event('cancel', { cancelable: true }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(credit(2)).toHaveFocus();
    expect(POSTS(requests)).toHaveLength(0);
  });

  // Corregido (antes DEFECTO ALTA, `it.fails`): el borrador guarda el valor canónico y
  // el texto con formato es solo para mostrar.
  it('cambiar el idioma no cambia los importes enviados', async () => {
    const { user, requests } = await open();
    await fillCash(user, '1000');
    await user.click(screen.getByLabelText('Justificante')); // sale del importe: «1.000»
    expect(credit(2)).toHaveValue('1.000');
    await act(async () => {
      await i18n.changeLanguage('fr');
    });
    fireEvent.keyDown(window, { key: 's', ctrlKey: true });
    const dialog = within(await screen.findByRole('dialog'));
    await user.click(dialog.getByRole('button', { name: 'Comptabiliser l’écriture' }));
    await waitFor(() => expect(POSTS(requests)).toHaveLength(1));
    const body = JSON.parse(defined(POSTS(requests)[0]).body ?? '') as {
      lines: { debit?: string; credit?: string }[];
    };
    expect(body.lines.map((l) => l.debit ?? l.credit)).toEqual(['1000', '1000']);
  });
});

describe('Alta: cambio de idioma en una empresa en EUR', () => {
  it('«1.500,50» escrito en español se envía como 1500.5 aunque se cambie a francés', async () => {
    const world = entriesWorld({ '1': 'admin', '2': 'admin', '3': 'accountant' });
    const view = renderEntries(world, '/entries/new', '2', {
      '/me/': () => json(meBody('2', 'admin')),
    });
    await screen.findByRole('heading', { level: 1, name: 'Nuevo asiento' });
    await screen.findByRole('option', { name: 'OD — Opérations diverses' });
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText('Diario'), 'OD — Opérations diverses');
    await user.type(screen.getByLabelText('Justificante'), 'T-2');
    await user.type(screen.getByLabelText('Concepto'), 'Venta');
    await pickAccount(user, 1, '57', /^57 Caja/);
    await user.type(debit(1), '1.500,50');
    await pickAccount(user, 2, '701', /^701/);
    await user.type(credit(2), '1500,5');
    await user.click(screen.getByLabelText('Justificante'));
    expect(debit(1)).toHaveValue('1.500,50');
    await act(async () => {
      await i18n.changeLanguage('fr');
    });
    expect(screen.getByLabelText('Débit de la ligne 1')).toHaveValue('1 500,50');
    fireEvent.keyDown(window, { key: 's', ctrlKey: true });
    const dialog = within(await screen.findByRole('dialog'));
    await user.click(dialog.getByRole('button', { name: 'Comptabiliser l’écriture' }));
    await waitFor(() => expect(POSTS(view.requests)).toHaveLength(1));
    const body = JSON.parse(defined(POSTS(view.requests)[0]).body ?? '') as {
      lines: { debit?: string; credit?: string }[];
    };
    expect(body.lines.map((l) => l.debit ?? l.credit)).toEqual(['1500.5', '1500.5']);
  });
});

// ------------------------------------------------------------ permisos y borrador

describe('Permisos y borrador', () => {
  it('lector: Ctrl S en la URL de alta no hace nada; sin «Revertir asiento» en el detalle', async () => {
    const { requests } = renderEntries(entriesWorld(), '/entries/new', '2');
    await screen.findByText('Tu rol no permite registrar asientos en esta empresa.');
    fireEvent.keyDown(window, { key: 's', ctrlKey: true });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(POSTS(requests)).toHaveLength(0);
    expect(callsTo(requests, '/accounting/journals/')).toHaveLength(0);
  });

  it('el borrador y sus claves se borran al cerrar sesión y no llegan al siguiente usuario', async () => {
    const world = entriesWorld();
    let me = { id: 7, email: 'ana@example.com', full_name: 'Ana Nguema' };
    const { user, services } = await open(world, '1', {
      '/auth/logout/': () => new Response(null, { status: 204 }),
      '/auth/login/': () => json({ access: 'B1' }),
      '/me/': () =>
        json({
          ...me,
          company: { id: 1, name: 'Alfa SA', subdomain: 'alfa', base_currency: 'XAF' },
          role: 'admin',
        }),
    });
    await fillCash(user);
    expect(services.queryClient.getQueryData(queryKeys.entryDraft('1'))).toBeDefined();
    await user.click(screen.getByRole('button', { name: 'Cerrar sesión' }));
    await user.click(screen.getByRole('button', { name: 'Sí, cerrar sesión' }));
    await screen.findByRole('heading', { name: 'Acceder' });
    expect(services.queryClient.getQueryData(queryKeys.entryDraft('1'))).toBeUndefined();

    me = { id: 8, email: 'bea@example.com', full_name: 'Bea Obiang' };
    await user.type(screen.getByLabelText('Correo electrónico'), 'bea@example.com');
    await user.type(screen.getByLabelText('Contraseña'), 'buena');
    await user.click(screen.getByRole('button', { name: 'Acceder' }));
    await user.click(await screen.findByRole('link', { name: 'Asientos' }));
    await user.click(await screen.findByRole('button', { name: 'Nuevo asiento' }));
    await screen.findByRole('heading', { level: 1, name: 'Nuevo asiento' });
    expect(screen.getByLabelText('Justificante')).toHaveValue('');
    expect(debit(1)).toHaveValue('');
  });
});

// ------------------------------------------------------------------- reversión

describe('Reversión: casos límite', () => {
  async function openDialog(extra: ExtraRoutes = {}, world = entriesWorld()) {
    const view = renderEntries(world, '/entries/4', '1', extra);
    await screen.findByRole('heading', { level: 1, name: 'Asiento OD-2026-000003' });
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Revertir asiento' }));
    const dialog = within(await screen.findByRole('dialog'));
    return { ...view, user, dialog, world };
  }
  const reversePosts = (requests: RecordedRequest[]) =>
    callsTo(requests, '/accounting/entries/4/reverse/', 'POST');

  it('fecha igual a la del original: se admite y se envía', async () => {
    const { user, dialog, requests } = await openDialog();
    fireEvent.change(dialog.getByLabelText('Fecha de la reversión'), {
      target: { value: '2026-04-20' },
    });
    await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
    expect(await screen.findByText(/revertido con el asiento OD-2026-000004/)).toBeInTheDocument();
    expect(JSON.parse(defined(reversePosts(requests)[0]).body ?? '')).toMatchObject({
      date: '2026-04-20',
    });
  });

  it('a las 23:30 UTC ya es mañana en Malabo: esa fecha se admite y la siguiente no', async () => {
    vi.setSystemTime(new Date('2026-12-09T23:30:00Z'));
    const { user, dialog, requests } = await openDialog();
    fireEvent.change(dialog.getByLabelText('Fecha de la reversión'), {
      target: { value: '2026-12-11' },
    });
    await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
    expect(
      dialog.getByText('La fecha no puede ser posterior a hoy (10/12/2026).'),
    ).toBeInTheDocument();
    expect(reversePosts(requests)).toHaveLength(0);
    fireEvent.change(dialog.getByLabelText('Fecha de la reversión'), {
      target: { value: '2026-12-10' },
    });
    await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
    expect(await screen.findByText(/revertido con el asiento OD-2026-000004/)).toBeInTheDocument();
  });

  it('fechas imposibles (30 de febrero, año 0000): error sin petición', async () => {
    const { user, dialog, requests } = await openDialog();
    for (const value of ['2026-02-30', '0000-01-01']) {
      fireEvent.change(dialog.getByLabelText('Fecha de la reversión'), { target: { value } });
      await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
      expect(dialog.getByLabelText('Fecha de la reversión')).toHaveAttribute(
        'aria-invalid',
        'true',
      );
    }
    expect(reversePosts(requests)).toHaveLength(0);
  });

  it('403 del servidor (rol retirado entretanto): aviso en el diálogo, sin reintentos', async () => {
    const { user, dialog, requests } = await openDialog({
      '/accounting/entries/*/*/': () =>
        json({ detail: 'No tienes permiso para realizar esta acción.' }, 403),
    });
    fireEvent.change(dialog.getByLabelText('Fecha de la reversión'), {
      target: { value: '2026-12-01' },
    });
    await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
    expect(
      await dialog.findByText('Tu rol no permite esta acción en esta empresa.'),
    ).toBeInTheDocument();
    await wait(300);
    expect(reversePosts(requests)).toHaveLength(1);
    expect(dialog.getByRole('button', { name: 'Revertir asiento' })).toBeEnabled();
  });

  it('el asiento ya fue revertido por otro usuario: el servidor lo rechaza y se ve el motivo', async () => {
    const world = entriesWorld();
    const { user, dialog } = await openDialog({}, world);
    // Otro usuario lo revierte mientras el diálogo está abierto.
    const original = defined(world.entries.entriesOf('1').find((e) => e.id === 4));
    original.reversed_by = 3;
    original.reversed_by_number = 'OD-2026-000002';
    fireEvent.change(dialog.getByLabelText('Fecha de la reversión'), {
      target: { value: '2026-12-01' },
    });
    await user.click(dialog.getByRole('button', { name: 'Revertir asiento' }));
    expect(await dialog.findByText('No se ha podido contabilizar el asiento.')).toBeInTheDocument();
    // El motivo concreto del servidor, no solo el título genérico.
    expect(dialog.getByText(/ya está revertido./)).toBeInTheDocument();
    expect(world.entries.entriesOf('1').filter((e) => e.reversal_of === 4)).toHaveLength(0);
  });

  it('doble envío del diálogo (dos submit seguidos): un solo POST y una sola reversión', async () => {
    const { dialog, requests, world } = await openDialog();
    fireEvent.change(dialog.getByLabelText('Fecha de la reversión'), {
      target: { value: '2026-12-01' },
    });
    const form = defined(dialog.getByRole('button', { name: 'Revertir asiento' }).closest('form'));
    act(() => {
      fireEvent.submit(form);
      fireEvent.submit(form);
    });
    expect(await screen.findByText(/revertido con el asiento OD-2026-000004/)).toBeInTheDocument();
    expect(reversePosts(requests)).toHaveLength(1);
    expect(world.entries.entriesOf('1').filter((e) => e.reversal_of === 4)).toHaveLength(1);
  });
});
