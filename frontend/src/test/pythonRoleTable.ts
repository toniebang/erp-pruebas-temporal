/**
 * Lee las tablas de roles de un archivo de permisos de Python del backend
 * (`NOMBRE = (Role.X, Role.Y)` y `NOMBRE = OTRO`), para las pruebas de paridad.
 */
import type { Role } from '../api/contract';

const ROLE_NAMES: Record<string, Role> = {
  'Role.HR': 'hr',
  'Role.ADMIN': 'admin',
  'Role.ACCOUNTANT': 'accountant',
  'Role.VIEWER': 'viewer',
};

export function pythonRoleTable(source: string): Map<string, Role[]> {
  const table = new Map<string, Role[]>();
  for (const line of source.split(/\r?\n/)) {
    const tuple = /^([A-Z_]+)\s*=\s*\(([^)]*)\)/.exec(line);
    if (tuple) {
      const roles = (tuple[2] ?? '')
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean)
        .map((item) => {
          const role = ROLE_NAMES[item];
          if (!role) throw new Error(`Rol desconocido en el archivo de permisos: ${item}`);
          return role;
        });
      table.set(tuple[1] ?? '', roles);
      continue;
    }
    const alias = /^([A-Z_]+)\s*=\s*([A-Z_]+)\s*$/.exec(line);
    if (alias) {
      const target = table.get(alias[2] ?? '');
      if (target) table.set(alias[1] ?? '', target);
    }
  }
  return table;
}

export const ALL_ROLES: readonly Role[] = ['admin', 'accountant', 'viewer', 'hr'];
