import React, { useState, useMemo } from 'react';
import { ArrowDown, ArrowUp, Check, ChevronLeft, ChevronRight, Copy, Download, Search } from 'lucide-react';
import { ParsedTableData } from '../utils/reportParser';
import { parseNumericValue } from '../utils/numbers';

interface DataTableProps {
  data: ParsedTableData;
  title?: string;
}

function sentenceCase(header: string) {
  const text = header.replace(/_/g, ' ').trim().toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

const ToolButton: React.FC<React.ButtonHTMLAttributes<HTMLButtonElement>> = (props) => (
  <button
    type="button"
    {...props}
    className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-meta text-fg-muted hover:bg-surface-2 hover:text-fg"
  />
);

export const DataTable: React.FC<DataTableProps> = ({ data, title }) => {
  const [sortKey, setSortKey] = useState<string | null>(null);
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('asc');
  const [searchQuery, setSearchQuery] = useState('');
  const [pageSize, setPageSize] = useState<number>(10);
  const [currentPage, setCurrentPage] = useState(1);
  const [copied, setCopied] = useState(false);

  // Keep hooks unconditional: default to empty data before the empty-state guard.
  const headers = data?.headers ?? [];
  const rows = data?.rows ?? [];

  const handleSort = (header: string) => {
    if (sortKey === header) {
      if (sortDir === 'asc') {
        setSortDir('desc');
      } else {
        setSortKey(null);
        setSortDir('asc');
      }
    } else {
      setSortKey(header);
      setSortDir('asc');
    }
    setCurrentPage(1);
  };

  const filteredRows = useMemo(() => {
    if (!searchQuery.trim()) return rows;
    const query = searchQuery.toLowerCase();
    return rows.filter((row) =>
      headers.some((h) => String(row[h] ?? '').toLowerCase().includes(query))
    );
  }, [rows, headers, searchQuery]);

  const sortedRows = useMemo(() => {
    if (!sortKey) return filteredRows;
    return [...filteredRows].sort((a, b) => {
      const valA = a[sortKey];
      const valB = b[sortKey];
      const numA = parseNumericValue(valA);
      const numB = parseNumericValue(valB);

      if (numA !== null && numB !== null) {
        return sortDir === 'asc' ? numA - numB : numB - numA;
      }

      const strA = String(valA ?? '').toLowerCase();
      const strB = String(valB ?? '').toLowerCase();
      return sortDir === 'asc' ? strA.localeCompare(strB) : strB.localeCompare(strA);
    });
  }, [filteredRows, sortKey, sortDir]);

  const totalPages = pageSize > 0 ? Math.ceil(sortedRows.length / pageSize) : 1;
  const paginatedRows = useMemo(() => {
    if (pageSize <= 0) return sortedRows;
    const start = (currentPage - 1) * pageSize;
    return sortedRows.slice(start, start + pageSize);
  }, [sortedRows, currentPage, pageSize]);

  // Which columns are numeric decides alignment (numbers right, words left).
  const numericColumns = useMemo(
    () =>
      new Set(
        headers.filter((h) => rows.length > 0 && rows.every((r) => parseNumericValue(r[h]) !== null))
      ),
    [headers, rows]
  );

  if (headers.length === 0) return null;

  const handleExportCSV = () => {
    const csvHeader = headers.map((h) => `"${h.replace(/"/g, '""')}"`).join(',');
    const csvRows = sortedRows.map((row) =>
      headers.map((h) => `"${String(row[h] ?? '').replace(/"/g, '""')}"`).join(',')
    );
    const blob = new Blob([[csvHeader, ...csvRows].join('\n')], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.setAttribute('href', url);
    link.setAttribute('download', `autonomiq_export_${Date.now()}.csv`);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  const handleCopy = () => {
    const tsvHeader = headers.join('\t');
    const tsvRows = sortedRows.map((row) => headers.map((h) => String(row[h] ?? '')).join('\t'));
    void navigator.clipboard.writeText([tsvHeader, ...tsvRows].join('\n'));
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <section className="my-6 w-full" aria-label={title || 'Query results'}>
      <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-2 pb-2">
        <h3 className="font-serif text-xl font-semibold text-fg">
          {title || 'Results'}{' '}
          <span className="font-sans text-meta font-normal text-fg-subtle">
            {sortedRows.length} {sortedRows.length === 1 ? 'row' : 'rows'}
            {searchQuery && ` of ${rows.length}`}
          </span>
        </h3>

        <div className="flex flex-wrap items-center gap-1">
          <div className="relative">
            <Search
              className="pointer-events-none absolute left-2 top-1/2 h-4 w-4 -translate-y-1/2 text-fg-subtle"
              aria-hidden="true"
            />
            <input
              type="search"
              aria-label="Filter rows"
              placeholder="Filter rows"
              value={searchQuery}
              onChange={(e) => {
                setSearchQuery(e.target.value);
                setCurrentPage(1);
              }}
              className="w-32 rounded-md border border-line bg-surface py-1 pl-8 pr-2 text-meta text-fg placeholder:text-fg-subtle focus:border-accent sm:w-40"
            />
          </div>
          <ToolButton onClick={handleCopy}>
            {copied ? (
              <Check className="h-4 w-4 text-ok" aria-hidden="true" />
            ) : (
              <Copy className="h-4 w-4" aria-hidden="true" />
            )}
            {copied ? 'Copied' : 'Copy'}
          </ToolButton>
          <ToolButton onClick={handleExportCSV}>
            <Download className="h-4 w-4" aria-hidden="true" />
            CSV
          </ToolButton>
        </div>
      </div>

      <div className="overflow-x-auto border-y border-fg/80">
        <table className="w-full border-collapse text-left text-meta">
          <thead>
            <tr className="border-b border-line">
              {headers.map((header) => {
                const isSorted = sortKey === header;
                const isNum = numericColumns.has(header);
                return (
                  <th
                    key={header}
                    scope="col"
                    aria-sort={isSorted ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none'}
                    className={`whitespace-nowrap p-0 font-medium text-fg ${isNum ? 'text-right' : ''}`}
                  >
                    <button
                      type="button"
                      onClick={() => handleSort(header)}
                      className={`flex w-full items-center gap-1 px-3 py-2 hover:bg-surface-2 ${
                        isNum ? 'justify-end' : ''
                      }`}
                    >
                      {sentenceCase(header)}
                      {isSorted &&
                        (sortDir === 'asc' ? (
                          <ArrowUp className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
                        ) : (
                          <ArrowDown className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
                        ))}
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {paginatedRows.length === 0 ? (
              <tr>
                <td colSpan={headers.length} className="px-3 py-6 text-center text-fg-muted">
                  No rows match “{searchQuery}”. Clear the filter to see all {rows.length}.
                </td>
              </tr>
            ) : (
              paginatedRows.map((row, rowIdx) => (
                <tr key={rowIdx} className="border-b border-line/70 last:border-b-0 hover:bg-surface-2">
                  {headers.map((header) => (
                    <td
                      key={header}
                      className={`whitespace-nowrap px-3 py-2 text-fg ${
                        numericColumns.has(header) ? 'text-right tabular-nums' : ''
                      }`}
                    >
                      {String(row[header] ?? '')}
                    </td>
                  ))}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {sortedRows.length > 5 && (
        <div className="flex flex-wrap items-center justify-between gap-2 pt-2 text-meta text-fg-muted">
          <label className="flex items-center gap-2">
            Rows per page
            <select
              value={pageSize}
              onChange={(e) => {
                setPageSize(Number(e.target.value));
                setCurrentPage(1);
              }}
              className="rounded-md border border-line bg-surface px-1.5 py-0.5 text-fg"
            >
              <option value={5}>5</option>
              <option value={10}>10</option>
              <option value={25}>25</option>
              <option value={-1}>All</option>
            </select>
          </label>

          {pageSize > 0 && totalPages > 1 && (
            <div className="flex items-center gap-1">
              <span className="mr-1">
                Page {currentPage} of {totalPages}
              </span>
              <button
                type="button"
                onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                disabled={currentPage === 1}
                className="rounded-md p-1 hover:bg-surface-2 disabled:opacity-40"
                aria-label="Previous page"
              >
                <ChevronLeft className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
                disabled={currentPage === totalPages}
                className="rounded-md p-1 hover:bg-surface-2 disabled:opacity-40"
                aria-label="Next page"
              >
                <ChevronRight className="h-4 w-4" />
              </button>
            </div>
          )}
        </div>
      )}
    </section>
  );
};

export default DataTable;
