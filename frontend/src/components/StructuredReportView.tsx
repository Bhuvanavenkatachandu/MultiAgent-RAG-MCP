import React, { Suspense } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { ArrowDownRight, ArrowUpRight } from 'lucide-react';
import { AnalyticalReport, MetricCardItem } from '../utils/reportParser';
import { DataTable } from './DataTable';

// Recharts is heavy; only download it once a structured report with a chart appears.
const DynamicChart = React.lazy(() =>
  import('./DynamicChart').then((mod) => ({ default: mod.DynamicChart }))
);

const ChartFallback: React.FC = () => (
  <div className="my-6 border border-line p-4" role="status">
    <p className="text-meta text-fg-subtle">Drawing the chart…</p>
    <div className="mt-3 h-56 bg-surface-2" />
  </div>
);

// The answer, stated first in the serif so it reads as the lead.
const Summary: React.FC<{ summary: string }> = ({ summary }) => {
  if (!summary?.trim()) return null;
  return (
    <div className="prose max-w-none font-serif text-[1.15rem] leading-[1.65] prose-p:my-3">
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{summary}</ReactMarkdown>
    </div>
  );
};

const MetricStrip: React.FC<{ metrics: MetricCardItem[] }> = ({ metrics }) => {
  if (!metrics?.length) return null;
  return (
    <dl className="my-6 grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-3 lg:grid-cols-4">
      {metrics.map((item, idx) => {
        const trendColor =
          item.trend === 'up' ? 'text-ok' : item.trend === 'down' ? 'text-danger' : 'text-fg-muted';
        return (
          <div key={idx} className="min-w-0 border-l-2 border-fg/80 pl-3">
            <dt className="truncate text-meta text-fg-muted" title={item.label}>
              {item.label}
            </dt>
            <dd
              className={`figure mt-0.5 break-words font-medium leading-tight text-fg ${
                item.value.length > 12 ? 'text-2xl' : 'text-[1.9rem]'
              }`}
            >
              {item.value}
            </dd>
            {item.context && (
              <dd className={`mt-1 flex items-center gap-1 text-meta ${trendColor}`}>
                {item.trend === 'up' && <ArrowUpRight className="h-4 w-4 shrink-0" aria-label="Up" />}
                {item.trend === 'down' && (
                  <ArrowDownRight className="h-4 w-4 shrink-0" aria-label="Down" />
                )}
                <span className="min-w-0">{item.context}</span>
              </dd>
            )}
          </div>
        );
      })}
    </dl>
  );
};

const EmptyResult: React.FC<{ message?: string }> = ({ message }) => (
  <div className="my-5 border-l-2 border-warn bg-surface-2 px-4 py-3">
    <p className="font-medium text-fg">No rows matched</p>
    <p className="mt-1 max-w-prose text-meta text-fg-muted">
      {message ||
        'The query ran, but it returned no rows. Check the category names or date range, or ask “What tables exist?” to see the schema.'}
    </p>
  </div>
);

interface StructuredReportViewProps {
  report: AnalyticalReport;
}

export const StructuredReportView: React.FC<StructuredReportViewProps> = ({ report }) => (
  <div className="w-full">
    {report.summary && <Summary summary={report.summary} />}

    {report.metrics && report.metrics.length > 0 && <MetricStrip metrics={report.metrics} />}

    {report.isEmptyResult && <EmptyResult />}

    {report.tableData && report.tableData.rows.length >= 2 && report.chartRecommendation && (
      <Suspense fallback={<ChartFallback />}>
        <DynamicChart tableData={report.tableData} recommendation={report.chartRecommendation} />
      </Suspense>
    )}

    {report.tableData && report.tableData.rows.length > 0 && <DataTable data={report.tableData} />}

    {!report.isStructuredReport && report.rawMarkdown && (
      <div className="prose max-w-none leading-relaxed">
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{report.rawMarkdown}</ReactMarkdown>
      </div>
    )}
  </div>
);

export default StructuredReportView;
