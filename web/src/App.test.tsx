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

test('coverage says trades are not counted rather than showing a number', async () => {
  render(<App />)
  fireEvent.click(await screen.findByRole('tab', { name: 'Coverage' }))
  expect(await screen.findByText(/available once replay is wired \(T-0012\)/)).toBeTruthy()
  expect(screen.getByRole('progressbar', { name: 'Sample days' })).toBeTruthy()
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
