from __future__ import annotations

import pytest
from astra_bot.decision.tu_public_api import (
    EXPECTED_INDICATORS,
    api_url,
    parse_api_payload,
)


def _payload(ticker_id: int = 149):
    indicators = [{"type": name} for name in sorted(EXPECTED_INDICATORS)]
    indicators.append({"type": "moving_average"})

    def timeframe():
        return {
            "ma": {"buy": 8, "neutral": 1, "sell": 3},
            "ta": {"buy": 9, "neutral": 1, "sell": 3},
            "indicators": indicators,
        }

    return {
        "status": "success",
        "code": 200,
        "data": {"ticker_id": ticker_id, "m30": timeframe(), "h1": timeframe()},
    }


def test_api_url_maps_supported_symbols():
    assert "symbol=btc-usd" in api_url("BTC-USDT")
    assert "symbol=solana" in api_url("SOL-USDT")


def test_parse_api_payload_keeps_atomic_30m_and_1h_votes():
    result = parse_api_payload("BTC-USDT", _payload())
    assert set(result["timeframes"]) == {"30m", "1h"}
    assert result["timeframes"]["30m"].moving_averages.total == 12
    assert result["timeframes"]["1h"].indicators.total == 13
    assert result["provider_bar_close_time_utc"] is None
    assert result["alignment_verified"] is False


def test_parse_api_payload_rejects_wrong_ticker_id():
    with pytest.raises(ValueError, match="ticker_id mismatch"):
        parse_api_payload("BTC-USDT", _payload(ticker_id=150))


def test_parse_api_payload_rejects_wrong_vote_total():
    payload = _payload()
    payload["data"]["m30"]["ma"]["buy"] = 7
    with pytest.raises(ValueError, match="total must be 12"):
        parse_api_payload("BTC-USDT", payload)


def test_parse_api_payload_rejects_incomplete_indicator_inventory():
    payload = _payload()
    payload["data"]["h1"]["indicators"].pop()
    with pytest.raises(ValueError, match=r"inventory (?:size )?mismatch"):
        parse_api_payload("BTC-USDT", payload)


def test_parse_api_payload_rejects_duplicate_indicator_rows():
    payload = _payload()
    payload["data"]["m30"]["indicators"].append(
        payload["data"]["m30"]["indicators"][0]
    )
    with pytest.raises(ValueError, match="inventory size mismatch"):
        parse_api_payload("BTC-USDT", payload)
