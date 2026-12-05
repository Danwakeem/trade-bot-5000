import { Tabs, TabsList, TabsPanel, TabsTab } from '@ui-sdk/react/tabs'
import { useEffect, useState } from 'react'
import type { Summary } from './api'
import { Coverage, History, Models, News, Spend, Today } from './pages'
import { Provisional } from './provisional'

const PAGES = [
  ['today', 'Today', Today],
  ['models', 'Models', Models],
  ['news', 'News', News],
  ['coverage', 'Coverage', Coverage],
  ['spend', 'Spend', Spend],
  ['history', 'History', History],
  ['provisional', 'Provisional', Provisional],
] as const

/** The summary, refreshed over server-sent events. */
function useSummary() {
  const [data, setData] = useState<Summary | null>(null)
  const [online, setOnline] = useState(true)
  useEffect(() => {
    let closed = false
    let events: EventSource | undefined
    let retry: ReturnType<typeof setTimeout> | undefined
    const connect = async () => {
      try {
        // A plain request first: EventSource hides a 401, which means "sign in again".
        const response = await fetch('/api/summary', { credentials: 'same-origin' })
        if (response.status === 401) return window.location.assign('/login')
        if (!response.ok) throw new Error('unavailable')
        const body = (await response.json()) as Summary
        if (closed) return
        setData(body)
        setOnline(true)
        events = new EventSource('/api/events')
        events.onmessage = (message) => {
          setData(JSON.parse(message.data) as Summary)
          setOnline(true)
        }
        events.onerror = () => {
          events?.close()
          retry = setTimeout(connect, 5000)
        }
      } catch {
        if (closed) return
        setOnline(false)
        retry = setTimeout(connect, 15000)
      }
    }
    void connect()
    return () => {
      closed = true
      events?.close()
      clearTimeout(retry)
    }
  }, [])
  return { data, online }
}

export function App() {
  const { data, online } = useSummary()
  return (
    <main className="mx-auto max-w-3xl p-3">
      <header className="mb-3 flex items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-semibold">Study dashboard</h1>
          <p className="text-xs text-neutral-500">Activity and counts. No results before the run, except the provisional page.</p>
        </div>
        <form method="post" action="/logout">
          <button className="cursor-pointer text-sm underline">Sign out</button>
        </form>
      </header>
      {!online && <Notice>Cannot reach the dashboard server.</Notice>}
      {data && !data.data_ok && (
        <Notice>The shadow log could not be read just now. Counts may be old.</Notice>
      )}
      {data && data.dropped > 0 && (
        <Notice>{`${data.dropped} values failed the server's checks and are not shown.`}</Notice>
      )}
      {!data ? (
        <p className="text-sm text-neutral-500">Loading…</p>
      ) : (
        <Tabs defaultValue="today">
          <TabsList aria-label="Pages">
            {PAGES.map(([value, label]) => (
              <TabsTab key={value} value={value}>
                {label}
              </TabsTab>
            ))}
          </TabsList>
          {PAGES.map(([value, , Page]) => (
            <TabsPanel key={value} value={value} className="mt-3 grid grid-cols-1 gap-3">
              <Page data={data} />
            </TabsPanel>
          ))}
          <p className="mt-3 text-xs text-neutral-500">
            Updated {new Date(data.generated_at).toLocaleTimeString()}
          </p>
        </Tabs>
      )}
    </main>
  )
}

function Notice({ children }: { children: string }) {
  return (
    <p role="alert" className="mb-3 rounded-lg bg-amber-100 p-2 text-sm text-amber-900">
      {children}
    </p>
  )
}
