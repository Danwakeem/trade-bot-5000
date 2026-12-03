"""The fake broker's fill rules. Entry 100, stop 99 (1%), target 102 (2%)."""

from datetime import timedelta

import pytest
from helpers import bar, minute

from tradebot.broker import FakeBroker, Order


def order_at(n, quantity=1, stop=0.01, target=0.02, delay=timedelta(0)):
    """Decided at minute `n`; with no delay the bar starting at `n` is the entry bar."""
    return Order("SYNA", quantity, 100.0, stop, target, minute(n), minute(n) + delay)


ORDER = order_at(10, quantity=3)


def run(*bars, order=ORDER):
    broker = FakeBroker()
    broker.submit(order)
    trades = [t for b in bars for t in broker.on_bar(b)]
    return broker, trades


def flat(n, **changes):
    values = {"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.2} | changes
    return bar(n, **values)


def only(trades):
    assert len(trades) == 1
    return trades[0]


def test_stop_fills_when_stop_and_target_are_both_inside_one_bar():
    _, trades = run(flat(10), flat(11, high=103.0, low=98.0, close=102.5))
    trade = only(trades)
    assert (trade.exit_reason, trade.exit_price) == ("stop", pytest.approx(99.0))
    assert (trade.entry_price, trade.quantity, trade.exit_ts) == (100.0, 3, minute(12))


def test_target_alone_fills_at_the_target():
    trade = only(run(flat(10), flat(11, high=105.0))[1])
    assert (trade.exit_reason, trade.exit_price) == ("target", pytest.approx(102.0))


def test_a_gap_through_the_stop_fills_at_the_worse_open():
    trade = only(run(flat(10), flat(11, open=97.0, high=97.5, low=96.0))[1])
    assert (trade.exit_reason, trade.exit_price) == ("stop", 97.0)


def test_on_the_entry_bar_the_stop_can_fill_but_the_target_cannot():
    trade = only(run(flat(10, high=110.0, low=98.0))[1])
    assert trade.exit_reason == "stop"
    broker, trades = run(flat(10, high=110.0))
    assert trades == [] and broker.is_busy("SYNA")


def test_unfilled_limit_expires_after_one_bar():
    above = flat(10, open=100.5, high=101.0, low=100.0)  # touches, does not trade through
    broker, trades = run(above, flat(11))
    assert trades == [] and not broker.is_busy("SYNA")


def test_a_limit_does_not_fill_after_a_data_gap_or_from_an_earlier_bar():
    broker, _ = run(flat(11))
    assert not broker.is_busy("SYNA")
    broker, _ = run(flat(9))
    assert broker.is_busy("SYNA")  # still waiting for its own bar


def test_time_exit_five_minutes_after_the_decision():
    bars = [flat(n) for n in range(10, 14)] + [flat(14, close=100.4)]
    trade = only(run(*bars)[1])
    assert (trade.exit_reason, trade.exit_price) == ("time", 100.4)
    assert trade.exit_ts - trade.decided_at == timedelta(minutes=5)


def test_missing_deadline_bar_exits_at_the_next_open():
    trade = only(run(flat(10), flat(18, open=99.7, high=110.0))[1])
    assert (trade.exit_reason, trade.exit_price, trade.exit_ts) == ("time", 99.7, minute(18))


def test_nothing_is_held_past_the_session():
    last = 389  # 15:59 New York
    assert only(run(flat(last), order=order_at(last))[1]).exit_reason == "session_end"
    next_day = bar(1440, open=90, high=90, low=90, close=90)
    trade = only(run(flat(388), next_day, order=order_at(388))[1])
    assert (trade.exit_reason, trade.exit_price) == ("session_end", 100.2)


def test_close_all_and_cancel():
    broker, _ = run(flat(10))
    broker.cancel("SYNA")  # does not drop an open position
    assert only(broker.close_all("end_of_data")).exit_price == 100.2
    assert not broker.is_busy("SYNA")


@pytest.mark.parametrize("quantity,stop,target", [(0, 0.01, 0.02), (-1, 0.01, 0.02), (1, 0, 0.02)])
def test_orders_must_be_long_with_exits(quantity, stop, target):
    with pytest.raises(ValueError):
        FakeBroker().submit(order_at(10, quantity, stop, target))


def test_nothing_fills_from_trading_before_the_order_existed():
    order = order_at(10, delay=timedelta(milliseconds=1490))
    # The only prices below the limit are in the minute already under way at submission.
    dipped = flat(10, open=99.0, high=101.0, low=98.0, close=101.0)
    above = flat(11, open=101.0, high=101.5, low=100.5, close=101.0)
    broker, trades = run(dipped, order=order)
    assert trades == [] and broker.is_busy("SYNA")
    assert broker.on_bar(above) == [] and not broker.is_busy("SYNA")  # expired unfilled


def test_a_delayed_order_enters_on_the_first_whole_minute_after_submission():
    order = order_at(10, delay=timedelta(milliseconds=300))
    broker, trades = run(flat(10), flat(11), order=order)
    assert trades == [] and broker.is_busy("SYNA")
    trade = only(broker.close_all("end_of_data"))
    assert trade.entry_ts == minute(11) > order.submitted_at


def test_a_bar_opening_below_the_stop_never_exits_above_its_open():
    trade = only(run(flat(10, open=97.0, high=97.5, low=96.0, close=97.0))[1])
    assert (trade.exit_reason, trade.exit_price) == ("stop", 97.0)


def test_an_order_cannot_be_submitted_before_its_decision():
    with pytest.raises(ValueError):
        FakeBroker().submit(order_at(10, delay=-timedelta(seconds=1)))
