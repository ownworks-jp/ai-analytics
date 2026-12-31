"""ダッシュボードとマートの見直し。必要かを聞いて回らず、使われ方で決める。
使われなくなったら、予告してから定期更新だけを止める。消さないので、開けばその場で集計し直して見られる。"""
from datetime import datetime, timedelta, timezone

from . import accounts, auth, marts
from .store import now

JST = timezone(timedelta(hours=9))
QUIET, UNUSED, GRACE = 30, 60, 30  # あまり使われていないと見る日数、停止を予告するまでの日数、予告から止めるまでの日数
KEEP_DAYS = 400  # 年に1回の利用も分かるように、1年より長く残す


KEEP_TRASH = 30  # ごみ箱から戻せる日数


def _day(ago: int = 0) -> str:
    return (datetime.now(JST) - timedelta(days=ago)).date().isoformat()


def registered(db) -> set[str] | None:
    """登録されている人のID。ログイン画面を使わない設定では、いなくなったかを判断できないので None。"""
    return set(accounts.ids(db)) if auth.MODE == "login" else None


def orphan(board: dict, people: set[str] | None) -> bool:
    return people is not None and board["owner"] not in people


def seen(db, board: dict, who: str) -> dict:
    """開いたことを、1人1日1回だけ記録する。who は利用者のID。"""
    if who in board.get("seen", {}).get(_day(), []):
        return board

    def write(b):
        days = b.setdefault("seen", {})
        days[_day()] = sorted({*days.get(_day(), []), who})
        b["seen"] = {d: them for d, them in days.items() if d >= _day(KEEP_DAYS)}
    return db.change_board(board["id"], write) or board


def last_seen(board: dict) -> str:
    return max(board.get("seen") or {}, default="")


def viewers(board: dict) -> set[str]:
    return set().union(*(who for d, who in (board.get("seen") or {}).items() if d >= _day(QUIET)))


def state(board: dict, people: set[str] | None) -> str:
    since = last_seen(board) or datetime.fromisoformat(board["created_at"]).astimezone(JST).date().isoformat()
    return ("停止中" if board.get("stopped") else "停止を予告中" if board.get("stop_at") else "止めない" if board.get("pinned") else
            "管理者なし" if orphan(board, people) else "使われていない" if since < _day(UNUSED) else "あまり使われていない" if since < _day(QUIET) else "使われている" if last_seen(board) else "まだ開かれていない")


def notice(board: dict) -> None:
    if board["schedule"]["every"]:
        board["stop_at"] = (datetime.now(timezone.utc) + timedelta(days=GRACE)).isoformat()


def stop(board: dict, why: str) -> None:
    board.update(stopped=now(), why=why, before=board["schedule"], schedule={**board["schedule"], "every": ""}, next_at="", stop_at="")


def clear(board: dict) -> None:
    board.update(stopped="", why="", stop_at="")


def look_over(db) -> None:
    """予告の期限が来たものを止め、使われていないものに予告を出す。"""
    people = registered(db)

    def step(b):
        if b.get("pinned") or not b["schedule"]["every"]:
            return
        if b.get("stop_at"):
            if b["stop_at"] <= now():
                stop(b, "unused")
        elif state(b, people) == "使われていない" or (orphan(b, people) and state({**b, "owner": next(iter(people), "")}, people) == "使われていない"):
            notice(b)
    for board in live(db):
        trial = {**board}
        step(trial)
        if trial != board:
            db.change_board(board["id"], step)


# --- ごみ箱。消したものは、30日たつまで印を付けて残す
def live(db) -> list[dict]:
    return [b for b in db.boards() if not b.get("trashed")]


def discarded(who) -> dict:
    return {"at": now(), "by": who.id, "name": who.email, "until": (datetime.now(timezone.utc) + timedelta(days=KEEP_TRASH)).isoformat()}


def bin_of_marts(db) -> list[dict]:
    """マートは中身を消し、作り直せるように定義だけを残す。"""
    return (db.get_setting(marts.KEY + "_trash") or {"items": []})["items"]


def put_bin(db, items: list[dict]) -> None:
    db.put_setting(marts.KEY + "_trash", {"items": items})


def purge(db) -> None:
    """期限が過ぎたものを、完全に消す。"""
    for b in db.boards():
        if b.get("trashed") and b["trashed"]["until"] <= now():
            db.delete_board(b["id"])
    with marts.lock:
        items = bin_of_marts(db)
        if len(left := [m for m in items if m["trashed"]["until"] > now()]) < len(items):
            put_bin(db, left)


def shown(board: dict, people: set[str] | None) -> dict:
    return {"state": state(board, people), "stop_at": board.get("stop_at", ""), "stopped": board.get("stopped", ""), "why": board.get("why", ""),
            "orphan": orphan(board, people), "pinned": board.get("pinned", "")}
