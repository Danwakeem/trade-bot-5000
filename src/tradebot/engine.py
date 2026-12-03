"""One engine for backtest, replay and (later) paper trading (D-0010).

For every symbol and bar close it writes exactly one decision row. A model suggests;
this code decides (D-0006), and every doubt ends in "no trade".

Risk limits, the kill switch and HALT are NOT here yet. This engine must not be wired
to a real broker before they are.
"""

import logging
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta

from tradebot.broker import Broker, Order
from tradebot.clock import Clock, elapsed_ms
from tradebot.config import Config
from tradebot.datasource import DataSource
from tradebot.decision import DecisionClient, error_class
from tradebot.declog import DecisionLog, DecisionRow, NewsRow
from tradebot.features import compute_features
from tradebot.market import SESSION_CLOSE, Quote, et_time, in_regular_hours
from tradebot.news import Judgment, news_features, visible_news
from tradebot.question import (
    NEWS_QUESTIONS,
    PRICE_QUESTIONS,
    news_state,
    price_state,
    question_hash,
)

SUBMIT_BUDGET_MS = 1500  # D-0003: bar close to order submitted
MAX_DATA_AGE = timedelta(seconds=5)  # D-0006
# A wall clock this far from where it was when the process started is not trusted to
# compare with exchange timestamps. Engineering tolerance, not a decided limit.
MAX_CLOCK_DRIFT = timedelta(milliseconds=250)

log = logging.getLogger(__name__)


class Engine:
    def __init__(
        self,
        config: Config,
        clock: Clock,
        data: DataSource,
        client: DecisionClient,
        broker: Broker,
        decision_log: DecisionLog,
        run_id: str,
    ):
        if client.model != config.model:
            raise ValueError("the decision client and the configuration name different models")
        self._config = config
        self._clock = clock
        self._data = data
        self._client = client
        self._broker = broker
        self._log = decision_log
        self._run_id = run_id
        # (symbol, news_id) -> (judgment, why there is none)
        self._judgments: dict[tuple[str, str], tuple[Judgment | None, str | None]] = {}

    def run(self, set_clock: Callable[[datetime], None] | None = None) -> Counter:
        """Process every bar the data source yields; return counts of (action, reason).

        `set_clock` moves a simulated clock to each bar's arrival. Symbols decide
        independently, each starting from its own bar's arrival.
        """
        counts: Counter = Counter()
        for closes_at in self._data.bar_closes():
            for symbol in self._config.symbols:
                if set_clock:
                    set_clock(closes_at + self._data.arrival_delay(symbol, closes_at))
                row = self.on_bar_close(symbol, closes_at)
                counts[(row.action, row.reason)] += 1
        for trade in self._broker.close_all("end_of_data"):
            self._log.trade(self._run_id, trade)
        return counts

    def on_bar_close(self, symbol: str, closes_at: datetime) -> DecisionRow:
        row = DecisionRow(
            run_id=self._run_id,
            ts=closes_at,
            symbol=symbol,
            feed=self._config.feed,
            model=self._config.model,
            question_hash=question_hash(PRICE_QUESTIONS),
        )
        # Both on the monotonic scale; every later check compares against these directly.
        closed_ns = self._clock.monotonic_ns_at(closes_at)
        deadline_ns = closed_ns + SUBMIT_BUDGET_MS * 1_000_000
        try:
            row.action, row.reason = self._decide(row, symbol, closes_at, deadline_ns)
        except Exception as error:  # fail closed, and still log the bar
            log.error("decision failed for %s: %s", symbol, error_class(error))
            row.action, row.reason = "skipped", f"error:{error_class(error)}"
            self._broker.cancel(symbol)
        row.total_ms = elapsed_ms(closed_ns, self._clock.monotonic_ns())
        self._log.decision(row)
        return row

    def _late(self, deadline_ns: int) -> bool:
        return self._clock.monotonic_ns() > deadline_ns

    def _stale(self, closes_at: datetime, quote: Quote) -> bool:
        measured = self._clock.monotonic_ns_at(min(closes_at, quote.ts))
        return (
            elapsed_ms(measured, self._clock.monotonic_ns()) > MAX_DATA_AGE.total_seconds() * 1000
        )

    def _decide(
        self, row: DecisionRow, symbol: str, closes_at: datetime, deadline_ns: int
    ) -> tuple[str, str]:
        bar = self._data.bar(symbol, closes_at)
        if bar is None:
            return "skipped", "data_gap"
        if not in_regular_hours(bar):
            return "skipped", "outside_regular_hours"
        # Fill earlier orders from the finished bar before deciding anything new.
        for trade in self._broker.on_bar(bar):
            self._log.trade(self._run_id, trade)
        if abs(self._clock.wall_drift()) > MAX_CLOCK_DRIFT:
            return "skipped", "clock_drift"
        if self._clock.monotonic_ns() < self._clock.monotonic_ns_at(closes_at):
            return "skipped", "clock_behind_data"
        if self._late(deadline_ns):
            return "skipped", "budget_exceeded"
        quote = self._data.quote(symbol, closes_at)
        if quote is None:
            return "skipped", "missing_quote"
        if self._stale(closes_at, quote):
            return "skipped", "stale_data"

        started = self._clock.monotonic_ns()
        history = self._data.history(symbol, closes_at)
        features, missing = compute_features(history, quote, closes_at)
        row.features = dict(features)
        row.feature_ms = elapsed_ms(started, self._clock.monotonic_ns())
        if missing:
            return "skipped", "missing_features:" + ",".join(missing)
        news = None
        if self._config.use_news:
            news, failure = self._news(row, symbol, closes_at)
            if news is None:
                # D-0006: a model failure means no new trade. D-0018: the feature is
                # absent, never "neutral". Only a run configured without news ignores news.
                return "no_decision", f"news_unavailable:{failure}"
            row.features["news"] = news
        if self._late(deadline_ns):
            return "skipped", "budget_exceeded"

        reply = self._client.decide(price_state(symbol, features, news))
        row.model_ms = reply.latency_ms
        row.served_model, row.provider = reply.served_model, reply.provider
        row.choice, row.probabilities = reply.choice, reply.probabilities
        row.alert = row.alert or reply.alert
        if reply.cost is not None:
            row.cost = (row.cost or 0) + reply.cost
        if self._late(deadline_ns):
            return "skipped", "budget_exceeded" + (f":{reply.reason}" if reply.reason else "")
        if reply.reason is not None:
            return "no_decision", reply.reason
        if reply.probabilities is None or "up" not in reply.probabilities:
            return "no_decision", "missing_probability"

        threshold = self._config.thresholds.get(self._config.model)
        if threshold is None:
            return "no_trade", "no_threshold_for_model"
        if not reply.probabilities["up"] > threshold:
            return "no_trade", "below_threshold"
        if et_time(closes_at) >= SESSION_CLOSE:
            return "no_trade", "session_closed"
        if self._broker.is_busy(symbol):
            return "no_trade", "position_or_order_open"
        if self._stale(closes_at, quote):
            return "skipped", "stale_data"

        # One reading both passes the deadline and stamps the order, with nothing but the
        # order's construction between it and the submit (D-0003). The stamp is derived
        # from it, so a wall-clock step cannot move the order in time.
        started = self._clock.monotonic_ns()
        if started > deadline_ns:
            return "skipped", "budget_exceeded"
        since_close = started - self._clock.monotonic_ns_at(closes_at)
        self._broker.submit(
            Order(
                symbol=symbol,
                quantity=self._config.quantity,
                limit_price=quote.ask,
                stop_loss_frac=self._config.stop_loss_frac,
                take_profit_frac=self._config.take_profit_frac,
                decided_at=closes_at,
                submitted_at=closes_at + timedelta(microseconds=since_close // 1000),
            )
        )
        row.submit_ms = elapsed_ms(started, self._clock.monotonic_ns())
        if self._late(deadline_ns):
            self._broker.cancel(symbol)
            return "skipped", "submit_budget_exceeded"
        return "order", "up_above_threshold"

    def _news(
        self, row: DecisionRow, symbol: str, closes_at: datetime
    ) -> tuple[dict | None, str | None]:
        """(news features, None), or (None, why) if any needed judgment is unavailable.

        Each newly arrived headline is judged once, and a failure is not retried: it
        blocks the symbol for as long as the headline is within the lookback. The
        judgment calls count against this bar's budget.
        """
        items = self._data.news(symbol, closes_at)
        needed = visible_news(items, symbol, closes_at)
        for item in needed:
            if (symbol, item.news_id) in self._judgments:
                continue
            reply = self._client.judge_news(news_state(item))
            judgment = reply.judgment if reply.reason is None else None
            failure = None if judgment else reply.reason or "missing_judgment"
            self._judgments[(symbol, item.news_id)] = (judgment, failure)
            row.alert = row.alert or reply.alert
            if reply.cost is not None:
                row.cost = (row.cost or 0) + reply.cost
            self._log.news(
                NewsRow(
                    run_id=self._run_id,
                    ts=closes_at,
                    news_id=item.news_id,
                    symbol=symbol,
                    model=reply.model,
                    question_hash=question_hash(NEWS_QUESTIONS),
                    reason=reply.reason,
                    served_model=reply.served_model,
                    provider=reply.provider,
                    alert=reply.alert,
                    cost=reply.cost,
                    latency_ms=reply.latency_ms,
                    material_probability=judgment.material_probability if judgment else None,
                    tone=judgment.tone if judgment else None,
                )
            )
        for item in needed:
            _, failure = self._judgments[(symbol, item.news_id)]
            if failure:
                return None, failure
        judged = {i.news_id: self._judgments[(symbol, i.news_id)][0] for i in needed}
        threshold = self._config.news_material_threshold
        return news_features(items, judged, symbol, closes_at, threshold), None
