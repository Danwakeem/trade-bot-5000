// Every chart on the dashboard is TanStack Charts (founder's choice).
import { barX, barY, defineChart, group } from '@tanstack/charts'
import { Chart } from '@tanstack/charts/react'
import { scaleBand } from '@tanstack/charts/scales/band'
import { scaleLinear } from '@tanstack/charts/scales/linear'
import { useMemo } from 'react'

export interface Row {
  label: string
  series: string
  value: number
}

const Empty = () => <p className="mb-2 text-sm text-neutral-500">Nothing to chart yet.</p>

function Legend({ series }: { series: string[] }) {
  return (
    <ul className="mb-1 flex flex-wrap gap-x-3 text-xs text-neutral-500">
      {series.map((name, i) => (
        <li key={name} className="flex items-center gap-1">
          <span className="size-2 rounded-sm" style={{ background: `var(--ts-chart-${i + 1})` }} />
          {name}
        </li>
      ))}
    </ul>
  )
}

const colour = (series: string[]) => (row: Row) =>
  `var(--ts-chart-${series.indexOf(row.series) + 1})`

/** Horizontal bars, one row per label; series are stacked or side by side. */
export function BarsAcross({
  rows,
  series,
  label,
  stacked = false,
}: {
  rows: Row[]
  series: string[]
  label: string
  stacked?: boolean
}) {
  const definition = useMemo(
    () =>
      defineChart({
        marks: [
          barX(rows, {
            x: 'value',
            y: 'label',
            z: 'series',
            fill: colour(series),
            ...(stacked ? {} : { layout: group() }),
          }),
        ],
        scales: {
          x: { scale: scaleLinear, nice: true, grid: true },
          y: { scale: () => scaleBand<string>().padding(0.2) },
        },
      }),
    [rows, series, stacked],
  )
  const labels = new Set(rows.map((row) => row.label)).size
  if (!rows.some((row) => row.value)) return <Empty />
  return (
    <figure>
      {series.length > 1 && <Legend series={series} />}
      <Chart
        definition={definition}
        ariaLabel={label}
        initialWidth={360}
        height={60 + labels * (stacked ? 28 : 18 * series.length)}
      />
    </figure>
  )
}

/** Vertical bars over dates, oldest first. */
export function BarsByDay({ rows, label }: { rows: Row[]; label: string }) {
  const definition = useMemo(
    () =>
      defineChart({
        marks: [barY(rows, { x: 'label', y: 'value', fill: 'var(--ts-chart-1)' })],
        scales: {
          x: { scale: () => scaleBand<string>().padding(0.2) },
          y: { scale: scaleLinear, nice: true, grid: true },
        },
      }),
    [rows],
  )
  if (!rows.some((row) => row.value)) return <Empty />
  return <Chart definition={definition} ariaLabel={label} initialWidth={360} height={220} />
}
