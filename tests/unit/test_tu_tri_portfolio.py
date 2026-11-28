from astra_bot.decision.tu_signal_consensus import ConsensusDecision
from astra_bot.research.isolated_shadow import ExecutionQuote, ReplayBar, Signal
from astra_bot.research.tu_tri_portfolio import (
    PORTFOLIO_NAMES,
    TriPortfolioReplay,
)


def make_signal(*, strategy="zeus_channel_boundary", side="long", signal_id="s1"):
    return Signal(
        signal_id=signal_id,
        symbol="BTC-USDT",
        side=side,
        strategy=strategy,
        formed_at_ms=1_000,
        market_received_at_ms=1_000,
        zone_received_at_ms=1_000,
        source_closed_bar_ms=1_000,
        decision_at_ms=1_000,
        predecision_price=100.0,
        price_source="bingx",
        entry_reference=100.0,
        stop_reference=98.0 if side == "long" else 102.0,
        target_reference=104.0 if side == "long" else 96.0,
        confidence=0.8,
    )


def consensus(accepted=True, side="long"):
    return ConsensusDecision(
        accepted=accepted,
        side=side if accepted else None,
        reason="confirmed_30m_1h_consensus" if accepted else "below_strict_vote_threshold",
        threshold=0.62,
        timeframe_metrics={},
    )


def open_all(replay, *, signal=None, decision=None, event_id="e1"):
    return replay.apply_signal(
        event_id=event_id,
        signal=signal or make_signal(),
        tu_consensus=decision or consensus(),
        execution_price=100.0,
        execution_quantity=1_000.0,
        execution_timestamp_ms=2_000,
    )


def test_three_portfolios_are_independent_and_apply_distinct_gates():
    replay = TriPortfolioReplay(initial_capital=10_000.0)
    result = open_all(replay, decision=consensus(accepted=False))
    rows = result["portfolio_results"]

    assert rows["TU_ONLY"]["reason"] == "TU_SIGNAL_SOURCE_REQUIRED"
    assert rows["ASTRA_ONLY"]["reason"] == "OPENED"
    assert rows["ASTRA_TU"]["reason"] == "TU_CONSENSUS_REJECTED_OR_MISMATCH"
    assert len(replay.portfolios["ASTRA_ONLY"].positions) == 1
    assert not replay.portfolios["TU_ONLY"].positions
    assert not replay.portfolios["ASTRA_TU"].positions
    assert set(replay.portfolios) == set(PORTFOLIO_NAMES)


def test_tu_only_rejects_channel_signal_even_when_tu_agrees():
    replay = TriPortfolioReplay(initial_capital=10_000.0)
    result = open_all(replay, decision=consensus(accepted=True, side="long"))
    rows = result["portfolio_results"]

    assert rows["TU_ONLY"]["reason"] == "TU_SIGNAL_SOURCE_REQUIRED"
    assert rows["ASTRA_ONLY"]["reason"] == "OPENED"
    assert rows["ASTRA_TU"]["reason"] == "OPENED"


def test_all_portfolios_reject_stale_signal_snapshots():
    replay = TriPortfolioReplay(initial_capital=10_000.0)
    stale = make_signal()
    stale = Signal(
        **{
            **stale.__dict__,
            "market_received_at_ms": stale.decision_at_ms - 60_000,
        }
    )
    result = open_all(replay, signal=stale)
    for row in result["portfolio_results"].values():
        assert row["reason"] == "UNKNOWN_SIGNAL_DATA:stale_market_snapshot"
        assert not row["accepted_by_variant"]


def test_tu_only_accepts_non_channel_when_tu_confirms():
    replay = TriPortfolioReplay(initial_capital=10_000.0)
    signal = make_signal(strategy="tu_technical_consensus")
    result = open_all(replay, signal=signal)
    rows = result["portfolio_results"]

    assert rows["TU_ONLY"]["reason"] == "OPENED"
    assert rows["ASTRA_ONLY"]["reason"] == "ASTRA_NON_CHANNEL_EXCLUDED"
    assert rows["ASTRA_TU"]["reason"] == "ASTRA_NON_CHANNEL_EXCLUDED"


def test_astra_tu_requires_channel_and_matching_tu_direction():
    replay = TriPortfolioReplay(initial_capital=10_000.0)
    result = open_all(replay, decision=consensus(accepted=True, side="short"))
    rows = result["portfolio_results"]

    assert rows["ASTRA_ONLY"]["reason"] == "OPENED"
    assert rows["ASTRA_TU"]["reason"] == "TU_CONSENSUS_REJECTED_OR_MISMATCH"
    assert not replay.portfolios["ASTRA_TU"].positions


def test_portfolio_state_round_trip_preserves_ledgers_and_deduplication():
    replay = TriPortfolioReplay(initial_capital=12_345.0)
    open_all(replay)
    restored = TriPortfolioReplay.import_state(replay.export_state())

    assert restored.initial_capital == 12_345.0
    assert restored.apply_signal(
        event_id="e1",
        signal=make_signal(),
        tu_consensus=consensus(),
        execution_price=100.0,
        execution_quantity=1_000.0,
        execution_timestamp_ms=2_000,
    ) == {"duplicate": True, "event_id": "e1"}
    for name in PORTFOLIO_NAMES:
        assert restored.portfolios[name].equity_cash == replay.portfolios[name].equity_cash
        assert len(restored.portfolios[name].positions) == len(replay.portfolios[name].positions)


def test_nine_hour_max_hold_creates_exit_intent():
    replay = TriPortfolioReplay(initial_capital=10_000.0)
    open_all(replay, signal=make_signal(strategy="tu_technical_consensus"))
    portfolio = replay.portfolios["TU_ONLY"]
    position = next(iter(portfolio.positions.values()))
    close_time = position.opened_at_ms + 9 * 60 * 60 * 1000
    bar = ReplayBar(
        symbol="BTC-USDT",
        timeframe="15m",
        open_time_ms=position.opened_at_ms + 1,
        close_time_ms=close_time,
        received_at_ms=close_time,
        open=100.0,
        high=101.0,
        low=99.0,
        close=100.0,
    )
    intents = portfolio.process_bar(bar)
    assert len(intents) == 1
    assert intents[0].reason == "MAX_HOLD_TIME_LIMIT"


def test_drawdown_stop_is_portfolio_local_and_does_not_close_open_positions():
    replay = TriPortfolioReplay(initial_capital=10_000.0)
    open_all(replay, signal=make_signal(strategy="tu_technical_consensus"))
    portfolio = replay.portfolios["TU_ONLY"]
    position = next(iter(portfolio.positions.values()))
    mark_time = position.opened_at_ms + 60_000
    coverage = portfolio.set_funding_coverage(
        position.position_id,
        through_ms=mark_time,
        cumulative_cash_amount=0.0,
        source_verified=True,
    )
    assert coverage["covered"]

    mark = portfolio.mark_to_market({"BTC-USDT": 75.0}, timestamp_ms=mark_time)
    assert mark["known"]
    assert portfolio.halted
    assert portfolio.halt_reason == "PORTFOLIO_DRAWDOWN_STOP_10.00PCT"
    assert position.position_id in portfolio.positions
    assert not replay.portfolios["ASTRA_ONLY"].halted



def test_clock_tick_triggers_nine_hour_exit_and_uses_later_bingx_quote():
    replay = TriPortfolioReplay(initial_capital=10_000.0)
    open_all(replay, signal=make_signal(strategy="tu_technical_consensus"))
    opened_at = next(
        iter(replay.portfolios["TU_ONLY"].positions.values())
    ).opened_at_ms
    deadline = opened_at + 9 * 60 * 60 * 1000
    quote = ExecutionQuote(
        quote_id="after-deadline",
        timestamp_ms=deadline + 1_000,
        received_at_ms=deadline + 1_000,
        bid=99.5,
        ask=99.6,
        bid_size=1_000.0,
        ask_size=1_000.0,
    )
    result = replay.apply_clock_event(
        event_id="clock-9h",
        timestamp_ms=deadline,
        quotes=[quote],
    )
    assert len(result["exit_intents"]) == 1
    portfolio = replay.portfolios["TU_ONLY"]
    assert not portfolio.positions
    assert len(portfolio.closed) == 1
    assert portfolio.closed[0].exit_reason == "MAX_HOLD_TIME_LIMIT"



def test_nine_hour_timeout_overrides_unfilled_take_profit():
    replay = TriPortfolioReplay(initial_capital=10_000.0)
    open_all(replay, signal=make_signal(strategy="tu_technical_consensus"))
    portfolio = replay.portfolios["TU_ONLY"]
    position = next(iter(portfolio.positions.values()))
    deadline = position.opened_at_ms + 9 * 60 * 60 * 1000
    position.pending_exit = {
        "intent_id": "pending-tp",
        "reason": "TAKE_PROFIT",
        "reference_price": 104.0,
        "triggered_at_ms": deadline - 60_000,
        "after_ms": deadline - 60_000,
        "quantity_remaining": position.remaining_qty,
        "tp_level_index": 0,
    }
    quote = ExecutionQuote(
        quote_id="after-max-hold",
        timestamp_ms=deadline + 1_000,
        received_at_ms=deadline + 1_000,
        bid=99.5,
        ask=99.6,
        bid_size=1_000.0,
        ask_size=1_000.0,
    )

    replay.apply_clock_event(
        event_id="clock-timeout-overrides-tp",
        timestamp_ms=deadline,
        quotes=[quote],
    )

    assert not portfolio.positions
    assert portfolio.closed[0].exit_reason == "MAX_HOLD_TIME_LIMIT"
