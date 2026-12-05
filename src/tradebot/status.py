"""What a session IS, for readiness: one pure function and its decision table.

`session_status(Inputs)` is the only place a session's status is decided. `TABLE` is read
top to bottom and the first row whose condition holds gives the answer. No stored flag of a
coverage record is believed: coverage, support, the seal and the downloads are recomputed
(`Inputs`), and a finished record that disagrees (`contradicts`) is an integrity problem.

Outcomes: PENDING and REFUSE block S*; SAMPLE_DAY counts; EXCLUDED and UNSEALABLE do not
count, need no seal hash and block nothing.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

PENDING, SAMPLE_DAY, EXCLUDED, UNSEALABLE, REFUSE = (
    "pending", "sample_day", "excluded", "unsealable", "refuse",
)  # fmt: skip

# Inputs.recorded: what the ledger already holds.
NEW, LISTED, WAITING, DISTRUSTED = "new", "listed", "waiting", "distrusted"
RECORDED = (NEW, LISTED, WAITING, DISTRUSTED, SAMPLE_DAY, EXCLUDED, UNSEALABLE)
COVERAGE = ("absent", "unreadable", "sealing", "finished")
# absent: no seal file, none named. gone: named or relied on, but no file. unnamed: a file
# the record does not name. verified / mismatch: the file against the named and relied hash.
SEAL = ("absent", "gone", "unnamed", "verified", "mismatch")
DOWNLOADS = ("none", "partial", "complete")  # "none": no execution QUOTE file at all

MISMATCH = "sealed log does not match its hash"
NO_COVERAGE, NO_SEAL = "coverage missing", "seal missing"
UNREADABLE, CONTRADICTION = "coverage record unreadable", "stored flags contradict the files"
LOST_DATA = "execution data of a sample day is missing"
SHORT_DOWNLOAD, SHORT_COVERAGE = "download incomplete", "execution coverage"
SHORT_SUPPORT = "support below half"

FINISHED_FLAGS = (
    "download_complete", "seal_ok", "execution_ok", "support_ok", "sample_day", "resolved",
    "completed", "unsealable",
)  # fmt: skip


@dataclass(frozen=True)
class Inputs:
    recorded: str  # one of RECORDED
    coverage: str  # one of COVERAGE
    seal: str  # one of SEAL
    downloads: str  # one of DOWNLOADS
    execution_ok: bool  # recomputed: §1.7 execution coverage, every symbol
    support_ok: bool  # recomputed: §1.7, at least half the eligible cases, C8.5 outages
    contradiction: bool  # a finished record's flags disagree with the recomputation
    # any other file or row of the session: quote files with or without their marker,
    # recorded stream files, shadow-log rows
    traces: bool
    claims_unsealable: bool  # the record's terminal "unsealable", never completed (§1.7)
    retries_used: bool  # the record lists all 5 retries
    window_over: bool  # 5 later regular sessions have closed (calendar)


@dataclass(frozen=True)
class Outcome:
    kind: str
    reason: str | None = None
    distrusted: bool = False  # the sealed log is never believed again


def contradicts(
    record: Mapping, seal_ok: bool, downloads_complete: bool, execution_ok: bool, support_ok: bool
) -> bool:
    """Whether a FINISHED record disagrees with what is recomputed now, by the after-close
    job's own definitions. A missing flag is a disagreement."""
    if any(type(record.get(name)) is not bool for name in FINISHED_FLAGS):
        return True
    done = downloads_complete and seal_ok
    used = len(record.get("retried_after", [])) >= 5
    expected = {
        "download_complete": downloads_complete,
        "seal_ok": seal_ok,
        "execution_ok": execution_ok,
        "support_ok": support_ok,
        "sample_day": done and execution_ok and support_ok,
        "resolved": done or used,
        "unsealable": not seal_ok and not record["completed"] and used,
    }
    # `completed` may stay true after a file goes bad, but cannot be false when done.
    return (done and not record["completed"]) or any(
        record[name] != value for name, value in expected.items()
    )


def _excluded_short(i: Inputs) -> str:
    if i.downloads != "complete":
        return SHORT_DOWNLOAD
    return SHORT_COVERAGE if not i.execution_ok else SHORT_SUPPORT


Row = tuple[str, str, Callable[[Inputs], bool], Callable[[Inputs], Outcome]]


def _gives(kind: str, reason: str | None = None, distrusted: bool = False):
    return lambda i: Outcome(kind, reason, distrusted)


# (row, plan citation, condition, outcome). Order matters.
TABLE: tuple[Row, ...] = (
    ("no coverage, but the ledger or genesis knows it", "§1.7 sealed log",
     lambda i: i.coverage == "absent" and i.recorded != NEW,
     _gives(REFUSE, NO_COVERAGE)),
    ("no coverage, but something of the session exists", "§1.7, §7.6 rule 3",
     lambda i: i.coverage == "absent"
     and (i.seal != "absent" or i.downloads != "none" or i.traces),
     _gives(REFUSE, NO_COVERAGE)),
    ("no coverage, nothing, still inside the retry window", "§7.6 rule 3",
     lambda i: i.coverage == "absent" and not i.window_over,
     _gives(PENDING)),
    ("no coverage, nothing, window over", "§7.6 rule 3",
     lambda i: i.coverage == "absent",
     _gives(REFUSE, NO_COVERAGE)),
    ("terminal unsealable, retries over: any seal hash left in the record is ignored",
     "§1.7 permanent seal failure; §7.6",
     lambda i: i.claims_unsealable and i.retries_used and i.window_over
     and i.recorded != SAMPLE_DAY,
     lambda i: Outcome(EXCLUDED if i.recorded == EXCLUDED else UNSEALABLE, distrusted=True)),
    ("a seal that is named or relied on has no file", "§1.7 hash check",
     lambda i: i.seal == "gone",
     _gives(REFUSE, NO_SEAL)),
    ("already excluded: for good", "§1.7 excluded from then on",
     lambda i: i.recorded == EXCLUDED,
     lambda i: Outcome(EXCLUDED, distrusted=True)),
    ("already unsealable: terminal", "§1.7 permanent seal failure",
     lambda i: i.recorded == UNSEALABLE,
     _gives(UNSEALABLE, distrusted=True)),
    ("record unreadable or not a written form", "§1.7; C8.5",
     lambda i: i.coverage == "unreadable",
     _gives(REFUSE, UNREADABLE)),
    ("completed sample day, seal now wrong: excluded, still resolved", "§1.7 hash check",
     lambda i: i.recorded == SAMPLE_DAY and i.seal != "verified",
     _gives(EXCLUDED, MISMATCH, True)),
    ("completed sample day whose execution data is gone", "§1.7 execution coverage",
     lambda i: i.recorded == SAMPLE_DAY and i.downloads != "complete",
     _gives(REFUSE, LOST_DATA)),
    ("mismatch, retries over: excluded", "§1.7 hash check; §7.6 rule 3",
     lambda i: (i.seal == "mismatch" or i.recorded == DISTRUSTED)
     and i.window_over and (i.retries_used or i.seal == "verified"),
     _gives(EXCLUDED, MISMATCH, True)),
    ("mismatch, retries still due", "§7.6 rule 3",
     lambda i: i.seal == "mismatch" or i.recorded == DISTRUSTED,
     _gives(PENDING, MISMATCH, True)),
    ("finished record disagrees with the files", "§1.7 sample day",
     lambda i: i.contradiction,
     _gives(REFUSE, CONTRADICTION)),
    ("completed sample day, all as before", "§1.7 sample day",
     lambda i: i.recorded == SAMPLE_DAY and i.coverage == "finished"
     and i.execution_ok and i.support_ok,
     _gives(SAMPLE_DAY)),
    ("completed sample day that no longer computes as one", "§1.7 sample day",
     lambda i: i.recorded == SAMPLE_DAY,
     _gives(REFUSE, CONTRADICTION)),
    ("after-close sealed and has not finished", "§1.7 sealed before download",
     lambda i: i.coverage == "sealing",
     _gives(PENDING)),
    ("claims unsealable too early", "§1.7 permanent seal failure",
     lambda i: i.claims_unsealable and not i.retries_used,
     _gives(REFUSE, CONTRADICTION)),
    ("claims unsealable before the fifth later close", "§7.6 rule 3",
     lambda i: i.claims_unsealable,
     _gives(PENDING)),
    ("no verified seal yet: being retried", "§1.7 a seal that fails is retried",
     lambda i: i.seal != "verified" and not i.retries_used,
     _gives(PENDING)),
    ("no verified seal, retries used, no terminal record", "§1.7 permanent seal failure",
     lambda i: i.seal != "verified",
     _gives(REFUSE, CONTRADICTION)),
    ("sealed, downloaded, covered and supported", "§1.7 sample day",
     lambda i: i.downloads == "complete" and i.execution_ok and i.support_ok,
     _gives(SAMPLE_DAY)),
    ("sealed and downloaded, below a threshold", "§1.7 execution coverage, sample day",
     lambda i: i.downloads == "complete",
     lambda i: Outcome(EXCLUDED, _excluded_short(i))),
    ("download incomplete after every retry", "§7.6 rule 3",
     lambda i: i.retries_used and i.window_over,
     _gives(EXCLUDED, SHORT_DOWNLOAD)),
    ("download incomplete, retries still due", "§7.6 rule 3",
     lambda i: True,
     _gives(PENDING)),
)  # fmt: skip


def decide_row(inputs: Inputs) -> tuple[str, Outcome]:
    for name, _, holds, outcome in TABLE:
        if holds(inputs):
            return name, outcome(inputs)
    raise RuntimeError("the table is total")  # the last row always holds


def session_status(inputs: Inputs) -> Outcome:
    return decide_row(inputs)[1]
