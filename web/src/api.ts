// The shape of /api/summary. The server's allow-list (allow.py) is the authority.

/** /api/provisional (D-0031): exactly these fields, or null. */
export interface ProvisionalRow {
  strategy: 'decision' | 'B2' | 'B3' | 'B4'
  model: string
  variant: 'no_news' | 'news' | null
  trades: number
  gross_bps: number | null
  spread_bps: number | null
  fees_bps: number | null
  model_bps: number | null
  net_bps: number | null
}

export type Outcomes = Record<string, number> & { total: number; used: number }

export interface Latency {
  p50_ms: number | null
  p95_ms: number | null
  max_ms: number | null
}

export interface Model {
  model: string
  status: string
  price_calls: Outcomes
  news_calls: Outcomes
  price_latency: Latency
  news_latency: Latency
  served: { served_model: string; provider: string; calls: number }[]
  decisions: { answered: number; unanswered: number }
  judgments: number
  spend_usd: number
}

export interface Day {
  date: string
  status: string
  runs: number
  cases: { records: number; decidable: number; support: number; outage: number | null }
  eligible_cases: number | null
  calls: number
  judgments: number
  spend_usd: number
  coverage: {
    download_complete: boolean
    seal_ok: boolean
    execution_ok: boolean
    support_ok: boolean
    sample_day: boolean
    symbols_passing: number
    symbols: number
  } | null
}

export interface Summary {
  generated_at: string
  data_as_of: string | null
  data_ok: boolean
  today: {
    date: string
    status: string
    last_activity_at: string | null
    day: Day | null
    events: { event: string; count: number }[]
  }
  models: Model[]
  models_all: Model[]
  news: { model: string; today: number; total: number; dropped_pairs: number }[]
  coverage: {
    sample_days: number
    sample_days_target: number
    trades_target: number
    official: boolean | null
    strategies: { model: string; variant: string; trades: number; sample_days: number }[]
  }
  spend: { total_usd: number | null; today_usd: number | null }
  history: Day[]
  dropped: number
}
