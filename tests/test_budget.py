"""AIの利用額の上限。"""
from concurrent.futures import ThreadPoolExecutor

import anthropic
import httpx2
import pytest

from test_boards import db  # noqa: F401  SQLiteとFirestoreの両方で確かめる

from app import budget


class Usage:
    def __init__(self, i, o):
        self.input_tokens, self.output_tokens, self.cache_creation_input_tokens, self.cache_read_input_tokens = i, o, None, 0


reply = lambda i=1000, o=1000: type("Reply", (), {"usage": Usage(i, o)})()
run = lambda db, call=reply: budget.guard(db, "claude-opus-5-6", "x" * 1000, 16000, call)


def test_使った額だけを足し上限の前で止める(db, monkeypatch):
    monkeypatch.setenv("AI_BUDGET_USD", "0.5")
    calls = []
    with pytest.raises(budget.OverBudget):
        for _ in range(100):
            run(db, lambda: calls.append(1) or reply())
    assert len(calls) == 6 and budget.spent(db) == pytest.approx(6 * .0264) and budget.spent(db) <= .5


def test_断られたら戻し時間切れなら使ったとみなす(db, monkeypatch):
    monkeypatch.setenv("AI_BUDGET_USD", "4")
    request = httpx2.Request("POST", "http://x")

    def refused():
        raise anthropic.APIStatusError("429", response=httpx2.Response(429, request=request), body=None)

    def late():
        raise anthropic.APITimeoutError(request)
    with pytest.raises(anthropic.APIStatusError):
        run(db, refused)
    assert budget.spent(db) == 0
    with pytest.raises(anthropic.APITimeoutError):
        run(db, late)
    assert budget.spent(db) == pytest.approx(.3564)


def test_同時に呼んでも超えない(monkeypatch):
    from app import store
    found = store.SQLiteStore(":memory:")
    monkeypatch.setenv("AI_BUDGET_USD", "1")

    def one(_):
        try:
            run(found, lambda: reply(1000, 16000))
            return 1
        except budget.OverBudget:
            return 0
    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(one, range(20))) == 2
    assert budget.spent(found) <= 1


def test_上限がなければ記録もしない(db, monkeypatch):
    monkeypatch.delenv("AI_BUDGET_USD", raising=False)
    assert run(db).usage and budget.spent(db) == 0
