import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { IconTrash } from '@tabler/icons-react';
import { describe, expect, it, vi } from 'vitest';
import { ApiError } from '../api/client';
import { renderUi } from '../test/utils';
import { DataTable, type Column } from './DataTable';

interface Row {
  id: number;
  title: string;
  year: number;
  size: string;
}

const rows: Row[] = [
  { id: 1, title: 'The Quiet Lighthouse', year: 2019, size: '1.2 GiB' },
  { id: 2, title: 'Le Dernier Croissant', year: 2021, size: '900 MiB' },
];

const columns: Column<Row>[] = [
  { key: 'title', header: 'Title', render: (r) => r.title, sortKey: 'sortTitle', primary: true },
  { key: 'year', header: 'Year', render: (r) => r.year, sortKey: 'year' },
  { key: 'size', header: 'Size', render: (r) => r.size, lowPriority: true },
];

describe('DataTable', () => {
  it('renders a real table with scoped headers and aria-sort', async () => {
    const onSort = vi.fn();
    renderUi(<DataTable caption="Movies" columns={columns} rows={rows} rowKey={(r) => r.id} sort={{ key: 'year', direction: 'desc' }} onSort={onSort} />);
    const table = await screen.findByRole('table', { name: 'Movies' });
    const headers = within(table).getAllByRole('columnheader');
    expect(headers.map((h) => h.getAttribute('aria-sort'))).toEqual(['none', 'descending', null]);
    expect(headers[0]).toHaveAttribute('scope', 'col');
    expect(within(table).getAllByRole('row')).toHaveLength(3);
    await userEvent.click(within(headers[0]).getByRole('button', { name: /Title/ }));
    expect(onSort).toHaveBeenCalledWith('sortTitle');
  });

  it('hides columns turned off in Options', async () => {
    renderUi(<DataTable caption="Movies" columns={columns} rows={rows} rowKey={(r) => r.id} hiddenColumns={['year']} />);
    expect(await screen.findByRole('columnheader', { name: 'Size' })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Year' })).not.toBeInTheDocument();
  });

  it('selects rows and the whole page', async () => {
    const onToggle = vi.fn();
    const onTogglePage = vi.fn();
    renderUi(
      <DataTable caption="Movies" columns={columns} rows={rows} rowKey={(r) => r.id} selection={{ selected: new Set([1]), onToggle, onTogglePage }} />,
    );
    const page = await screen.findByRole('checkbox', { name: 'Select all rows on this page' });
    expect(page).toHaveProperty('indeterminate', true);
    await userEvent.click(page);
    expect(onTogglePage).toHaveBeenCalledWith(true);
    await userEvent.click(screen.getAllByRole('checkbox', { name: 'Select row' })[1]);
    expect(onToggle).toHaveBeenCalledWith(2, false);
  });

  it('runs row actions', async () => {
    const onClick = vi.fn();
    renderUi(
      <DataTable caption="Outputs" columns={columns} rows={rows} rowKey={(r) => r.id} rowActions={[{ key: 'del', label: 'Delete', icon: IconTrash, onClick, danger: true }]} />,
    );
    await userEvent.click((await screen.findAllByRole('button', { name: 'Delete' }))[1]);
    expect(onClick).toHaveBeenCalledWith(rows[1]);
  });

  it('shows the paging footer and changes page', async () => {
    const onPageChange = vi.fn();
    renderUi(
      <DataTable
        caption="Movies"
        columns={columns}
        rows={rows}
        rowKey={(r) => r.id}
        paging={{ page: 2, pageSize: 50, totalRecords: 312, onPageChange, onPageSizeChange: vi.fn() }}
      />,
    );
    expect(await screen.findByText('51–100 of 312')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Next page' }));
    expect(onPageChange).toHaveBeenCalledWith(3);
  });

  it('has loading, empty and error slots', async () => {
    const { unmount } = renderUi(<DataTable caption="Movies" columns={columns} rows={undefined} rowKey={(r) => r.id} loading />);
    expect(await screen.findByRole('status', { name: 'Loading…' })).toBeInTheDocument();
    unmount();

    const view = renderUi(<DataTable caption="Movies" columns={columns} rows={[]} rowKey={(r) => r.id} empty={<p>nothing</p>} />);
    expect(await screen.findByText('nothing')).toBeInTheDocument();
    view.unmount();

    const onRetry = vi.fn();
    renderUi(
      <DataTable caption="Movies" columns={columns} rows={undefined} rowKey={(r) => r.id} error={new ApiError(500, 'internal_error', 'x', null, 'abc123')} onRetry={onRetry} />,
    );
    expect(await screen.findByText('abc123')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(onRetry).toHaveBeenCalled();
  });

  it('renders rows as cards below sm', async () => {
    const matchMedia = window.matchMedia;
    window.matchMedia = (query: string) => ({ ...matchMedia(query), matches: query.includes('max-width') });
    try {
      renderUi(<DataTable caption="Movies" columns={columns} rows={rows} rowKey={(r) => r.id} />);
      const list = await screen.findByRole('list', { name: 'Movies' });
      expect(within(list).getAllByRole('listitem')).toHaveLength(2);
      expect(within(list).getAllByText('Year')).toHaveLength(2);
      expect(screen.queryByRole('table')).not.toBeInTheDocument();
    } finally {
      window.matchMedia = matchMedia;
    }
  });
});
