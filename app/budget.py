"""AIに使った額を合計し、上限（AI_BUDGET_USD）に達したら呼ばない。
呼ぶ前に最大の額を先に取り置き、終わったら実際の額に直すので、同時に呼ばれても上限を超えない。
Google Cloudの予算は知らせるだけで止まらないため、ここで止める。"""
import os

import anthropic

# 100万トークンあたりのドル（入力, 出力）。Google Cloudのglobalの価格に、地域を指定したときの1割増しを見込む。
# 長い入力で値上がりするモデルは、高いほうで数える
PRICES = {"claude-opus-5-6": (4.4, 22), "claude-sonnet-5-6": (2.2, 11), "claude-haiku-5-5": (.55, 2.75)}
KIND, KEY = "ai_spend", "total"


def sorry(e: Exception) -> str:
    """AIを使えなかったときに、利用者へ見せる文。"""
    return str(e) if isinstance(e, OverBudget) else "AIから使える返事を得られませんでした。少し待ってから、もう一度お試しください"


class OverBudget(Exception):
    def __init__(self):
        super().__init__("AIの利用額が、決めた上限に達しました。続けるには、管理者が上限を上げる必要があります")


def limit() -> float | None:
    found = os.getenv("AI_BUDGET_USD", "").strip()
    return float(found) if found else None


def cost(model: str, tokens_in: int, tokens_out: int) -> float:
    price = PRICES.get(model, max(PRICES.values()))
    return (tokens_in * price[0] + tokens_out * price[1]) / 1_000_000


def spent(db) -> float:
    return (db.get_auth(KIND, KEY) or {}).get("usd", 0.0)


def add(db, usd: float, most: float | None = None) -> None:
    def change(tx):
        total = (tx.get(KIND, KEY) or {}).get("usd", 0.0) + usd
        if most is not None and total > most:
            raise OverBudget
        tx.put(KIND, KEY, {"usd": round(max(total, 0), 6)})
    db.atomic(change)


def guard(db, model: str, text: str, max_tokens: int, call):
    """call() は、usage を持つ返事を返す。上限がなければ、そのまま呼ぶ。"""
    most = limit()
    if most is None:
        return call()
    held = cost(model, len(text.encode()), max_tokens)  # 1トークンは1バイト以上なので、入力はこれを超えない
    add(db, held, most)
    try:
        response = call()
    except anthropic.APIStatusError:  # 断られた呼び出しには課金されない。時間切れなどは、課金されたとみなして戻さない
        add(db, -held)
        raise
    u = response.usage
    used = u.input_tokens + (u.cache_creation_input_tokens or 0) * 2 + (u.cache_read_input_tokens or 0)
    add(db, cost(model, used, u.output_tokens) - held)
    return response
