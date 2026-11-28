"""Workflow resilience: optional data sources and Telegram must not block VST upkeep."""

from pathlib import Path

WORKFLOW = (
    Path(__file__).resolve().parents[1]
    / ".github"
    / "workflows"
    / "zeus-live-clock.yml"
)


def test_tu_setup_and_poll_are_bounded_and_non_blocking() -> None:
    src = WORKFLOW.read_text(encoding="utf-8")
    assert "timeout 120s bash -euo pipefail" in src
    assert 'PYTHONPATH="${GITHUB_WORKSPACE}" timeout 90s python scripts/poll_tu_signals.py' in src
    assert "TU poll timed out or failed; live position management continues" in src


def test_telegram_poll_is_optional_bounded_and_non_blocking() -> None:
    src = WORKFLOW.read_text(encoding="utf-8")
    assert 'if [ -z "${TELEGRAM_LIVE_BOT_TOKEN}" ];' in src
    assert "timeout 35s python -m astra_bot.decision.tg_live_commands" in src
    assert "Telegram command poll failed or timed out; continuing to live clock" in src
    assert "TELEGRAM_LIVE_BOT_TOKEN is required for live TG poll" not in src


def test_tu_browser_uses_playwright_supported_runner() -> None:
    src = WORKFLOW.read_text(encoding="utf-8")
    assert "runs-on: ubuntu-24.04" in src
    assert "ubuntu-24.04-playwright-1.56.0" in src
