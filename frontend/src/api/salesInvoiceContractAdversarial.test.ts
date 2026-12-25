/**
 * Pruebas de ataque del contrato de ventas (salesInvoiceContract.ts y documentErrors.ts):
 * errores 400 con claves heredadas del prototipo, índices de línea absurdos o tipos
 * inesperados nunca rompen ni se pegan a un campo equivocado; avisos y respuestas de
 * escritura malformadas; y las rutas solo van a la API relativa del subdominio.
 */
import { describe, expect, it } from 'vitest';
import { draftSale, issuedSale } from '../test/salesFixtures';
import { apiConfig } from './config';
import { ContractError } from './contract';
import {
  parseSalesErrors,
  parseSalesInvoiceDetail,
  parseSalesInvoiceWrite,
  parseSalesWarnings,
} from './salesInvoiceContract';
import { isSalesInvoiceId, salesInvoiceEndpoint } from './salesInvoices';

const fromJson = (text: string) => parseSalesErrors(JSON.parse(text));

describe('ataque al contrato de ventas: errores del servidor', () => {
  it('claves del prototipo («constructor», «__proto__», «toString») van a generales, no a un campo', () => {
    const errors = fromJson(
      '{"constructor":["a"],"__proto__":["b"],"toString":["c"],"hasOwnProperty":["d"]}',
    );
    expect(errors.header).toEqual({});
    expect(errors.general).toEqual(['a', 'b', 'c', 'd']);
    expect(Object.getPrototypeOf(errors.header)).toBe(Object.prototype);
  });

  it('dentro de una línea, una clave heredada va a la línea entera', () => {
    const errors = fromJson('{"lines":{"0":{"constructor":["x"],"__proto__":["y"]}}}');
    expect(errors.lines[0]).toEqual({ line: 'x y' });
  });

  it('índices de línea no numéricos, negativos o decimales se ignoran sin romper', () => {
    const errors = fromJson(
      '{"lines":{"__proto__":{"quantity":["a"]},"-1":{"quantity":["b"]},"1.5":{"quantity":["c"]},"x":{"quantity":["d"]}}}',
    );
    expect(errors.lines).toEqual({});
  });

  it('`field` con un índice de línea de 5 cifras o un campo raro: general, nunca en otra línea', () => {
    const big = parseSalesErrors({
      detail: 'Línea 99999: mal.',
      code: 'x',
      field: 'lines.99999.quantity',
    });
    expect(big.lines).toEqual({});
    expect(big.general).toEqual(['Línea 99999: mal.']);
    const weird = parseSalesErrors({ detail: 'Raro.', code: 'x', field: '__proto__' });
    expect(weird.header).toEqual({});
    expect(weird.general).toEqual(['Raro.']);
  });

  it('`field` de línea conocido va a su campo; «Línea 0:» en `detail` va a generales', () => {
    expect(
      parseSalesErrors({ detail: 'Línea 2: m', code: 'x', field: 'lines.1.unit_price' }).lines[1],
    ).toEqual({ unitPrice: 'Línea 2: m' });
    expect(parseSalesErrors({ detail: 'Línea 0: la cantidad mal.' }).general).toEqual([
      'Línea 0: la cantidad mal.',
    ]);
  });

  it.each([null, 'texto', 42, [], [['a']], { detail: 7 }, { customer: { nested: true } }])(
    'cuerpo inesperado %j: sin errores inventados y sin lanzar',
    (body) => {
      const errors = parseSalesErrors(body);
      expect(errors.header).toEqual({});
      expect(errors.lines).toEqual({});
    },
  );

  it('mensajes no textuales dentro de una lista se descartan', () => {
    const errors = parseSalesErrors({ customer: ['válido', 3, null, { a: 1 }] });
    expect(errors.header.customer).toBe('válido');
  });
});

describe('ataque al contrato de ventas: respuestas de escritura', () => {
  it('avisos sin `warning_codes`, con códigos de otro tipo o más códigos que textos: textos sin código', () => {
    expect(parseSalesWarnings({ warnings: ['a'], warning_codes: 'vat_not_included' })).toEqual([
      { code: null, message: 'a' },
    ]);
    expect(
      parseSalesWarnings({ warnings: ['a'], warning_codes: ['vat_not_included', 'x'] }),
    ).toEqual([{ code: null, message: 'a' }]);
    expect(parseSalesWarnings({ warnings: ['a'], warning_codes: [{}] })).toEqual([
      { code: null, message: 'a' },
    ]);
  });

  it('`warnings` que no es una lista: error de contrato (no se inventa un aviso)', () => {
    expect(() => parseSalesWarnings({ warnings: 'texto' })).toThrow(ContractError);
  });

  it('campos desconocidos de una versión futura del servidor se ignoran', () => {
    const result = parseSalesInvoiceWrite({
      ...issuedSale(),
      vat_total: '1000',
      future: { nested: [1, 2] },
      warnings: [],
    });
    expect(result.invoice.number).toBe('FV-2026-000001');
  });

  it.each([
    ['importe negativo en una línea', { lines: [{ ...draftSale().lines[0], amount: '-1' }] }],
    ['importe con exponente', { total: '1e5' }],
    ['importe como número JSON', { total: 150000 }],
    ['descuento de 100,01 %', { lines: [{ ...draftSale().lines[0], discount_percent: '100.01' }] }],
    ['cuenta con id 0', { lines: [{ ...draftSale().lines[0], account: 0 }] }],
    ['id con texto', { id: '501abc' }],
    ['idioma desconocido', { language: 'de' }],
  ])('borrador con %s: se rechaza', (_name, overrides) => {
    expect(() => parseSalesInvoiceDetail({ ...draftSale(), ...overrides })).toThrow();
  });
});

describe('ataque al contrato de ventas: rutas', () => {
  it.each(['0', '-1', '1.5', '1e3', '../1', '1/../../admin', '%2e%2e', ' 1', '12345678901234567'])(
    'id %j no válido: no se arma ninguna ruta',
    (id) => {
      expect(isSalesInvoiceId(id)).toBe(false);
      expect(() => salesInvoiceEndpoint(id)).toThrow();
    },
  );

  it('las rutas son relativas a la API del subdominio (sin host ni protocolo)', () => {
    for (const path of [
      salesInvoiceEndpoint('501'),
      salesInvoiceEndpoint('501', 'issue'),
      salesInvoiceEndpoint('501', 'edit'),
      salesInvoiceEndpoint('501', 'pdf'),
      apiConfig.endpoints.salesInvoices,
      apiConfig.endpoints.invoicingSettings,
    ]) {
      expect(path).not.toMatch(/^[a-z]+:|^\/\//i);
      expect(path).not.toContain('..');
    }
  });
});
