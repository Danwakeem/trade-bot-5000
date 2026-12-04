// shadcn/ui-style building blocks; Progress and Tabs behaviour comes from UI SDK.
import { Progress, ProgressIndicator, ProgressTrack } from '@ui-sdk/react/progress'
import { clsx } from 'clsx'
import type { ReactNode } from 'react'
import { twMerge } from 'tailwind-merge'

export const cn = (...names: (string | false | undefined)[]) => twMerge(clsx(names))

export function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="rounded-xl border border-neutral-200 bg-white p-4 dark:border-neutral-800 dark:bg-neutral-900">
      <h2 className="mb-3 text-sm font-semibold">{title}</h2>
      {children}
    </section>
  )
}

const TONES: Record<string, string> = {
  good: 'bg-green-100 text-green-800 dark:bg-green-950 dark:text-green-300',
  bad: 'bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300',
  plain: 'bg-neutral-200 text-neutral-700 dark:bg-neutral-800 dark:text-neutral-300',
}
const GOOD = new Set(['running', 'sample', 'active', 'recorded', 'closed'])
const BAD = new Set(['stalled', 'missed', 'unsealable', 'frozen'])

export const words = (value: string) => value.replaceAll('_', ' ')

export function Badge({ value }: { value: string }) {
  const tone = GOOD.has(value) ? 'good' : BAD.has(value) ? 'bad' : 'plain'
  return (
    <span className={cn('rounded-full px-2 py-0.5 text-xs font-medium', TONES[tone])}>
      {words(value)}
    </span>
  )
}

export function Stats({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      {items.map(([name, value]) => (
        <div key={name}>
          <dt className="text-xs text-neutral-500">{name}</dt>
          <dd className="text-lg font-semibold tabular-nums">{value}</dd>
        </div>
      ))}
    </dl>
  )
}

export function Table({ head, rows }: { head: string[]; rows: ReactNode[][] }) {
  if (!rows.length) return <p className="text-sm text-neutral-500">Nothing recorded yet.</p>
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm tabular-nums">
        <thead>
          <tr className="text-xs text-neutral-500">
            {head.map((name) => (
              <th key={name} className="pr-3 pb-1 font-medium whitespace-nowrap">
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className="border-t border-neutral-200 dark:border-neutral-800">
              {row.map((cell, j) => (
                <td key={j} className="py-1.5 pr-3 whitespace-nowrap">
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function Goal({ label, value, target }: { label: string; value: number; target: number }) {
  return (
    <div>
      <div className="mb-1 flex justify-between text-sm">
        <span>{label}</span>
        <span className="tabular-nums">
          {value} / {target}
        </span>
      </div>
      <Progress value={Math.min(value, target)} max={target} aria-label={label}>
        <ProgressTrack>
          <ProgressIndicator />
        </ProgressTrack>
      </Progress>
    </div>
  )
}
