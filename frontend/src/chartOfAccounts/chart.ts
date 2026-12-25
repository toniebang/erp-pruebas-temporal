/**
 * Plan de cuentas en la interfaz: jerarquía, búsqueda y cuenta padre. Solo presenta
 * lo que da el servidor; las reglas (jerarquía, activación) las aplica el backend.
 */
import type { Account } from '../api/contract';

export interface ChartRow {
  account: Account;
  /** 0 para las cuentas sin padre (clases). */
  depth: number;
  hasChildren: boolean;
  /** Cuenta de clase (sin padre) de la que cuelga, si existe. */
  classAccount: Account | null;
}

export type ActiveFilter = 'all' | 'active' | 'inactive';

/** Profundidad máxima que se indenta; más allá, se alinea con el último nivel. */
export const MAX_INDENT_DEPTH = 6;

/**
 * Filas en orden de código (el orden de texto pone cada subcuenta tras su padre: 4,
 * 41, 411, 42…), con su profundidad según la cadena de padres.
 */
export function buildChartRows(accounts: readonly Account[]): ChartRow[] {
  const byId = new Map(accounts.map((account) => [account.id, account]));
  const parents = new Set(accounts.map((account) => account.parentId).filter((id) => id !== null));
  const sorted = [...accounts].sort((a, b) => (a.code < b.code ? -1 : a.code > b.code ? 1 : 0));
  return sorted.map((account) => {
    let depth = 0;
    let root = account;
    const seen = new Set<string>([account.id]);
    for (let parent = parentOf(account, byId); parent; parent = parentOf(parent, byId)) {
      if (seen.has(parent.id)) break; // datos incoherentes: no colgar la pantalla
      seen.add(parent.id);
      depth += 1;
      root = parent;
    }
    return {
      account,
      depth,
      hasChildren: parents.has(account.id),
      classAccount: root.id === account.id && account.parentId !== null ? null : root,
    };
  });
}

function parentOf(account: Account, byId: Map<string, Account>): Account | undefined {
  return account.parentId === null ? undefined : byId.get(account.parentId);
}

/** Con más cuentas que estas, el plan se abre plegado por las cuentas de dos cifras. */
export const FOLD_FROM = 100;

/** Ramas que la persona ha abierto (true) o cerrado (false); las demás, como al entrar. */
export type BranchState = ReadonlyMap<string, boolean>;

/** Al entrar se ven las clases y sus cuentas; el resto se despliega. */
export function isBranchOpen(row: ChartRow, branches: BranchState): boolean {
  return branches.get(row.account.id) ?? row.depth === 0;
}

/** Filas visibles con el plan plegado. `rows` está en orden de código (padre antes que hija). */
export function visibleTree(rows: readonly ChartRow[], branches: BranchState): ChartRow[] {
  const visible: ChartRow[] = [];
  let hiddenBelow = Infinity;
  for (const row of rows) {
    if (row.depth > hiddenBelow) continue;
    hiddenBelow = Infinity;
    visible.push(row);
    if (row.hasChildren && !isBranchOpen(row, branches)) hiddenBelow = row.depth;
  }
  return visible;
}

/** Abre las ramas de las que cuelga `code`, para que se vea la cuenta. */
export function openBranchesTo(
  accounts: readonly Account[],
  code: string,
  branches: BranchState,
): BranchState {
  const next = new Map(branches);
  for (const account of accounts) {
    if (account.code !== code && code.startsWith(account.code)) next.set(account.id, true);
  }
  return next;
}

/** Minúsculas y sin acentos, para buscar «credito» y encontrar «Crédito». */
export function normalizeText(text: string): string {
  return text
    .normalize('NFD')
    .replace(/\p{Diacritic}/gu, '')
    .toLowerCase()
    .trim();
}

/** Coincide si el código empieza por lo buscado o el nombre lo contiene. */
export function matchesSearch(account: Account, query: string): boolean {
  const needle = normalizeText(query);
  if (needle === '') return true;
  return account.code.startsWith(needle) || normalizeText(account.name).includes(needle);
}

export function matchesActiveFilter(account: Account, filter: ActiveFilter): boolean {
  if (filter === 'active') return account.isActive;
  if (filter === 'inactive') return !account.isActive;
  return true;
}

/**
 * Cuenta de la que colgaría una cuenta nueva con `code`: la existente con el prefijo
 * más largo (misma regla que `_longest_prefix_account` del backend). Solo orienta al
 * usuario; el backend decide.
 */
export function findParentFor(accounts: readonly Account[], code: string): Account | null {
  const byCode = new Map(accounts.map((account) => [account.code, account]));
  for (let length = code.length - 1; length > 0; length -= 1) {
    const candidate = byCode.get(code.slice(0, length));
    if (candidate) return candidate;
  }
  return null;
}

export type PostingState = 'yes' | 'inactive' | 'grouping' | 'hasChildren';

/** Por qué una cuenta admite o no asientos, en el orden de la regla del backend. */
export function postingState(row: ChartRow): PostingState {
  if (row.account.acceptsEntries) return 'yes';
  if (!row.account.isActive) return 'inactive';
  if (!row.account.allowsPosting) return 'grouping';
  return 'hasChildren';
}
