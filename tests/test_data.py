"""Loaders, configuration and the committed fixtures."""

import sys

import duckdb
import pytest
from helpers import FIXTURES, config

from tradebot.market import TABLES, read_parquet

sys.path.insert(0, str(FIXTURES))
from make_fixtures import build  # noqa: E402


def test_committed_fixtures_are_exactly_the_synthetic_generator_output():
    expected = build()
    for name in TABLES:
        assert read_parquet(FIXTURES / "market", name) == expected[name]


@pytest.mark.parametrize(
    "select,message",
    [
        ("'n' AS news_id, 'S' AS symbol, now() AS created_at, 'h' AS headline", "received_at"),
        (
            "'n' AS news_id, 'S' AS symbol, now() AS created_at,"
            " NULL::TIMESTAMPTZ AS received_at, 'h' AS headline, 's' AS summary",
            "NULL",
        ),
        (
            "'n' AS news_id, 'S' AS symbol, now() AS created_at,"
            " now()::TIMESTAMP AS received_at, 'h' AS headline, 's' AS summary",
            "received_at",
        ),
    ],
)
def test_news_without_a_usable_arrival_time_is_rejected(tmp_path, select, message):
    path = tmp_path / "news.parquet"
    duckdb.execute(f"COPY (SELECT {select}) TO '{path}' (FORMAT parquet)")
    with pytest.raises(ValueError, match=message):
        read_parquet(tmp_path, "news")


@pytest.mark.parametrize(
    "changes",
    [
        {"model": "typesafe/jev-latest"},
        {"stop_loss_frac": 0},
        {"take_profit_frac": float("nan")},
        {"quantity": 0},
        {"thresholds": {"typesafe/jev-1.14": 1.5}},
        {"symbols": ("A", "A")},
    ],
)
def test_bad_configuration_is_refused(changes):
    with pytest.raises(ValueError):
        config(**changes)
