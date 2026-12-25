import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Table } from './Table';

interface Line {
  id: string;
  account: string;
  debit: string;
  credit: string;
}

const rows: Line[] = [
  { id: '1', account: '411000', debit: '1.837.500', credit: '' },
  { id: '2', account: '701000', debit: '', credit: '1.837.500' },
];

describe('Table', () => {
  it('pinta columnas, filas y la fila de total en tfoot', () => {
    render(
      <Table
        caption="Líneas"
        columns={[
          { key: 'account', header: 'Cuenta', render: (r: Line) => r.account },
          { key: 'debit', header: 'Debe', numeric: true, render: (r: Line) => r.debit },
          { key: 'credit', header: 'Haber', numeric: true, render: (r: Line) => r.credit },
        ]}
        rows={rows}
        rowKey={(r) => r.id}
        totals={{ label: 'Total', values: { debit: '1.837.500', credit: '1.837.500' } }}
      />,
    );
    const table = screen.getByRole('table', { name: 'Líneas' });
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((h) => h.textContent),
    ).toEqual(['Cuenta', 'Debe', 'Haber']);
    expect(within(table).getAllByRole('row')).toHaveLength(4);
    expect(within(table).getByRole('rowheader', { name: 'Total' })).toBeInTheDocument();
  });
});
