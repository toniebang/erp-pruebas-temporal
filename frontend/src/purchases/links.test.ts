import { describe, expect, it } from 'vitest';
import { navigationStateOf } from './links';

const state = { done: 'saved', warnings: ['Aviso', 3], session: '1:7', companyId: '1' };

describe('navigationStateOf: avisos de «guardado» en el historial', () => {
  it('los acepta si son de la misma sesión y empresa (y filtra lo que no es texto)', () => {
    expect(navigationStateOf(state, { session: '1:7', companyId: '1' })).toEqual({
      done: 'saved',
      warnings: ['Aviso'],
      session: '1:7',
      companyId: '1',
    });
  });

  it('los descarta si son de otro usuario, otra empresa, sin sesión o sin marca', () => {
    expect(navigationStateOf(state, { session: '2:8', companyId: '1' })).toBeNull();
    expect(navigationStateOf(state, { session: '1:7', companyId: '2' })).toBeNull();
    expect(navigationStateOf(state, { session: null, companyId: '1' })).toBeNull();
    expect(
      navigationStateOf({ done: 'saved', warnings: [] }, { session: '1:7', companyId: '1' }),
    ).toBeNull();
    expect(navigationStateOf(null, { session: '1:7', companyId: '1' })).toBeNull();
  });
});
