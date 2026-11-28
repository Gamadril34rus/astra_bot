import pytest

from astra_bot.decision.tu_signal_consensus import VoteCounts
from astra_bot.decision.tu_signal_source import (
    TU_SLUGS,
    page_url,
    parse_dom_counts,
)


def payload(**overrides):
    result = {
        "active_label": "30 MIN",
        "timeframe_markers": ["30m", "30m", "30m"],
        "ma_buy": "0",
        "ma_neutral": 0,
        "ma_sell": "12",
        "indicator_buy": "1",
        "indicator_neutral": "5",
        "indicator_sell": "19",
    }
    result.update(overrides)
    return result


def test_tu_page_slugs_cover_five_live_feed_symbols():
    assert set(TU_SLUGS) == {
        "BTC-USDT", "ETH-USDT", "SOL-USDT", "HYPE-USDT", "INJ-USDT"
    }
    assert page_url("BTC-USDT").endswith("/btc-usd/signals/")
    assert page_url("ETH-USDT").endswith("/ethusd/signals/")
    assert page_url("SOL-USDT").endswith("/solana/signals/")
    assert page_url("HYPE-USDT").endswith("/hype-usd/signals/")
    assert page_url("INJ-USDT").endswith("/inj-usd/signals/")


def test_parse_dom_counts_preserves_ma_and_indicator_buckets():
    parsed = parse_dom_counts(payload(), expected_timeframe="30m")
    assert parsed.moving_averages == VoteCounts(buy=0, neutral=0, sell=12)
    assert parsed.indicators == VoteCounts(buy=1, neutral=5, sell=19)
    assert parsed.combined == VoteCounts(buy=1, neutral=5, sell=31)


def test_parse_dom_counts_accepts_one_hour():
    parsed = parse_dom_counts(
        payload(
            active_label="1 HOUR",
            timeframe_markers=["1h", "1h", "1h"],
            ma_buy=3,
            ma_sell=9,
            indicator_buy=6,
            indicator_neutral=5,
            indicator_sell=14,
        ),
        expected_timeframe="1h",
    )
    assert parsed.combined == VoteCounts(buy=9, neutral=5, sell=23)


@pytest.mark.parametrize(
    ("raw", "timeframe"),
    [
        (payload(active_label="1 HOUR"), "30m"),
        (payload(timeframe_markers=["1h"]), "30m"),
        (payload(indicator_sell="bad"), "30m"),
        (payload(ma_buy=-1), "30m"),
    ],
)
def test_dom_parser_fails_closed_on_bad_or_mismatched_data(raw, timeframe):
    with pytest.raises(ValueError):
        parse_dom_counts(raw, expected_timeframe=timeframe)


def test_unknown_symbol_is_rejected():
    with pytest.raises(ValueError):
        page_url("DOGE-USDT")
