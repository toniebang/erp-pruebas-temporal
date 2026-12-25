import { defined } from '../test/fakeApi';
import { describe, expect, it } from 'vitest';
import { parseAccount } from '../api/contract';
import { FakeAccounting, account, sampleChart } from '../test/fakeAccounting';
import {
  buildChartRows,
  findParentFor,
  matchesSearch,
  normalizeText,
  openBranchesTo,
  postingState,
  visibleTree,
} from './chart';

const fake = new FakeAccounting();
const toAccounts = (raws: ReturnType<typeof sampleChart>) =>
  raws.map((raw) => parseAccount(fake.serialize(raws, raw)));

describe('plan de cuentas', () => {
  it('ordena por código y calcula profundidad, subcuentas y clase', () => {
    const rows = buildChartRows(toAccounts(sampleChart()).reverse());
    expect(rows.map((r) => [r.account.code, r.depth, r.hasChildren, r.classAccount?.code])).toEqual(
      [
        ['4', 0, true, '4'],
        ['41', 1, true, '4'],
        ['411', 2, false, '4'],
        ['5', 0, true, '5'],
        ['52', 1, false, '5'],
        ['57', 1, false, '5'],
      ],
    );
  });

  it('no se cuelga con una cadena de padres circular', () => {
    const raws = [account(1, '1', 'A', { parent: 2 }), account(2, '2', 'B', { parent: 1 })];
    const rows = buildChartRows(toAccounts(raws));
    expect(rows).toHaveLength(2);
  });

  it('explica por qué una cuenta no admite asientos', () => {
    const rows = buildChartRows(toAccounts(sampleChart()));
    const state = (code: string) =>
      postingState(defined(rows.find((r) => r.account.code === code)));
    expect(state('411')).toBe('yes');
    expect(state('41')).toBe('grouping');
    expect(state('52')).toBe('inactive');
    const withChild = toAccounts([
      account(1, '6', 'G', { allows_posting: true }),
      account(2, '60', 'H', { parent: 1, allows_posting: true }),
    ]);
    expect(postingState(defined(buildChartRows(withChild)[0]))).toBe('hasChildren');
  });

  it('busca por prefijo de código o por nombre sin acentos', () => {
    const [cuenta] = toAccounts([account(1, '4711', 'Débitos diversos')]);
    expect(matchesSearch(defined(cuenta), '47')).toBe(true);
    expect(matchesSearch(defined(cuenta), '711')).toBe(false);
    expect(matchesSearch(defined(cuenta), 'DEBITOS')).toBe(true);
    expect(matchesSearch(defined(cuenta), '  ')).toBe(true);
    expect(normalizeText(' Écart ')).toBe('ecart');
  });

  it('la cuenta padre es la de prefijo más largo', () => {
    const accounts = toAccounts(sampleChart());
    expect(findParentFor(accounts, '4111')?.code).toBe('411');
    expect(findParentFor(accounts, '42')?.code).toBe('4');
    expect(findParentFor(accounts, '6')).toBeNull();
  });
});

describe('plan plegado por ramas', () => {
  const accounts = toAccounts([
    account(1, '5', 'Tesorería'),
    account(2, '52', 'Bancos', { parent: 1 }),
    account(3, '521', 'Bancos locales', { parent: 2 }),
    account(4, '5211', 'Bancos en moneda nacional', { parent: 3 }),
    account(5, '57', 'Caja', { parent: 1 }),
    account(6, '6', 'Gastos'),
  ]);
  const rows = buildChartRows(accounts);
  const codes = (branches: ReadonlyMap<string, boolean>) =>
    visibleTree(rows, branches).map((row) => row.account.code);

  it('al entrar muestra las clases y sus cuentas', () => {
    expect(codes(new Map())).toEqual(['5', '52', '57', '6']);
  });

  it('abre y cierra una rama sin tocar las demás', () => {
    expect(codes(new Map([['2', true]]))).toEqual(['5', '52', '521', '57', '6']);
    expect(codes(new Map([['1', false]]))).toEqual(['5', '6']);
    // Cerrada la clase, lo abierto dentro tampoco se ve.
    expect(
      codes(
        new Map([
          ['1', false],
          ['2', true],
        ]),
      ),
    ).toEqual(['5', '6']);
  });

  it('abre todas las ramas de las que cuelga una cuenta', () => {
    const branches = openBranchesTo(accounts, '52111', new Map([['1', false]]));
    expect(codes(branches)).toEqual(['5', '52', '521', '5211', '57', '6']);
  });
});
