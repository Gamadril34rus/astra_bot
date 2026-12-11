#!/usr/bin/env python3
"""Run the research-only BingX alternating-channel replay."""

import runpy


if __name__ == "__main__":
    runpy.run_module(
        "astra_bot.research.alternating_channel_backtest",
        run_name="__main__",
    )
