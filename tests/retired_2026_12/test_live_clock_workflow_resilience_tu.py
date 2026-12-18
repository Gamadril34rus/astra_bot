"""RETIRED 2026-12 (deploy 3/4): TU browser steps were removed from the live clock.

The VST live path no longer polls TradingView signals (TU_DEMO_ENABLED=0):
the retired channel-boundary logic depended on it, while ASTRA-Pulse is fully
self-contained on BingX candles. These tests asserted the TU setup/poll steps
that used to live in .github/workflows/zeus-live-clock.yml. Kept for the record;
not collected by the active suite.
"""

from pathlib import Path

WORKFLOW = (
    Path(__file__).resolve().parents[2]
    / ".github"
    / "workflows"
    / "zeus-live-clock.yml"
)


def test_tu_setup_and_poll_are_bounded_and_non_blocking() -> None:
    src = WORKFLOW.read_text(encoding="utf-8")
    assert "timeout 120s bash -euo pipefail" in src
    assert 'PYTHONPATH="${GITHUB_WORKSPACE}" timeout 90s python scripts/poll_tu_signals.py' in src
    assert "TU poll timed out or failed; live position management continues" in src


def test_tu_browser_uses_playwright_supported_runner() -> None:
    src = WORKFLOW.read_text(encoding="utf-8")
    assert "runs-on: ubuntu-24.04" in src
    assert "ubuntu-24.04-playwright-1.56.0" in src
