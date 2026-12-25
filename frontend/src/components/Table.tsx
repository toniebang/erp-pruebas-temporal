import type { ReactNode } from 'react';
import { Icon } from './Icon';
import styles from './Table.module.css';

export interface TableColumn<Row> {
  key: string;
  header: string;
  /** Columna numérica: alineada a la derecha, cifras tabulares, sin saltos de línea. */
  numeric?: boolean;
  render: (row: Row) => ReactNode;
}

export interface TableProps<Row> {
  caption: string;
  className?: string | undefined;
  columns: readonly TableColumn<Row>[];
  rows: readonly Row[];
  sort?: { key: string; direction: 'ascending' | 'descending'; onSort: (key: string) => void };
  rowKey: (row: Row) => string;
  /**
   * Fila de total que cierra la tabla, con doble subrayado (solo en totales reales).
   * Valores ya formateados por columna; los totales los calcula el servidor.
   */
  totals?: { label: string; values: Partial<Record<string, ReactNode>> } | undefined;
  /** Si el título de la tabla solo se anuncia a lectores de pantalla. */
  hideCaption?: boolean;
  /** Clase de una fila (p. ej. la cabecera de un asiento dentro del libro diario). */
  rowClassName?: (row: Row) => string | undefined;
}

/** Tabla con estilo de libro contable. Desplaza en horizontal dentro de su caja. */
export function Table<Row>({
  caption,
  className,
  columns,
  rows,
  rowKey,
  totals,
  hideCaption = false,
  rowClassName,
  sort,
}: TableProps<Row>) {
  const cellClass = (column: TableColumn<Row>) => (column.numeric ? styles.numeric : undefined);

  return (
    <div className={styles.scroll}>
      <table className={className ? `${styles.table} ${className}` : styles.table}>
        <caption className={hideCaption ? 'visually-hidden' : styles.caption}>{caption}</caption>
        <thead>
          <tr>
            {columns.map((column) => (
              <th
                key={column.key}
                scope="col"
                className={cellClass(column)}
                aria-sort={sort?.key === column.key ? sort.direction : undefined}
              >
                {sort ? (
                  <button
                    type="button"
                    className={styles.sort}
                    onClick={() => sort.onSort(column.key)}
                  >
                    {column.header}
                    <Icon name={sort.key === column.key ? sort.direction : 'sort'} size={14} />
                  </button>
                ) : (
                  column.header
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={rowKey(row)} className={rowClassName?.(row)}>
              {columns.map((column) => (
                <td key={column.key} className={cellClass(column)}>
                  {column.render(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
        {totals && (
          <tfoot>
            <tr className={styles.totalRow}>
              {columns.map((column, index) => {
                const value = totals.values[column.key];
                if (index === 0) {
                  return (
                    <th key={column.key} scope="row" className={styles.totalLabel}>
                      {value ?? totals.label}
                    </th>
                  );
                }
                return (
                  <td
                    key={column.key}
                    className={[cellClass(column), value !== undefined ? styles.total : '']
                      .filter(Boolean)
                      .join(' ')}
                  >
                    {value}
                  </td>
                );
              })}
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}
