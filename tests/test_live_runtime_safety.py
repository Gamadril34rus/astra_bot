"""Regression tests for live API and state-persistence safety."""

import json

import pytest
from astra_bot.adapters.bingx import client as bingx_client_module
from astra_bot.adapters.bingx.client import BINGX_SWAP_V2_PREFIX
from astra_bot.adapters.bingx.client_live import LiveBingXClient
from astra_bot.decision import live_positions
from scripts.zeus_live_clock import _accumulate_funding_day, _reconcile_or_block_entries


@pytest.mark.asyncio
async def test_live_client_uses_bounded_http_timeout(monkeypatch):
    captured = {}

    class FakeSession:
        closed = False

        async def close(self):
            self.closed = True

    def fake_session(**kwargs):
        captured.update(kwargs)
        return FakeSession()

    monkeypatch.setattr(bingx_client_module.aiohttp, "ClientSession", fake_session)
    client = LiveBingXClient({"base_url": "https://open-api-vst.bingx.com"})
    await client.initialize()

    timeout = captured["timeout"]
    assert timeout.total == 25.0
    assert timeout.connect == 8.0
    assert timeout.sock_read == 15.0


@pytest.mark.asyncio
async def test_order_create_timeout_is_not_blindly_retried(monkeypatch):
    client = LiveBingXClient({"base_url": "https://open-api-vst.bingx.com"})
    calls = []

    async def fail_once(*args, **kwargs):
        calls.append((args, kwargs))
        raise TimeoutError("ambiguous order response")

    async def retry_must_not_run(*args, **kwargs):
        raise AssertionError("order creation must not be automatically retried")

    monkeypatch.setattr(client, "_request_once", fail_once)
    monkeypatch.setattr(client, "_request_retryable", retry_must_not_run)

    with pytest.raises(TimeoutError):
        await client._request("POST", f"{BINGX_SWAP_V2_PREFIX}/trade/order", params={})

    assert len(calls) == 1


def test_save_positions_writes_valid_json_without_temp_files(tmp_path):
    path = tmp_path / "positions.json"
    plans = {"BTC-USDT|long": {"symbol": "BTC-USDT", "side": "long", "qty": "0.1"}}

    live_positions.save_positions(plans, path)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["positions"] == plans
    assert list(tmp_path.iterdir()) == [path]


def test_failed_atomic_replace_preserves_previous_positions(monkeypatch, tmp_path):
    path = tmp_path / "positions.json"
    original = {"BTC-USDT|long": {"symbol": "BTC-USDT", "side": "long"}}
    live_positions.save_positions(original, path)

    def fail_replace(source, target):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(live_positions.os, "replace", fail_replace)
    with pytest.raises(OSError):
        live_positions.save_positions({"ETH-USDT|short": {"symbol": "ETH-USDT"}}, path)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["positions"] == original
    assert len(list(tmp_path.iterdir())) == 1


def test_corrupt_position_state_fails_closed(tmp_path):
    path = tmp_path / "positions.json"
    original = "{truncated"
    path.write_text(original, encoding="utf-8")

    with pytest.raises(RuntimeError, match="live positions state is unreadable"):
        live_positions.load_positions(path)

    assert path.read_text(encoding="utf-8") == original


@pytest.mark.asyncio
async def test_reconcile_failure_blocks_entries_but_returns_to_live_tick(caplog):
    class FailingBroker:
        entries_allowed = True

        async def reconcile(self):
            raise ConnectionError("temporary BingX outage")

        def block_entries(self):
            self.entries_allowed = False

    broker = FailingBroker()
    result = await _reconcile_or_block_entries(broker)

    assert result == {"error": "ConnectionError", "entries_blocked": True}
    assert broker.entries_allowed is False
    assert "entries blocked for this tick" in caplog.text


@pytest.mark.asyncio
async def test_funding_poll_requests_only_funding_and_deduplicates_symbols(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    models = tmp_path / "models"
    models.mkdir()
    (models / "zeus_live_positions.json").write_text(
        json.dumps(
            {
                "positions": {
                    "BTC-USDT|long": {"symbol": "BTC-USDT", "side": "long"},
                    "BTC-USDT|short": {"symbol": "BTC-USDT", "side": "short"},
                    "ETH-USDT|short": {"symbol": "ETH-USDT", "side": "short"},
                }
            }
        ),
        encoding="utf-8",
    )

    class FundingClient:
        def __init__(self):
            self.calls = []

        async def get_realized_income(self, symbol, *, start_ms=None, income_types=None):
            self.calls.append((symbol, income_types))
            return [
                {
                    "_incomeType": "FUNDING_FEE",
                    "income": "-0.25",
                    "time": 1795900000000,
                },
                {
                    "_incomeType": "REALIZED_PNL",
                    "income": "9.0",
                    "time": 1795900000000,
                },
            ]

    client = FundingClient()
    total = await _accumulate_funding_day(client)

    assert {symbol for symbol, _ in client.calls} == {"BTC-USDT", "ETH-USDT"}
    assert len(client.calls) == 2
    assert all(types == ("FUNDING_FEE",) for _, types in client.calls)
    assert total == pytest.approx(-0.5)
