"""P0 regression: arm produce_pending must not sit inside risk except."""
from __future__ import annotations

import ast
from pathlib import Path

CLOCK = Path(__file__).resolve().parents[1] / "scripts" / "zeus_live_clock.py"


def test_produce_pending_not_in_except_handler() -> None:
    src = CLOCK.read_text(encoding="utf-8")
    tree = ast.parse(src)

    class V(ast.NodeVisitor):
        def __init__(self) -> None:
            self.stack: list[str] = []
            self.in_except: list[int] = []
            self.ok: list[int] = []

        def generic_visit(self, node: ast.AST) -> None:
            self.stack.append(type(node).__name__)
            super().generic_visit(node)
            self.stack.pop()

        def visit_Call(self, node: ast.Call) -> None:
            name = None
            if isinstance(node.func, ast.Name):
                name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                name = node.func.attr
            if name == "produce_pending":
                if "ExceptHandler" in self.stack:
                    self.in_except.append(node.lineno)
                else:
                    self.ok.append(node.lineno)
            self.generic_visit(node)

    v = V()
    v.visit(tree)
    assert v.ok, "produce_pending call not found in zeus_live_clock.py"
    assert not v.in_except, (
        f"produce_pending still inside ExceptHandler at lines {v.in_except}"
    )


def test_run_arm_entries_not_in_except_handler() -> None:
    src = CLOCK.read_text(encoding="utf-8")
    tree = ast.parse(src)

    class V(ast.NodeVisitor):
        def __init__(self) -> None:
            self.stack: list[str] = []
            self.in_except: list[int] = []
            self.ok: list[int] = []

        def generic_visit(self, node: ast.AST) -> None:
            self.stack.append(type(node).__name__)
            super().generic_visit(node)
            self.stack.pop()

        def visit_Call(self, node: ast.Call) -> None:
            name = None
            if isinstance(node.func, ast.Name):
                name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                name = node.func.attr
            if name == "run_arm_entries":
                if "ExceptHandler" in self.stack:
                    self.in_except.append(node.lineno)
                else:
                    self.ok.append(node.lineno)
            self.generic_visit(node)

    v = V()
    v.visit(tree)
    assert v.ok, "run_arm_entries call not found"
    assert not v.in_except, (
        f"run_arm_entries still inside ExceptHandler at lines {v.in_except}"
    )


def test_session_profile_is_applied_before_exit_and_stop_management():
    src = CLOCK.read_text(encoding="utf-8")
    applied = src.index("_sp = apply_session_to_environ()")
    parity = src.index("_par = await apply_tp_parity_v1")
    ensure = src.index("ens = await broker.ensure_protection")
    dead_tp = src.index("heal = await heal_dead_tp_legs(broker)")
    partial_be = src.index("partial = await sync_partial_breakeven")
    assert applied < parity < ensure
    assert applied < dead_tp < partial_be
    assert "trigger_r=_sp.be_trigger_r if _sp is not None else None" in src


def test_live_clock_client_is_closed_in_finally() -> None:
    tree = ast.parse(CLOCK.read_text(encoding="utf-8"))
    one_tick = next(
        node for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "one_tick"
    )
    outer_try = next(node for node in one_tick.body if isinstance(node, ast.Try))
    assert any(
        isinstance(node, ast.Await)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and isinstance(node.value.func.value, ast.Name)
        and node.value.func.value.id == "client"
        and node.value.func.attr == "close"
        for stmt in outer_try.finalbody
        for node in ast.walk(stmt)
    ), "BingX client.close() must run from one_tick's finally block"
    assert any(
        isinstance(node, ast.Await)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and isinstance(node.value.func.value, ast.Name)
        and node.value.func.value.id == "client"
        and node.value.func.attr == "initialize"
        for stmt in outer_try.body
        for node in ast.walk(stmt)
    ), "client initialization must be covered by the cleanup finally"

def test_tu_feed_symbols_are_passed_as_keyword_argument():
    tree = ast.parse(CLOCK.read_text(encoding="utf-8"))
    calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "produce_tu_pending"
    ]
    assert len(calls) == 1
    call = calls[0]
    assert len(call.args) == 1, "produce_tu_pending accepts only client positionally"
    assert any(
        keyword.arg == "symbols"
        and isinstance(keyword.value, ast.Name)
        and keyword.value.id == "FEED_SYMBOLS"
        for keyword in call.keywords
    ), "FEED_SYMBOLS must be passed through the keyword-only symbols parameter"



def test_tu_candidates_are_not_wrapped_in_astra_zone_filter():
    src = CLOCK.read_text(encoding="utf-8")
    start = src.index("from astra_bot.decision.tu_demo_feed import produce_tu_pending")
    end = src.index('logger.info("TU DEMO candidates=', start)
    tu_block = src[start:end]
    assert "produce_tu_pending" in tu_block
    assert "apply_zone_trade_filter" not in tu_block
