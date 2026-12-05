import { useMemo } from 'react'
import type { Day, Model, Summary } from './api'
import { BarsAcross, BarsByDay, type Row } from './charts'
import { Badge, Card, Goal, Stats, Table, words } from './ui'

// A value the server dropped arrives as null.
const usd = (value: number | null) => (value === null ? '–' : `$${value.toFixed(value < 1 ? 4 : 2)}`)
const ms = (value: number | null) => (value === null ? '–' : `${Math.round(value)}`)
export const short = (model: string) => model.split('/').at(-1)!
const when = (value: string | null) => (value ? new Date(value).toLocaleString() : 'never')

const OUTCOME_GROUPS: [string, (name: string) => boolean][] = [
  ['used', (n) => n === 'used'],
  ['timeout', (n) => n === 'timeout'],
  ['refusal', (n) => n === 'refusal'],
  ['other failure', (n) => !['used', 'timeout', 'refusal', 'total'].includes(n)],
]
const OUTCOME_NAMES = OUTCOME_GROUPS.map(([name]) => name)
const PERCENTILES = ['p50', 'p95']

export function Today({ data }: { data: Summary }) {
  const { today } = data
  const day = today.day
  return (
    <>
      <Card title={`Session ${today.date}`}>
        <p className="mb-3 flex items-center gap-2 text-sm">
          <Badge value={today.status} /> last recorder activity: {when(today.last_activity_at)}
        </p>
        <Stats
          items={[
            ['Snapshot records', day?.cases.records ?? 0],
            ['In support', day?.cases.support ?? 0],
            ['Model calls', day?.calls ?? 0],
            ['Headline judgments', day?.judgments ?? 0],
          ]}
        />
      </Card>
      <Card title="Today's events">
        <Table
          head={['Event', 'Count']}
          rows={today.events.map((e) => [words(e.event), e.count])}
        />
      </Card>
    </>
  )
}

export function Models({ data }: { data: Summary }) {
  return (
    <>
      <ModelCards title="Today" models={data.models} />
      <ModelCards title="All sessions" models={data.models_all} />
    </>
  )
}

function ModelCards({ title, models }: { title: string; models: Model[] }) {
  const outcomes = useMemo<Row[]>(
    () =>
      models.flatMap((m) =>
        OUTCOME_GROUPS.map(([series, matches]) => ({
          label: short(m.model),
          series,
          value: [m.price_calls, m.news_calls]
            .flatMap(Object.entries)
            .reduce((sum, [name, count]) => sum + (matches(name) ? (count as number) : 0), 0),
        })),
      ),
    [models],
  )
  const latency = useMemo<Row[]>(
    () =>
      models.flatMap((m) =>
        PERCENTILES.map((series) => ({
          label: short(m.model),
          series,
          value: (series === 'p50' ? m.price_latency.p50_ms : m.price_latency.p95_ms) ?? 0,
        })),
      ),
    [models],
  )
  return (
    <>
      <Card title={`${title}: call outcomes`}>
        <BarsAcross rows={outcomes} series={OUTCOME_NAMES} stacked label="Calls by outcome" />
        <Table
          head={['Model', 'Status', 'Calls', 'Used', 'Timeout', 'Refusal', 'Invalid', 'Late',
            'Decisions answered', 'unanswered']} // prettier-ignore
          rows={models.map((m) => {
            const sum = (name: string) => (m.price_calls[name] ?? 0) + (m.news_calls[name] ?? 0)
            return [
              short(m.model), <Badge value={m.status} />, sum('total'), sum('used'),
              sum('timeout'), sum('refusal'), sum('invalid_answer'), sum('late'),
              m.decisions.answered, m.decisions.unanswered,
            ] // prettier-ignore
          })}
        />
        <p className="mt-2 text-xs text-neutral-500">
          The recorder does not separate a refusal inside an answer from other invalid answers.
        </p>
      </Card>
      <Card title={`${title}: price call latency (ms)`}>
        <BarsAcross rows={latency} series={PERCENTILES} label="Price call latency" />
        <Table
          head={['Model', 'p50', 'p95', 'max', 'News p50', 'News p95']}
          rows={models.map((m) => [
            short(m.model), ms(m.price_latency.p50_ms), ms(m.price_latency.p95_ms),
            ms(m.price_latency.max_ms), ms(m.news_latency.p50_ms), ms(m.news_latency.p95_ms),
          ])} // prettier-ignore
        />
      </Card>
      <Card title={`${title}: served identity`}>
        <Table
          head={['Model', 'Served as', 'Provider', 'Calls']}
          rows={models.flatMap((m) =>
            m.served.map((s) => [short(m.model), s.served_model, s.provider, s.calls]),
          )}
        />
      </Card>
    </>
  )
}

export function News({ data }: { data: Summary }) {
  const rows = useMemo<Row[]>(
    () => data.news.map((n) => ({ label: short(n.model), series: 'judgments', value: n.total })),
    [data.news],
  )
  return (
    <Card title="Headline judgments">
      <BarsAcross rows={rows} series={['judgments']} label="Headline judgments by model" />
      <Table
        head={['Model', 'Today', 'All sessions', 'Pairs dropped']}
        rows={data.news.map((n) => [short(n.model), n.today, n.total, n.dropped_pairs])}
      />
    </Card>
  )
}

const dayRows = (history: Day[], value: (d: Day) => number): Row[] =>
  history
    .filter((d) => d.status !== 'holiday')
    .slice(0, 20)
    .reverse()
    .map((d) => ({ label: d.date.slice(5), series: 'day', value: value(d) }))

export function Coverage({ data }: { data: Summary }) {
  const { coverage } = data
  const support = useMemo(() => dayRows(data.history, (d) => d.cases.support), [data.history])
  return (
    <>
      <Card title="Toward the sample targets">
        <div className="grid gap-4">
          <Goal
            label="Sample days"
            value={coverage.sample_days}
            target={coverage.sample_days_target}
          />
        </div>
      </Card>
      <Card title={`Qualifying trades (target ${coverage.trades_target})`}>
        {coverage.strategies.length === 0 ? (
          <p className="text-sm text-neutral-500">Not counted yet.</p>
        ) : (
          <>
            {coverage.official !== true && (
              <p className="mb-2 text-sm text-neutral-500">
                Provisional counts, not readiness (until M2 exists).
              </p>
            )}
            <Table
              head={['Model', 'News', 'Trades', 'Sample days']}
              rows={coverage.strategies.map((s) => [
                short(s.model),
                s.variant === 'news' ? 'with' : 'without',
                `${s.trades} / ${coverage.trades_target}`,
                s.sample_days,
              ])}
            />
          </>
        )}
      </Card>
      <Card title="Cases in support, last 20 sessions">
        <BarsByDay rows={support} label="Cases in support by session" />
      </Card>
    </>
  )
}

export function Spend({ data }: { data: Summary }) {
  const rows = useMemo(() => dayRows(data.history, (d) => d.spend_usd), [data.history])
  return (
    <>
      <Card title="OpenRouter spend by shadow sessions">
        <Stats
          items={[
            ['Today', usd(data.spend.today_usd)],
            ['All sessions', usd(data.spend.total_usd)],
          ]}
        />
      </Card>
      <Card title="Spend per session (USD), last 20">
        <BarsByDay rows={rows} label="Spend in USD by session" />
      </Card>
      <Card title="By model, all sessions">
        <Table
          head={['Model', 'Spend']}
          rows={data.models_all.map((m) => [short(m.model), usd(m.spend_usd)])}
        />
      </Card>
    </>
  )
}

export function History({ data }: { data: Summary }) {
  const check = (flag: boolean | undefined) => (flag === undefined ? '–' : flag ? 'yes' : 'no')
  return (
    <Card title="Sessions">
      <Table
        head={['Date', 'Status', 'Support', 'Eligible', 'Outages', 'Symbols passing', 'Seal',
          'Download', 'Spend']} // prettier-ignore
        rows={data.history.map((d) => [
          d.date, <Badge value={d.status} />, d.cases.support, d.eligible_cases ?? '–',
          d.cases.outage ?? '–',
          d.coverage ? `${d.coverage.symbols_passing}/${d.coverage.symbols}` : '–',
          check(d.coverage?.seal_ok), check(d.coverage?.download_complete), usd(d.spend_usd),
        ])} // prettier-ignore
      />
    </Card>
  )
}
