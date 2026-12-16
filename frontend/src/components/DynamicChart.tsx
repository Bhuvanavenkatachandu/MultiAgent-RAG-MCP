import React, { useMemo, useState } from 'react';
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  LineChart,
  Line,
  AreaChart,
  Area,
  PieChart,
  Pie,
  Cell,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
} from 'recharts';
import { ChartRecommendation, ChartType, ParsedTableData } from '../utils/reportParser';
import { formatRupees, parseNumericValue } from '../utils/numbers';
import { DataTable } from './DataTable';

interface DynamicChartProps {
  tableData: ParsedTableData;
  recommendation: ChartRecommendation;
}

// Colors resolve from the active theme's CSS variables, so charts re-skin live.
const COLOR_PALETTE = [
  'var(--chart-1)',
  'var(--chart-2)',
  'var(--chart-3)',
  'var(--chart-4)',
  'var(--chart-5)',
  'var(--chart-6)',
  'var(--chart-7)',
  'var(--chart-8)',
];

const TOOLTIP_STYLE: React.CSSProperties = {
  backgroundColor: 'rgb(var(--elevated))',
  border: '1px solid rgb(var(--line))',
  borderRadius: '6px',
  color: 'rgb(var(--fg))',
  fontSize: '12px',
  boxShadow: 'none',
  padding: '8px 10px',
};

const TOOLTIP_CURSOR = {
  fill: 'rgb(var(--fg) / 0.05)',
};

function formatTooltipValue(value: any, name: any): [string, string] {
  const labelStr = String(name || '').replace(/_/g, ' ');
  const lower = labelStr.toLowerCase();

  if (typeof value === 'number') {
    if (
      lower.includes('revenue') ||
      lower.includes('sales') ||
      lower.includes('spent') ||
      lower.includes('price') ||
      lower.includes('amount') ||
      lower.includes('cost')
    ) {
      return [
        formatRupees(value),
        labelStr,
      ];
    }
    if (
      lower.includes('rate') ||
      lower.includes('percent') ||
      lower.includes('share') ||
      lower.includes('margin')
    ) {
      return [`${value.toFixed(1)}%`, labelStr];
    }
    return [value.toLocaleString(), labelStr];
  }

  return [String(value), labelStr];
}

const CHART_TYPES: { id: ChartType | 'table'; label: string }[] = [
  { id: 'bar', label: 'Bar' },
  { id: 'line', label: 'Line' },
  { id: 'area', label: 'Area' },
  { id: 'pie', label: 'Pie' },
  { id: 'table', label: 'Table' },
];

const TICK = { fontSize: 12, fill: 'rgb(var(--fg-muted))' };

const truncate = (max: number) => (val: unknown) =>
  typeof val === 'string' && val.length > max ? `${val.slice(0, max - 1)}…` : String(val);

export const DynamicChart: React.FC<DynamicChartProps> = ({ tableData, recommendation }) => {
  const [selectedType, setSelectedType] = useState<ChartType | 'table'>(recommendation.type);

  const chartData = useMemo(
    () =>
      tableData.rows.map((row) => {
        const item: Record<string, any> = {
          [recommendation.categoryKey]: String(row[recommendation.categoryKey] ?? ''),
        };
        recommendation.dataKeys.forEach((key) => {
          item[key] = parseNumericValue(row[key]) ?? 0;
        });
        return item;
      }),
    [tableData, recommendation]
  );

  const categoryKey = recommendation.categoryKey;
  const primaryDataKey = recommendation.dataKeys[0] || 'value';
  const multiSeries = recommendation.dataKeys.length > 1;
  const crowded = chartData.length > 6;

  // For pie charts with more than 7 slices, aggregate tail items into "Other".
  const pieData = useMemo(() => {
    if (chartData.length <= 7) return chartData;
    const sorted = [...chartData].sort((a, b) => (b[primaryDataKey] || 0) - (a[primaryDataKey] || 0));
    const otherSum = sorted.slice(6).reduce((acc, curr) => acc + (curr[primaryDataKey] || 0), 0);
    return [...sorted.slice(0, 6), { [categoryKey]: 'Other', [primaryDataKey]: otherSum }];
  }, [chartData, primaryDataKey, categoryKey]);

  const label = (key: string) => key.replace(/_/g, ' ');
  const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

  const renderCartesian = (kind: 'bar' | 'line' | 'area') => {
    const Chart = kind === 'bar' ? BarChart : kind === 'line' ? LineChart : AreaChart;
    return (
      <ResponsiveContainer width="100%" height="100%">
        <Chart data={chartData} margin={{ top: 8, right: 12, left: 0, bottom: crowded ? 28 : 4 }}>
          <CartesianGrid vertical={false} stroke="rgb(var(--line))" />
          <XAxis
            dataKey={categoryKey}
            tick={TICK}
            tickFormatter={truncate(crowded ? 12 : 22)}
            stroke="rgb(var(--fg-subtle))"
            tickLine={false}
            interval={0}
            angle={crowded ? -20 : 0}
            textAnchor={crowded ? 'end' : 'middle'}
          />
          <YAxis
            tick={TICK}
            stroke="rgb(var(--line))"
            axisLine={false}
            tickLine={false}
            tickFormatter={(val) => (typeof val === 'number' ? val.toLocaleString() : String(val))}
          />
          <Tooltip formatter={formatTooltipValue} contentStyle={TOOLTIP_STYLE} cursor={TOOLTIP_CURSOR} />
          {multiSeries && <Legend verticalAlign="top" height={30} wrapperStyle={{ fontSize: '13px' }} />}
          {recommendation.dataKeys.map((key, idx) => {
            const color = COLOR_PALETTE[idx % COLOR_PALETTE.length];
            if (kind === 'bar')
              return <Bar key={key} name={sentence(label(key))} dataKey={key} fill={color} radius={[2, 2, 0, 0]} maxBarSize={44} />;
            if (kind === 'line')
              return (
                <Line key={key} name={sentence(label(key))} type="monotone" dataKey={key} stroke={color} strokeWidth={2} dot={{ r: 3 }} />
              );
            return (
              <Area
                key={key}
                name={sentence(label(key))}
                type="monotone"
                dataKey={key}
                stroke={color}
                strokeWidth={2}
                fill={color}
                fillOpacity={0.14}
              />
            );
          })}
        </Chart>
      </ResponsiveContainer>
    );
  };

  return (
    <section className="my-6 w-full" aria-label="Chart">
      <div className="flex flex-wrap items-end justify-between gap-3 pb-2">
        <h3 className="font-serif text-xl font-semibold text-fg">
          {sentence(`${label(primaryDataKey)} by ${label(categoryKey)}`)}
        </h3>

        <div role="group" aria-label="Chart type" className="flex rounded-md border border-line p-0.5">
          {CHART_TYPES.map(({ id, label: text }) => (
            <button
              key={id}
              type="button"
              onClick={() => setSelectedType(id)}
              aria-pressed={selectedType === id}
              className={`rounded-[4px] px-2.5 py-1 text-meta ${
                selectedType === id
                  ? 'bg-accent text-accent-fg'
                  : 'text-fg-muted hover:bg-surface-2 hover:text-fg'
              }`}
            >
              {text}
            </button>
          ))}
        </div>
      </div>

      <div className="h-72 w-full border-y border-line pt-3 sm:h-80">
        {selectedType === 'table' ? (
          <div className="h-full overflow-y-auto">
            <DataTable data={tableData} />
          </div>
        ) : selectedType === 'pie' ? (
          <ResponsiveContainer width="100%" height="100%">
            <PieChart>
              <Tooltip formatter={formatTooltipValue} contentStyle={TOOLTIP_STYLE} />
              <Legend verticalAlign="bottom" height={36} wrapperStyle={{ fontSize: '13px' }} />
              <Pie
                data={pieData}
                dataKey={primaryDataKey}
                nameKey={categoryKey}
                cx="50%"
                cy="50%"
                outerRadius={95}
                innerRadius={52}
                paddingAngle={2}
                stroke="rgb(var(--surface))"
                strokeWidth={2}
                labelLine={{ stroke: 'rgb(var(--fg-subtle))' }}
                label={({ name, percent, x, y, textAnchor }: any) =>
                  typeof percent === 'number' ? (
                    <text
                      x={x}
                      y={y}
                      fill="rgb(var(--fg-muted))"
                      textAnchor={textAnchor}
                      dominantBaseline="central"
                      fontSize={12}
                    >
                      {`${String(name).slice(0, 10)} ${(percent * 100).toFixed(0)}%`}
                    </text>
                  ) : null
                }
              >
                {pieData.map((_, index) => (
                  <Cell key={`cell-${index}`} fill={COLOR_PALETTE[index % COLOR_PALETTE.length]} />
                ))}
              </Pie>
            </PieChart>
          </ResponsiveContainer>
        ) : (
          renderCartesian(selectedType)
        )}
      </div>
    </section>
  );
};

export default DynamicChart;
