"""Workflow resilience: optional data sources and Telegram must not block VST upkeep.

TU browser/poll assertions retired 2026-12 (deploy 3/4): TradingView steps are
gone from the live clock; see tests/retired_2026_12/test_live_clock_workflow_resilience_tu.py
"""

from pathlib import Path

WORKFLOW = (
    Path(__file__).resolve().parents[1]
    / ".github"
    / "workflows"
    / "zeus-live-clock.yml"
)


def test_telegram_poll_is_optional_bounded_and_non_blocking() -> None:
    src = WORKFLOW.read_text(encoding="utf-8")
    assert 'if [ -z "${TELEGRAM_LIVE_BOT_TOKEN}" ];' in src
    assert "timeout 35s python -m astra_bot.decision.tg_live_commands" in src
    assert "Telegram command poll failed or timed out; continuing to live clock" in src
    assert "TELEGRAM_LIVE_BOT_TOKEN is required for live TG poll" not in src
