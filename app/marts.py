"""マート。よく使う集計を済ませた共通の表。登録（名前、説明、SQL）は設定に、中身はDBに置く。"""
import re
import threading
from datetime import datetime, timedelta, timezone

from . import warehouse
from .store import now

NAME = re.compile(r"mart_[a-z0-9_]{1,40}")
KEY = "marts" + (f"_{warehouse.source.key}" if warehouse.source.key else "")
FRESH = timedelta(minutes=10)  # 同じ時刻に更新される別のダッシュボードのために、続けて作り直さない
lock = threading.RLock()


def load(db) -> list[dict]:
    return (db.get_setting(KEY) or {"marts": []})["marts"]


def public(mart: dict) -> dict:
    """画面に出す形。利用者のIDや、移した記録は出さない。"""
    return {k: v for k, v in mart.items() if k not in ("owner_id", "creator_id", "moved", "handed")}


def used(sql: str) -> set[str]:
    return set(re.findall(r"\bmart_[a-z0-9_]+\b", sql))


def expand(sql: str, known: list[dict], trial: list[dict] = (), source=None) -> str:
    """マートの名前を、実際の置き場所に結びつける。trial はまだ表がない案で、作る前に中身のSQLのまま試す。source は読む接続。"""
    source = source or warehouse.source
    names, parts = used(sql), []
    for m in trial:
        if m["name"] in names:
            parts.append(f"{m['name']} as (\n{m['sql'].strip().rstrip(';')}\n)")
    for m in known:
        if m["name"] in names:
            try:
                table = source.mart_table(m["name"], m["sql"])
            except warehouse.MartMissing:
                with lock:
                    source.build_mart(m["name"], m["sql"])
                table = source.mart_table(m["name"], m["sql"])
            parts.append(f"{m['name']} as (select * from {table})")
    if not parts:
        return sql
    head = re.match(r"\s*with\s+(recursive\s+)?", sql, re.I)
    return f"with {(head and head[1]) or ''}" + ",\n".join(parts) + (",\n" + sql[head.end():] if head else "\n" + sql)


def error(mart, known: list[dict], run=None) -> str:
    """作れるか、書いてあるとおりの細かさか。1行の単位が違うと、足したときに数字がふくらむ。run は、作る人の権限で試すもの。"""
    run = run or (lambda sql, trial=None, check=False: warehouse.source.check(sql) if check else warehouse.run(expand(sql, [], trial)))
    if not warehouse.source.can_build:
        return "マートの置き場所が設定されていない。元の表から直接集計する"
    if not NAME.fullmatch(mart.name):
        return "名前は mart_ で始まる英小文字・数字・_ にする"
    if any(m["name"] == mart.name for m in known):
        return "同じ名前のマートがすでにある"
    if used(mart.sql):
        return "ほかのマートは読めない。元の表から作る"
    try:
        q = warehouse.source.quote
        run(mart.sql, None, True)  # 書き込むのと同じSQLで、作る人が読んでよい表だけかを確かめる
        keys = f"select distinct {', '.join(q(c) for c in mart.grain)} from {mart.name}" if mart.grain else "select 1 as one"
        rows, kinds = run(f"select (select count(*) from {mart.name}) as a, (select count(*) from ({keys}) as k) as b", [mart.model_dump()])["rows"][0]
    except warehouse.QueryError as e:
        return str(e)[:500]
    return "" if rows == kinds else f"grain の列だけでは1行に決まらない（{rows}行に対して{kinds}通り）"


def _built(mart: dict) -> dict:
    count = warehouse.run(expand(f"select count(*) as n from {mart['name']}", [mart]))["rows"][0][0]
    return {**mart, "rows": count, "built_at": now(), "error": ""}


def create(db, wanted: list, who) -> list[str]:
    """who は作る人（groups.Access）。その人の権限で試してから作る。"""
    made = []
    with lock:
        try:
            for m in wanted:
                if problem := error(m, load(db), who.run):  # 案を出した後に、ほかの人が同じ名前で作っているかもしれない
                    raise warehouse.QueryError(f"{m.name}: {problem}")
                tables = warehouse.source.build_mart(m.name, m.sql, new=True)
                made.append(m.name)
                db.put_setting(KEY, {"marts": [*load(db), _built({**m.model_dump(), "owner": who.email, "owner_id": who.id, "created_at": now(), "tables": tables})]})
        except warehouse.QueryError:
            remove(db, made)
            raise
    return made


def remove(db, names: list[str]) -> None:
    with lock:
        for name in names:
            if NAME.fullmatch(name):
                warehouse.source.drop_mart(name)
        db.put_setting(KEY, {"marts": [m for m in load(db) if m["name"] not in names]})


def rebuild(db, names: set[str]) -> list[str]:
    """作り直しに失敗したら、前の中身を残す。返り値は、画面に出す失敗の説明。"""
    problems, limit = [], (datetime.now(timezone.utc) - FRESH).isoformat()
    with lock:
        found = load(db)
        for i, m in enumerate(found):
            if m["name"] not in names or (m["built_at"] > limit and not m["error"] and "tables" in m):
                continue
            try:
                m = {**m, "tables": warehouse.source.build_mart(m["name"], m["sql"])}  # 読んだ表の記録も取り直す
                found[i] = _built(m)
            except warehouse.QueryError as e:
                found[i] = {**m, "error": str(e)[:300]}
                problems.append(f"マート {m['name']} を作り直せませんでした。前の中身を使っています")
        db.put_setting(KEY, {"marts": found})
    return problems
