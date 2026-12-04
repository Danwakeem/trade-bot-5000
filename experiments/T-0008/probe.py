"""T-0008 feasibility probe for a second study (mid-cap, news-driven stocks).

Pre-window data only (every date is on or before 2026-11-13). Reads no returns or
outcomes: from bars it reads only `t`, `v`, `vw` (daily, for a liquidity and price
band) and `t`, `v` (1-minute, for density); from quotes only `t`, `bp`, `ap`; from
news only `id`, `symbols`, `updated_at`. It never prints or writes a price, a quote
or a headline: the output JSON holds symbol lists, counts and summary statistics.

Run (stdlib only, keys from the environment, about 14 Alpaca calls per minute):

    scripts/with-keys python3 -I experiments/T-0008/probe.py SP400_LIST OUT_DIR

SP400_LIST is the S&P MidCap 400 constituent list from the Wikipedia revision
1385144038 (2026-11-12T02:50:20Z), one symbol per line.
"""

import datetime as dt
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DATA = "https://data.alpaca.markets"
MIN_INTERVAL_S = 4.2  # about 14 calls/min: study 1's download uses ~175 of the 200/min
MAX_CALLS = 1500
STUDY1 = ["SPY", "QQQ", "AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL", "TSLA", "AMD"]
N_PICK = 15
SEL_BARS = ("2026-08-03", "2026-10-30")  # daily bars for the liquidity and price band
SEL_NEWS = ("2026-10-01T00:00:00Z", "2026-11-01T00:00:00Z")  # headline ranking
MEAS_NEWS = ("2026-11-02T00:00:00Z", "2026-11-14T00:00:00Z")  # 10 sessions, out of selection
MEAS_DAYS = ["2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13"]
UTC_OFFSET_H = -5  # EST for every measured date (DST ended 2026-11-01)

calls = 0
last_call = 0.0
status_counts: dict[str, int] = {}


def get(path: str, params: dict) -> dict:
    global calls, last_call
    if calls >= MAX_CALLS:
        raise SystemExit("call cap reached")
    wait = MIN_INTERVAL_S - (time.monotonic() - last_call)
    if wait > 0:
        time.sleep(wait)
    url = DATA + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={
        "APCA-API-KEY-ID": os.environ["APCA_API_KEY_ID"],
        "APCA-API-SECRET-KEY": os.environ["APCA_API_SECRET_KEY"],
    })
    for attempt in range(3):
        last_call = time.monotonic()
        calls += 1
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                status_counts[str(r.status)] = status_counts.get(str(r.status), 0) + 1
                return json.load(r)
        except urllib.error.HTTPError as e:
            status_counts[str(e.code)] = status_counts.get(str(e.code), 0) + 1
            if e.code == 429 and attempt < 2:
                time.sleep(30)
                continue
            raise
    raise RuntimeError("unreachable")


def paged(path: str, params: dict, key: str, max_pages: int = 400):
    token, pages = None, 0
    while True:
        p = dict(params)
        if token:
            p["page_token"] = token
        body = get(path, p)
        pages += 1
        yield body.get(key) or ({} if key != "news" else [])
        token = body.get("next_page_token")
        if not token:
            return
        if pages >= max_pages:
            raise SystemExit(f"page cap reached on {path}")


def ts(s: str) -> dt.datetime:
    # RFC 3339 'Z' timestamps; nanoseconds truncated to microseconds (enough here).
    s = s.rstrip("Z")
    if "." in s:
        a, b = s.split(".")
        s = a + "." + b[:6].ljust(6, "0")
    return dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc)


def et_minutes(t: dt.datetime) -> float:
    loc = t + dt.timedelta(hours=UTC_OFFSET_H)
    return loc.hour * 60 + loc.minute + loc.second / 60 + loc.microsecond / 6e7


def q(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def rnd(x, n=2):
    return None if x is None else round(x, n)


def log(msg):
    print(f"[{dt.datetime.now(dt.timezone.utc):%H:%M:%S}] calls={calls} {msg}", flush=True)


def eligible_by_dv(universe):
    """Eligibility filter and dollar-volume order (selection period daily bars)."""
    dv: dict[str, list] = {s: [] for s in universe}
    px: dict[str, list] = {s: [] for s in universe}
    sessions = set()
    for chunk in (universe[i:i + 100] for i in range(0, len(universe), 100)):
        for bars in paged("/v2/stocks/bars", {
            "symbols": ",".join(chunk), "timeframe": "1Day", "start": SEL_BARS[0],
            "end": SEL_BARS[1], "feed": "sip", "adjustment": "raw", "limit": 10000,
        }, "bars"):
            for sym, rows in bars.items():
                for b in rows:
                    sessions.add(b["t"][:10])
                    dv[sym].append(b["v"] * b["vw"])
                    px[sym].append(b["vw"])
    elig = [s for s in universe if len(dv[s]) >= 0.8 * len(sessions)
            and 10 <= statistics.median(px[s]) <= 500]
    if not elig:
        raise SystemExit("eligibility rule produced an empty set")
    med = {s: statistics.median(dv[s]) for s in elig}
    return sorted(elig, key=lambda s: (-med[s], s))


def index_news(universe, out_dir):
    """Index-wide news-bar count on one basis: (article, symbol) pairs.

    Every eligible symbol, full ET calendar days 2026-11-02..2026-11-13
    (05:00Z..05:00Z, EST). One article tagged with k eligible symbols gives k pairs,
    and each pair can make news bars for its own symbol. Same clock as plan v1.2:
    arrival = updated_at + 120 s; news bar = eligible tau (bars 30..378) with an
    arrival in [max(tau - 60 min, 08:55), tau).
    """
    elig = eligible_by_dv(universe)
    eset = set(elig)
    pairs: dict[str, list] = {s: [] for s in elig}
    seen, n_art, tags = set(), 0, []
    for chunk in (elig[i:i + 100] for i in range(0, len(elig), 100)):
        for arts in paged("/v1beta1/news", {
            "symbols": ",".join(chunk), "start": "2026-11-02T05:00:00Z",
            "end": "2026-11-14T05:00:00Z", "limit": 50, "sort": "asc",
        }, "news"):
            for a in arts:
                if a["id"] in seen:  # global de-duplication across chunks
                    continue
                seen.add(a["id"])
                n_art += 1
                syms = sorted(set(a.get("symbols") or []) & eset)
                tags.append(len(syms))
                arr = ts(a["updated_at"]) + dt.timedelta(seconds=120)
                for s in syms:
                    pairs[s].append(arr)
    days = [dt.date(2026, 11, d) for d in range(2, 14) if dt.date(2026, 11, d).weekday() < 5]
    nb_total, pair_total, pair_hours, sym_nb = 0, 0, 0, []
    for s in elig:
        nb_s = 0
        for day in days:
            mins = sorted(et_minutes(a) for a in pairs[s]
                          if (a + dt.timedelta(hours=UTC_OFFSET_H)).date() == day)
            pair_total += len(mins)
            pair_hours += sum(1 for m in mins if 8 * 60 + 55 <= m < 16 * 60)
            for i in range(30, 379):
                tau = 9 * 60 + 30 + i + 1
                if any(max(tau - 60, 8 * 60 + 55) <= m < tau for m in mins):
                    nb_s += 1
        sym_nb.append(nb_s / len(days))
        nb_total += nb_s
    res = {
        "eligible_symbols": len(elig), "sessions": len(days),
        "articles_unique": n_art,
        "article_symbol_pairs_per_session": rnd(pair_total / len(days), 1),
        "pairs_arriving_0855_1600_ET_per_session": rnd(pair_hours / len(days), 1),
        "eligible_tags_per_article_mean": rnd(statistics.mean(tags), 3),
        "articles_with_2plus_eligible_tags": sum(1 for k in tags if k >= 2),
        "news_bars_per_session_total": rnd(nb_total / len(days), 1),
        "news_bars_per_pair_in_hours": rnd(nb_total / pair_hours if pair_hours else None, 2),
        "symbols_with_zero_news_bars": sum(1 for x in sym_nb if x == 0),
        "news_bars_per_symbol_session_p50_p90_max": [rnd(q(sym_nb, .5), 1), rnd(q(sym_nb, .9), 1), rnd(max(sym_nb), 1)],
        "calls": calls, "http_status_counts": status_counts,
    }
    json.dump(res, open(os.path.join(out_dir, "index_news.json"), "w"), indent=1)
    log("index news done")


def main():
    if sys.argv[1] == "index-news":
        universe = [s.strip() for s in open(sys.argv[2]) if s.strip()]
        return index_news(universe, sys.argv[3])
    universe = [s.strip() for s in open(sys.argv[1]) if s.strip()]
    out_dir = sys.argv[2]
    out: dict = {"universe_size": len(universe)}

    # 1. Daily bars, selection period: median dollar volume (v*vw) and median vw.
    dv: dict[str, list] = {s: [] for s in universe}
    px: dict[str, list] = {s: [] for s in universe}
    sessions = set()
    for chunk in (universe[i:i + 100] for i in range(0, len(universe), 100)):
        for bars in paged("/v2/stocks/bars", {
            "symbols": ",".join(chunk), "timeframe": "1Day", "start": SEL_BARS[0],
            "end": SEL_BARS[1], "feed": "sip", "adjustment": "raw", "limit": 10000,
        }, "bars"):
            for sym, rows in bars.items():
                for b in rows:
                    sessions.add(b["t"][:10])
                    dv[sym].append(b["v"] * b["vw"])
                    px[sym].append(b["vw"])
    n_sess = len(sessions)
    log(f"daily bars done, sessions={n_sess}")
    elig = []
    reasons = {"few_sessions": 0, "price_band": 0}
    for s in universe:
        if len(dv[s]) < 0.8 * n_sess:
            reasons["few_sessions"] += 1
            continue
        m = statistics.median(px[s])
        if not 10 <= m <= 500:
            reasons["price_band"] += 1
            continue
        elig.append(s)
    med_dv = {s: statistics.median(dv[s]) for s in elig}
    by_dv = sorted(elig, key=lambda s: (-med_dv[s], s))
    out["selection"] = {"sessions": n_sess, "eligible": len(elig), "excluded": reasons}
    u1 = by_dv[:N_PICK]

    # 2. News, selection month: headline counts per symbol (all 400 in the query).
    oct_counts = {s: 0 for s in universe}
    n_articles = 0
    for chunk in (universe[i:i + 100] for i in range(0, len(universe), 100)):
        seen = set()
        for arts in paged("/v1beta1/news", {
            "symbols": ",".join(chunk), "start": SEL_NEWS[0], "end": SEL_NEWS[1],
            "limit": 50, "sort": "asc",
        }, "news"):
            for a in arts:
                if a["id"] in seen:
                    continue
                seen.add(a["id"])
                n_articles += 1
                for s in a.get("symbols") or []:
                    if s in chunk:
                        oct_counts[s] += 1
    log(f"october news done, articles(chunk-unique)={n_articles}")
    top_half = set(by_dv[: len(by_dv) // 2])
    u2_pool = [s for s in elig if s in top_half]
    u2 = sorted(u2_pool, key=lambda s: (-oct_counts[s], -med_dv[s], s))[:N_PICK]
    if not u1 or not u2:
        raise SystemExit("a selection rule produced an empty group")
    oct_all = [oct_counts[s] for s in elig]
    out["october_headlines_eligible"] = {
        "n": len(oct_all), "zero": sum(1 for c in oct_all if c == 0),
        "median": statistics.median(oct_all), "p90": q(oct_all, 0.9), "max": max(oct_all),
    }
    out["U1"] = u1
    out["U2"] = u2
    out["U2_october_counts"] = {s: oct_counts[s] for s in u2}
    out["U1_october_counts"] = {s: oct_counts[s] for s in u1}
    out["overlap_U1_U2"] = sorted(set(u1) & set(u2))
    json.dump(out, open(os.path.join(out_dir, "summary.json"), "w"), indent=1)

    cand = sorted(set(u1) | set(u2))
    groups = {"U1": u1, "U2": u2, "S1": STUDY1}

    # 3. News, measurement period (out of selection), for candidates and study 1.
    meas_syms = cand + STUDY1
    arrivals: dict[str, list] = {s: [] for s in meas_syms}
    seen = set()
    for arts in paged("/v1beta1/news", {
        "symbols": ",".join(meas_syms), "start": MEAS_NEWS[0], "end": MEAS_NEWS[1],
        "limit": 50, "sort": "asc",
    }, "news"):
        for a in arts:
            if a["id"] in seen:
                continue
            seen.add(a["id"])
            arr = ts(a["updated_at"]) + dt.timedelta(seconds=120)
            for s in a.get("symbols") or []:
                if s in arrivals:
                    arrivals[s].append(arr)
    log("measurement news done")
    meas_sessions = []
    d = dt.date(2026, 11, 2)
    while d <= dt.date(2026, 11, 13):
        if d.weekday() < 5:
            meas_sessions.append(d)
        d += dt.timedelta(days=1)
    news = {}
    for g, syms in groups.items():
        per_sym_day, in_hours, total, news_bar = [], 0, 0, []
        for s in syms:
            for day in meas_sessions:
                day_arr = [a for a in arrivals[s] if (a + dt.timedelta(hours=UTC_OFFSET_H)).date() == day]
                per_sym_day.append(len(day_arr))
                total += len(day_arr)
                mins = sorted(et_minutes(a) for a in day_arr)
                in_hours += sum(1 for m in mins if 8 * 60 + 55 <= m < 16 * 60)
                # eligible decisions tau = 10:01 .. 15:49 (bars 30..378); news bar if an
                # arrival lies in [tau - 60 min, tau) and inside the 08:55 connect window.
                nb = 0
                for i in range(30, 379):
                    tau = 9 * 60 + 30 + i + 1
                    if any(max(tau - 60, 8 * 60 + 55) <= m < tau for m in mins):
                        nb += 1
                news_bar.append(nb / 349)
        news[g] = {
            "sessions": len(meas_sessions), "symbols": len(syms),
            "headlines_per_symbol_day_mean": rnd(total / len(per_sym_day)),
            "headlines_per_symbol_day_median": statistics.median(per_sym_day),
            "symbol_days_with_zero": sum(1 for c in per_sym_day if c == 0),
            "symbol_days": len(per_sym_day),
            "share_arriving_0855_1600_ET": rnd(in_hours / total if total else None, 3),
            "news_bar_share_mean": rnd(statistics.mean(news_bar), 3),
            "news_bars_per_session_all_symbols": rnd(sum(news_bar) * 349 / len(meas_sessions), 1),
        }
    out["news_measurement"] = news
    json.dump(out, open(os.path.join(out_dir, "summary.json"), "w"), indent=1)

    # 4. IEX 1-minute bars, measurement week: bar density over eligible bars.
    bar_present = {s: [] for s in meas_syms}
    for day in MEAS_DAYS:
        have = {s: set() for s in meas_syms}
        for bars in paged("/v2/stocks/bars", {
            "symbols": ",".join(meas_syms), "timeframe": "1Min",
            "start": f"{day}T14:30:00Z", "end": f"{day}T20:59:59Z", "feed": "iex",
            "limit": 10000,
        }, "bars"):
            for sym, rows in bars.items():
                for b in rows:
                    have[sym].add(int(et_minutes(ts(b["t"])) - 570))
        for s in meas_syms:
            bar_present[s].append(sum(1 for i in range(30, 379) if i in have[s]) / 349)
    log("iex bars done")

    # 5. Quotes at sampled decision times (12 per day: 10:01, 10:31, ..., 15:31 ET),
    #    both feeds, 5-second lookback (the plan's freshness limit).
    sample = {"iex": {s: [] for s in meas_syms}, "sip": {s: [] for s in meas_syms}}
    for day in MEAS_DAYS:
        for k in range(12):
            tau_et = 10 * 60 + 1 + 30 * k
            tau = dt.datetime.fromisoformat(day).replace(tzinfo=dt.timezone.utc) + \
                dt.timedelta(minutes=tau_et - UTC_OFFSET_H * 60)
            start = tau - dt.timedelta(seconds=5)
            for feed in ("sip", "iex"):
                last = {}
                for quotes in paged("/v2/stocks/quotes", {
                    "symbols": ",".join(meas_syms), "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "end": tau.strftime("%Y-%m-%dT%H:%M:%SZ"), "feed": feed, "limit": 10000,
                }, "quotes", max_pages=40):
                    for sym, rows in quotes.items():
                        for r in rows:
                            bp, ap = r.get("bp"), r.get("ap")
                            if not (isinstance(bp, (int, float)) and isinstance(ap, (int, float))):
                                continue
                            if not (math.isfinite(bp) and math.isfinite(ap) and 0 < bp <= ap):
                                continue
                            t = ts(r["t"])
                            if sym not in last or t >= last[sym][0]:
                                last[sym] = (t, bp, ap)
                for s in meas_syms:
                    if s in last:
                        t, bp, ap = last[s]
                        sample[feed][s].append(("fresh", 1e4 * (ap - bp) / ((ap + bp) / 2), (tau - t).total_seconds()))
                    else:
                        sample[feed][s].append(("stale", None, None))
        log(f"sampled quotes {day} done")

    quotes = {}
    for g, syms in groups.items():
        row = {"bar_density_eligible_mean": rnd(statistics.mean(x for s in syms for x in bar_present[s]), 3),
               "bar_density_min_symbol": rnd(min(statistics.mean(bar_present[s]) for s in syms), 3)}
        for feed in ("iex", "sip"):
            obs = [o for s in syms for o in sample[feed][s]]
            fresh = [o for o in obs if o[0] == "fresh"]
            spreads = [o[1] for o in fresh]
            per_sym_med = [statistics.median([o[1] for o in sample[feed][s] if o[0] == "fresh"])
                           for s in syms if any(o[0] == "fresh" for o in sample[feed][s])]
            row[feed] = {
                "samples": len(obs), "fresh_5s_share": rnd(len(fresh) / len(obs), 3),
                "age_s_median_when_fresh": rnd(q([o[2] for o in fresh], 0.5), 3),
                "spread_bps_median": rnd(q(spreads, 0.5)), "spread_bps_mean": rnd(statistics.mean(spreads) if spreads else None),
                "spread_bps_p90": rnd(q(spreads, 0.9)),
                "symbol_median_spread_bps_min": rnd(min(per_sym_med) if per_sym_med else None),
                "symbol_median_spread_bps_max": rnd(max(per_sym_med) if per_sym_med else None),
            }
        quotes[g] = row
    out["quotes_measurement"] = quotes
    out["calls"] = calls
    out["http_status_counts"] = status_counts
    json.dump(out, open(os.path.join(out_dir, "summary.json"), "w"), indent=1)
    log("done")


if __name__ == "__main__":
    main()
