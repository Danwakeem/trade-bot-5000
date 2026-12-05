import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { App } from './App'
import fixture from './fixture.json'

class Events {
  static last: Events | undefined
  onmessage: ((message: { data: string }) => void) | null = null
  onerror: (() => void) | null = null
  closed = false
  constructor(readonly url: string) {
    Events.last = this
  }
  close() {
    this.closed = true
  }
}

// jsdom has no Web Animations; UI SDK asks for them when a tab panel leaves.
Element.prototype.getAnimations = () => []

const assign = vi.fn()
const reply = (status: number) =>
  vi.fn(async () => new Response(JSON.stringify(fixture), { status }))

beforeEach(() => {
  vi.stubGlobal('EventSource', Events)
  vi.stubGlobal('fetch', reply(200))
  Object.defineProperty(window, 'location', { value: { assign }, configurable: true })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
  Events.last = undefined
})

test('every page renders from the summary, with its charts', async () => {
  const errors = vi.spyOn(console, 'error')
  const view = render(<App />)
  await screen.findByText(`Session ${fixture.today.date}`)
  expect(screen.getByText('running')).toBeTruthy()
  const expected: [string, string, number][] = [
    ['Models', 'Today: served identity', 4],
    ['News', 'Headline judgments', 1],
    ['Coverage', 'Toward the sample targets', 1],
    ['Spend', 'OpenRouter spend by shadow sessions', 1],
    ['History', 'Sessions', 0],
  ]
  for (const [tab, heading, charts] of expected) {
    fireEvent.click(screen.getByRole('tab', { name: tab }))
    await screen.findByText(heading)
    const panel = view.container.querySelector('[data-slot="tabs-panel"][data-selected]')!
    expect(panel.querySelectorAll('.ts-chart-host svg').length, tab).toBe(charts)
  }
  expect(errors).not.toHaveBeenCalled()
})

test('coverage shows trades toward 300, labelled provisional before M2', async () => {
  render(<App />)
  fireEvent.click(await screen.findByRole('tab', { name: 'Coverage' }))
  expect(await screen.findByText('4 / 300')).toBeTruthy()
  expect(screen.getByText(/Provisional counts, not readiness/)).toBeTruthy()
  expect(screen.getByRole('progressbar', { name: 'Sample days' })).toBeTruthy()
})

const row = {
  strategy: 'decision', model: 'typesafe/jev-1.14', variant: 'news', trades: 25,
  gross_bps: 1.25, spread_bps: 0.5, fees_bps: 0.25, model_bps: 0.125, net_bps: 0.375,
}

const provisionalReply = (body: unknown) =>
  vi.fn(async (url: string) =>
    new Response(JSON.stringify(url === '/api/provisional' ? body : fixture), { status: 200 }),
  )

test('the provisional page is labelled and shows only the served fields', async () => {
  const fetcher = provisionalReply({ rows: [row] })
  vi.stubGlobal('fetch', fetcher)
  const view = render(<App />)
  await screen.findByText(`Session ${fixture.today.date}`)
  expect(fetcher.mock.calls.map((c) => c[0])).not.toContain('/api/provisional') // only on opening
  fireEvent.click(screen.getByRole('tab', { name: 'Provisional' }))
  expect(await screen.findByText('Decision model')).toBeTruthy()
  expect(screen.getByText('Provisional — not the test')).toBeTruthy()
  const cells = [...view.container.querySelectorAll('tbody td')].map((c) => c.textContent)
  const heads = [...view.container.querySelectorAll('thead th')].map((c) => c.textContent)
  expect(heads).toEqual(
    ['Strategy', 'Model', 'News', 'Trades', 'Gross', 'Spread', 'Fees', 'Model cost', 'Net'],
  )
  expect(cells).toEqual(
    ['Decision model', 'jev-1.14', 'with', '25', '1.3', '0.5', '0.3', '0.1', '0.4'],
  )
})

test('without a provisional file the page says so', async () => {
  vi.stubGlobal('fetch', provisionalReply(null))
  render(<App />)
  fireEvent.click(await screen.findByRole('tab', { name: 'Provisional' }))
  expect(await screen.findByText('Not available yet.')).toBeTruthy()
})

test('no page names a result', async () => {
  const view = render(<App />)
  for (const tab of ['Today', 'Models', 'News', 'Coverage', 'Spend', 'History']) {
    fireEvent.click(await screen.findByRole('tab', { name: tab }))
    expect(view.container.textContent).not.toMatch(/p&l|pnl|profit|p-value|sharpe|threshold/i)
  }
})

test('a server-sent update replaces the view', async () => {
  render(<App />)
  await screen.findByText(`Session ${fixture.today.date}`)
  expect(Events.last!.url).toBe('/api/events')
  act(() =>
    Events.last!.onmessage!({ data: JSON.stringify({ ...fixture, data_ok: false }) }),
  )
  expect(screen.getByRole('alert').textContent).toMatch(/Counts may be old/)
})

test('dropped values are announced and shown as missing', async () => {
  render(<App />)
  await screen.findByText(`Session ${fixture.today.date}`)
  const data = { ...fixture, dropped: 3, spend: { total_usd: null, today_usd: null } }
  act(() => Events.last!.onmessage!({ data: JSON.stringify(data) }))
  expect(screen.getByRole('alert').textContent).toMatch(/3 values failed/)
  fireEvent.click(screen.getByRole('tab', { name: 'Spend' }))
  expect((await screen.findAllByText('–')).length).toBeGreaterThanOrEqual(2)
})

test('without a session the browser goes to the login page', async () => {
  vi.stubGlobal('fetch', reply(401))
  render(<App />)
  await waitFor(() => expect(assign).toHaveBeenCalledWith('/login'))
  expect(Events.last).toBeUndefined()
})
