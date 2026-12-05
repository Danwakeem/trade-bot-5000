"""Which headline judgments reach a bar's snapshot: those with u < tau, and no others
(plan §2.2; §4.1 step 1 before step 6; Appendix A2).

Production `SessionRunner`, `Dispatcher`, `PersistentCaller` and `drive`, on simulated time.
Only the connection is fake, and each reply is put in the inbox with its receipt stamp.
"""

import json
import threading
from datetime import timedelta

import pytest
from plan_helpers import JEV, SESSION, World, identity, ms, news_reply, warm_up

from tradebot import shadow, stream
from tradebot.decision import CallOutcome, PersistentCaller, classify

US = timedelta(microseconds=1)
BAR = 60
TAU, KAPPA = SESSION.tau(BAR), SESSION.kappa(BAR)


class SteppedInbox(stream.Inbox):
    """Simulated time passes only while the driver waits for input."""

    def __init__(self, clock):
        super().__init__(clock)
        self.stepped = clock

    def drain(self, wait_s=0, everything=False):
        self.stepped.advance(wait_s * 1000)
        return super().drain(0, everything)


class Wire:
    """Records what is posted and when; no reply ever comes."""

    sock = None

    def __init__(self, clock, posted, sent):
        self.clock, self.posted, self.sent = clock, posted, sent

    def connect(self):
        pass

    def close(self):
        pass

    def request(self, method, path, body, headers):
        self.posted.append((self.clock.now(), json.loads(body)))
        self.sent.release()

    def getresponse(self):
        raise ConnectionResetError


class Session:
    """One AAPL world with an earlier negative judgment, so that every snapshot here has a
    with-news request, and a second headline still waiting for its (positive) reply."""

    def __init__(self, root, classifier=None):
        self.world = world = World(root)
        self.runner, self.clock = world.runner, world.clock
        world.connect_news()
        earlier_at = TAU - timedelta(minutes=5)
        world.headline(earlier_at, article="0")
        world.judge(earlier_at, body=news_reply(tone="negative"))
        world.headline(TAU - timedelta(seconds=2), article="1")
        self.news_job, _ = self.runner.news_job(JEV, TAU - timedelta(seconds=2))
        world.market(BAR)
        world.market(BAR + 1)  # the receipt rule hides this from the snapshot of BAR
        self.clock.set(KAPPA - timedelta(seconds=2))
        self.inbox = SteppedInbox(self.clock)
        self.posted: list = []
        self.sent = threading.Semaphore(0)

        def make_caller():
            wire = Wire(self.clock, self.posted, self.sent)
            caller = PersistentCaller("k" * 20, self.clock, connect=lambda: wire)
            caller._dead = lambda: False  # there is no socket to look at
            return caller

        self.dispatcher = shadow.Dispatcher(
            make_caller, self.inbox, self.clock, workers=8, classifier=classifier
        )
        self.news: dict[int, dict] = {}  # bar -> JEV's news features at its snapshot

    def reply(self, received, body=None):
        outcome = CallOutcome(received - ms(300), received, 300.0, 200, body or news_reply(), None)
        self.dispatcher._publish(self.runner, self.news_job, outcome)

    def snapshot(self, i):
        warm_up(self.dispatcher, 8)  # in a session, scheduled before each kappa
        jobs = self.runner.snapshot(i)
        self.news[i] = self.runner._cases[i]["AAPL"]["news"][JEV]
        self.dispatcher.dispatch(self.runner, jobs)
        for _ in jobs:  # time must not move on while a send is still due
            assert self.sent.acquire(timeout=10), "a price call was not sent"

    def run(self, *bars):
        events = [(SESSION.kappa(i), lambda i=i: self.snapshot(i)) for i in bars]
        try:
            shadow.drive(events, self.runner, self.inbox, self.clock)
        finally:
            self.dispatcher.stop()
            self.runner.join_commits()

    def with_news(self, i):
        """(send time, request body) of JEV's with-news call for bar `i`."""
        start, end = SESSION.kappa(i), SESSION.sigma(i)
        (found,) = [
            (at, body)
            for at, body in self.posted
            if start <= at < end and body["model"] == JEV and "news" in body.get("state", {})
        ]
        return found


EARLIER_ONLY = {
    "news_material_pos_15m": 0,
    "news_material_neg_15m": 1,
    "news_material_60m": 1,
    "news_minutes_since_material": 4,
    "news_last_material_tone": "negative",
    "news_any_60m": 1,
}
WITH_REPLY = {
    "news_material_pos_15m": 1,
    "news_material_neg_15m": 1,
    "news_material_60m": 2,
    "news_minutes_since_material": 0,
    "news_last_material_tone": "positive",
    "news_any_60m": 2,
}


def assert_news(session, i, expected):
    assert session.news[i] == expected
    assert session.with_news(i)[1]["state"]["news"].items() >= expected.items()


def without_the_reply(root):
    session = Session(root)
    session.run(BAR)
    assert_news(session, BAR, EARLIER_ONLY)
    return session


@pytest.mark.parametrize("before", [US, ms(1)])
def test_a_reply_before_tau_changes_that_bars_features_and_request(tmp_path, before):
    (tmp_path / "control").mkdir()
    control = without_the_reply(tmp_path / "control")
    session = Session(tmp_path)
    session.reply(TAU - before)
    session.run(BAR)
    assert_news(session, BAR, WITH_REPLY)
    assert session.with_news(BAR)[1] != control.with_news(BAR)[1]


@pytest.mark.parametrize(
    "received",
    [TAU, KAPPA - US, KAPPA, KAPPA + US],
    ids=["at_tau", "before_kappa", "at_kappa", "after_kappa"],
)
def test_a_reply_from_tau_on_waits_for_the_next_bar(tmp_path, received):
    (tmp_path / "control").mkdir()
    control = without_the_reply(tmp_path / "control")
    session = Session(tmp_path)
    session.reply(received)
    session.run(BAR, BAR + 1)
    assert_news(session, BAR, EARLIER_ONLY)
    assert session.with_news(BAR)[1] == control.with_news(BAR)[1]
    minutes = (SESSION.tau(BAR + 1) - received) // timedelta(minutes=1)  # 1 only from tau
    assert_news(session, BAR + 1, WITH_REPLY | {"news_minutes_since_material": minutes})
    (judged,) = session.world.rows("judgments", "article_id = '1'")  # it did arrive
    assert judged["tone"] == "positive"


def expensive_valid_reply() -> bytes:
    """Tiny probabilities that make the exact sum check costly, but valid."""
    data = json.loads(news_reply())
    data["answers"]["tone"]["probabilities"] = {"positive": "A", "negative": "B", "neutral": "C"}
    text = json.dumps(data)
    for mark, literal in zip("ABC", ("1", "3e-262144", "7e-262143"), strict=True):
        text = text.replace(f'"{mark}"', literal)
    return text.encode()


class StillClassifying:
    """The real classifier process, but its answer is not `done` until it is waited for,
    and waiting for it takes simulated time up to kappa + 40 ms."""

    def __init__(self, pool, clock):
        self.pool, self.clock = pool, clock
        self.waited_from: list = []

    def submit(self, runner, job, outcome):
        if job.kind != "news":
            return None
        real = self.pool.submit(runner, job, outcome)
        assert real is not None
        outer = self

        class Pending:
            finished = False

            def done(self):
                return self.finished

            def result(self):
                outer.waited_from.append(outer.clock.now())
                value = real.result(30)
                outer.clock.set(max(outer.clock.now(), KAPPA + ms(40)))
                self.finished = True
                return value

        return Pending()


def test_a_reply_still_being_classified_at_kappa_is_waited_for(tmp_path):
    body = expensive_valid_reply()
    assert classify("news", 200, body, identity(JEV)).answer is not None
    pool = shadow.Classifier(processes=1)
    try:
        classifier = StillClassifying(pool, None)
        session = Session(tmp_path, classifier=classifier)
        classifier.clock = session.clock
        session.reply(TAU - ms(1), body)
        session.run(BAR)
    finally:
        pool.close()
    (waited_from,) = classifier.waited_from
    assert waited_from > KAPPA  # still unfinished when the snapshot came due
    assert_news(session, BAR, WITH_REPLY)
    sent = [at - KAPPA for at, _ in session.posted]
    assert len(sent) == 5  # four models, plus JEV's with-news call
    assert all(ms(40) <= delay <= ms(100) for delay in sent), sent
