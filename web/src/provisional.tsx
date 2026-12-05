// The founder's provisional page (D-0031, plan v1.3 §6.2). Only the fields of
// /api/provisional are shown; everything else here is fixed text.
import { useEffect, useState } from 'react'
import type { ProvisionalRow } from './api'
import { short } from './pages'
import { Card, Table } from './ui'

const NAMES = { decision: 'Decision model', B2: 'B2 random', B3: 'B3 momentum', B4: 'B4 fitted' }
const NEWS = { news: 'with', no_news: 'without' }
const HEAD = ['Strategy', 'Model', 'News', 'Trades', 'Gross', 'Spread', 'Fees', 'Model cost', 'Net']
const bps = (value: number | null) => (value === null ? '–' : value.toFixed(1))

/** Two standard errors of a mean at 25 bps per trade (plan §7.7's assumption). */
const noise = (trades: number) => (trades > 0 ? `±${(50 / Math.sqrt(trades)).toFixed(0)}` : '–')

export function Provisional() {
  const [rows, setRows] = useState<ProvisionalRow[] | null | undefined>(undefined)
  useEffect(() => {
    let closed = false
    const load = async () => {
      try {
        const response = await fetch('/api/provisional', { credentials: 'same-origin' })
        if (response.status === 401) return window.location.assign('/login')
        if (!response.ok) throw new Error('unavailable')
        const body = (await response.json()) as { rows: ProvisionalRow[] } | null
        if (!closed) setRows(body?.rows ?? null)
      } catch {
        if (!closed) setRows(null)
      }
    }
    void load()
    return () => {
      closed = true
    }
  }, [])

  return (
    <>
      <Card title="Provisional — not the test">
        <ul className="list-disc space-y-1 pl-4 text-sm text-neutral-500">
          <li>Nothing is decided from this page. The test is the pre-registered run.</li>
          <li>
            Very noisy at this sample size. “Noise” is about how far chance alone moves a mean net
            figure, in bps, assuming 25 bps per trade; trades are not independent, so the real
            figure is larger.
          </li>
          <li>Means per trade in bps. Gross is mid to mid; net is gross less the three costs.</li>
          <li>The CAT fee counts as zero until M2 records its rate.</li>
          <li>Model cost is each strategy’s recorded call spend, spread over its trades.</li>
          <li>B4 with news is pending M1. B1 has no per-trade figure and is not shown.</li>
        </ul>
      </Card>
      <Card title="Running means per trade">
        {rows === undefined ? (
          <p className="text-sm text-neutral-500">Loading…</p>
        ) : rows === null ? (
          <p className="text-sm text-neutral-500">Not available yet.</p>
        ) : (
          <Table
            head={[...HEAD, 'Noise']}
            rows={rows.map((r) => [
              NAMES[r.strategy],
              short(r.model),
              r.variant === null ? '–' : NEWS[r.variant],
              r.trades,
              bps(r.gross_bps),
              bps(r.spread_bps),
              bps(r.fees_bps),
              bps(r.model_bps),
              bps(r.net_bps),
              noise(r.trades),
            ])}
          />
        )}
      </Card>
    </>
  )
}
