"""`status.session_status` over every combination of its inputs (plan §1.7, §7.6, C8.5)."""

import itertools
from dataclasses import fields

from tradebot import status
from tradebot.status import (
    EXCLUDED,
    PENDING,
    REFUSE,
    SAMPLE_DAY,
    UNSEALABLE,
    Inputs,
    session_status,
)

FLAGS = (False, True)
DOMAIN = {
    "recorded": status.RECORDED,
    "coverage": status.COVERAGE,
    "seal": status.SEAL,
    "downloads": status.DOWNLOADS,
}


def every_input():
    names = [f.name for f in fields(Inputs)]
    for values in itertools.product(*(DOMAIN.get(n, FLAGS) for n in names)):
        yield Inputs(**dict(zip(names, values, strict=True)))


def expected(i: Inputs) -> tuple:
    """The same table, written again as plain code."""
    if i.coverage == "absent":
        evidence = i.recorded != "new" or i.seal != "absent" or i.downloads != "none" or i.traces
        if evidence or i.window_over:
            return REFUSE, status.NO_COVERAGE
        return PENDING, None
    terminal = i.claims_unsealable and i.retries_used and i.window_over
    if terminal and i.recorded != SAMPLE_DAY:
        return (EXCLUDED if i.recorded == EXCLUDED else UNSEALABLE), None
    if i.seal == "gone":
        return REFUSE, status.NO_SEAL
    if i.recorded == EXCLUDED:
        return EXCLUDED, None
    if i.recorded == UNSEALABLE:
        return UNSEALABLE, None
    if i.coverage == "unreadable":
        return REFUSE, status.UNREADABLE
    if i.recorded == SAMPLE_DAY:
        if i.seal != "verified":
            return EXCLUDED, status.MISMATCH
        if i.downloads != "complete":
            return REFUSE, status.LOST_DATA
        if i.contradiction or i.coverage != "finished" or not (i.execution_ok and i.support_ok):
            return REFUSE, status.CONTRADICTION
        return SAMPLE_DAY, None
    if i.seal == "mismatch" or i.recorded == "distrusted":
        over = i.window_over and (i.retries_used or i.seal == "verified")
        return (EXCLUDED if over else PENDING), status.MISMATCH
    if i.contradiction:
        return REFUSE, status.CONTRADICTION
    if i.coverage == "sealing":
        return PENDING, None
    if i.claims_unsealable:
        return (PENDING, None) if i.retries_used else (REFUSE, status.CONTRADICTION)
    if i.seal != "verified":
        return (REFUSE, status.CONTRADICTION) if i.retries_used else (PENDING, None)
    if i.downloads == "complete":
        if not i.execution_ok:
            return EXCLUDED, status.SHORT_COVERAGE
        if not i.support_ok:
            return EXCLUDED, status.SHORT_SUPPORT
        return SAMPLE_DAY, None
    if i.retries_used and i.window_over:
        return EXCLUDED, status.SHORT_DOWNLOAD
    return PENDING, None


def test_every_combination_matches_the_table():
    reached, count = set(), 0
    for inputs in every_input():
        row, outcome = status.decide_row(inputs)
        assert (outcome.kind, outcome.reason) == expected(inputs), (row, inputs)
        assert session_status(inputs) == outcome
        reached.add(row)
        count += 1
        # What may never happen, whatever the row.
        if outcome.kind == SAMPLE_DAY:
            assert inputs.seal == "verified" and inputs.downloads == "complete", inputs
            assert inputs.execution_ok and inputs.support_ok and not inputs.contradiction
            assert inputs.coverage == "finished" and not outcome.distrusted
        if inputs.coverage == "absent" and outcome.kind != REFUSE:
            assert (inputs.seal, inputs.downloads, inputs.window_over) == ("absent", "none", False)
            assert not inputs.traces
        # A terminal unsealable record never blocks, whatever seal hash it still names.
        if (
            inputs.claims_unsealable and inputs.retries_used and inputs.window_over
            and inputs.coverage != "absent" and inputs.recorded != SAMPLE_DAY
        ):  # fmt: skip
            assert outcome.kind in (UNSEALABLE, EXCLUDED), inputs
        if outcome.distrusted:
            assert outcome.kind != SAMPLE_DAY
    assert count == 7 * 4 * 5 * 3 * 2**7
    assert reached == {name for name, *_ in status.TABLE}  # no dead row
    assert all("§" in cite or "C8.5" in cite for _, cite, *_ in status.TABLE)


def after_close_would_write(seal_ok, downloaded, execution, support, used, completed) -> dict:
    done = downloaded and seal_ok
    return {
        "download_complete": downloaded, "seal_ok": seal_ok, "execution_ok": execution,
        "support_ok": support, "sample_day": done and execution and support,
        "resolved": done or used, "completed": completed,
        "unsealable": not seal_ok and not completed and used,
    }  # fmt: skip


def test_every_stored_flag_combination_present_absent_true_or_false():
    retries = {False: [], True: ["d"] * 5}
    for measured in itertools.product(FLAGS, repeat=5):
        seal_ok, downloaded, execution, support, used = measured
        done = downloaded and seal_ok
        consistent = [
            after_close_would_write(*measured, completed)
            for completed in ((True,) if done else FLAGS)
        ]
        for values in itertools.product((True, False, None), repeat=len(status.FINISHED_FLAGS)):
            record = {
                name: value
                for name, value in zip(status.FINISHED_FLAGS, values, strict=True)
                if value is not None  # absent
            } | {"retried_after": retries[used]}
            flags = {k: v for k, v in record.items() if k != "retried_after"}
            got = status.contradicts(record, seal_ok, downloaded, execution, support)
            assert got == (flags not in consistent), (measured, record)
