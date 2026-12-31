"""ダッシュボード。要望を聞き、構成を文章で確かめてから作る。
AIが返すのは案だけで、動くかどうかはプログラムが確かめてから反映する。集計の結果は、時刻と一緒に保存して見せる。"""
import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import budget, accounts, auth, charts, checks, groups, llm, marks, marts, memory, semantic, upkeep, warehouse
from .store import now

log = logging.getLogger("app")
router = APIRouter()
User = Annotated[str, Depends(auth.user)]
Admin = Annotated[str, Depends(auth.admin)]
FROM_APP = [Depends(auth.from_app)]

MAX_PANELS, MAX_TALK, MAX_PAST = 12, 40, 10
STALE = timedelta(hours=1)  # 定期更新がないダッシュボードは、これより古ければ開いたときに集計し直す
JST = timezone(timedelta(hours=9))
EDITORS = ("owner", "edit")


class Text(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class Question(Text):
    model: str | None = None


def chosen(ai, wanted: str | None) -> str | None:
    """管理者が許した中のモデルか。選ばれていなければ既定。"""
    if wanted and wanted not in ai.models:
        raise HTTPException(400, "このモデルは選べません。画面を開き直してください")
    return wanted or (ai.models[0] if ai.models else None)


# --- 見られる人
def shared_groups(board: dict) -> dict[str, str]:
    return board["share"].get("groups", {})  # グループができる前に作ったものにはない


def proven(board: dict, panel: dict) -> list[str] | None:
    """部品が読む表。集計のときに確かめた記録だけを使い、SQLを読み直して決めることはしない。記録がないか、SQLが変わっていれば None。"""
    d = board["data"].get(panel["id"])
    return d.get("tables") if d and d["sql"] == panel["sql"] else None


def sees(board: dict, panel: dict, who: groups.Access) -> bool:
    return who.covers(proven(board, panel))


def whole(board: dict, who: groups.Access) -> bool:
    """部品を全部見られるか。"""
    return all(sees(board, p, who) for p in board["panels"])


def manages(board: dict, who: groups.Access) -> bool:
    """消す、戻す、オーナーを移すことができる人。いまのオーナーか、管理者。"""
    return board["owner"] == who.id or who.admin


def removable(board: dict, panel: dict, who: groups.Access) -> bool:
    """部品を外せる人。足した人の記録がない前からの部品は、オーナーのものとして扱う。"""
    return manages(board, who) or panel.get("by") == who.id


def shared(board: dict, who: groups.Access) -> str:
    """オーナーか、共有された強さ。部品を見られるかは、まだ考えない。ごみ箱の中のものは、だれにも共有されていないものとして扱う。"""
    if board.get("trashed"):
        return ""
    if board["owner"] == who.id:
        return "owner"
    found = {board["share"]["people"].get(who.id, ""), board["share"]["everyone"], *(level for key, level in shared_groups(board).items() if key in who.groups)}
    return "edit" if "edit" in found else "view" if "view" in found else ""


def role(board: dict, who: groups.Access) -> str:
    """owner / edit / view / なし（空文字）。共有されていても、データを見られない人には広げない。"""
    mine = shared(board, who)
    if mine == "owner":
        return mine
    if mine and who.limited and (not who.names or board["panels"] and not any(sees(board, p, who) for p in board["panels"])):
        return ""
    return "view" if mine == "edit" and not whole(board, who) else mine


def allowed(board: dict | None, who: groups.Access, *roles: str) -> dict:
    mine = role(board, who) if board else ""
    if not mine:  # 見られない人には、あるかどうかも教えない
        raise HTTPException(404, "見つかりません。消されたか、共有されていないダッシュボードです")
    if roles and mine not in roles:
        raise HTTPException(403, "オーナーだけができます" if "view" not in roles and mine == "edit" else "見るだけの共有か、見られない部品があるため、変えられません")
    if roles == EDITORS and not whole(board, who):  # 見えないものを、気づかずに変えたり消したりさせない
        raise HTTPException(403, "いまの権限では見られない部品があるため、中身は変えられません")
    return board


# --- 集計と、その保存
def compute(db, panels: list[dict], before: dict) -> dict:
    """部品ごとの {sql, at, result, tables}。tables は集計のときに確かめた、読む表。失敗したら、前の結果を残して失敗した時刻を添える。"""
    known = marts.load(db)
    if old := {m["name"] for m in known if "tables" not in m} & set().union(*(marts.used(p["sql"]) for p in panels)):
        marts.rebuild(db, old)  # 読んだ表の記録がない、前からのマート
        known = marts.load(db)

    def one(p):
        old = before.get(p["id"])
        old = old if old and old["sql"] == p["sql"] else {"sql": p["sql"], "at": "", "result": None}
        try:
            result, tables = groups.compute(p["sql"], known)
            return p["id"], {"sql": p["sql"], "at": now(), "result": result, "tables": tables}
        except warehouse.QueryError:
            log.exception("部品の集計に失敗 panel=%s", p["id"])
            if old["result"] is None:  # 時間切れなどで結果がなくても、作った人が直せるように、読む表だけは確かめておく
                try:
                    old = {**old, "tables": groups.compute(p["sql"], known, check=True)[1]}
                except warehouse.QueryError:
                    pass
            return p["id"], {**old, "failed": now()}
    with ThreadPoolExecutor(4) as pool:
        return dict(pool.map(one, panels))


def keep(board: dict, data: dict) -> None:
    ids = {p["id"] for p in board["panels"]}
    board["data"] = {k: v for k, v in {**board["data"], **data}.items() if k in ids}


def refresh(db, board_id: str) -> dict | None:
    """使っているマートを作り直してから、部品を集計し直す。"""
    board = db.get_board(board_id)
    if not board:
        return None
    problems = marts.rebuild(db, set().union(*(marts.used(p["sql"]) for p in board["panels"])))
    data = compute(db, board["panels"], board["data"])
    problems += [f"「{p['title']}」を集計できませんでした" for p in board["panels"] if data[p["id"]].get("failed")]

    def write(b):
        keep(b, data)
        b["refreshed_at"], b["problems"] = now(), problems
    return db.change_board(board_id, write)


def readable(entry: dict | None, who: groups.Access, mails: dict[str, str] = {}) -> dict | None:
    """会話や構成案の文章は、AIがそのとき見ていた表を、全部見られる人にだけ出す。"""
    return {k: v for k, v in entry.items() if k not in ("saw", "name")} | ({"by": accounts.called(mails, entry["by"], entry.get("name") or entry["by"])} if "by" in entry else {}) if entry and who.covers(entry.get("saw")) else None


def settle(db, board: dict) -> dict:
    """古い結果と、読む表をまだ確かめていない部品を、集計し直す。"""
    limit = "" if board["schedule"]["every"] else (datetime.now(timezone.utc) - STALE).isoformat()
    tried = lambda d: max(d["at"], d.get("failed", ""))
    old = [p for p in board["panels"] if (d := board["data"].get(p["id"])) is None or d["sql"] != p["sql"] or "tables" not in d and not d.get("failed") or tried(d) < limit]
    if old:
        data = compute(db, old, board["data"])
        board = db.change_board(board["id"], lambda b: keep(b, data)) or board
    return board


def show(db, board: dict, email: str) -> dict:
    board = settle(db, board)
    known, who, mails = marts.load(db), groups.access(db, email), accounts.ids(db) if auth.MODE == "login" else {}

    def draw(p):
        if not sees(board, p, who):  # 題名や条件にもデータの中身が出るので、場所だけを返す
            return {"id": p["id"], "hidden": True, "span": p.get("span", 0), "wide": p["wide"]}
        d = board["data"].get(p["id"]) or {"at": "", "result": None}
        shown = {k: p[k] for k in ("id", "title", "conditions", "sql", "wide")} | {
            "removable": removable(board, p, who),
            "style": p["chart"], "span": p.get("span", 0), "height": p.get("height", 0), "marts": sorted(marts.used(p["sql"])), "at": d["at"], "failed": bool(d.get("failed")), "result": d["result"]}
        if d["result"]:
            picked = charts.only(d["result"], p["columns"]) if p["columns"] else None
            shown |= {"chart": charts.build(picked or d["result"], p["chart"]), "issues": checks.run(p["conditions"], p["sql"], d["result"], "", marts=known)}
        return shown
    mine, full = role(board, who), whole(board, who)
    more = {}
    if mine in EDITORS and full:
        talk = [t for t in (readable(t, who, mails) for t in board["talk"]) if t]
        more = {"talk": talk, "unseen": len(board["talk"]) - len(talk), "pending": readable(board["pending"], who, mails), "undo": len(board["past"]),
                "learned": memory.learned(db, who, board["id"])}
    names, teams = {g["id"]: g["name"] for g in groups.choices(db, who)}, {} if auth.MODE == "local" else dict(groups.everything(db))
    needed = [proven(board, p) for p in board["panels"]] if names else []
    # 共有する前に、相手のグループに見えない部品の数を知らせる
    row = lambda k, n: {"id": k, "name": n, "hidden": None if k not in names else sum(t is None or not set(t) <= set(teams[k]["tables"]) for t in needed) if k in teams else 0}
    if mine == "owner":
        # 自分が入っていないグループにも、管理者が共有していることがある
        every = {key: g["name"] for key, g in teams.items()}
        given = {key: level for key, level in shared_groups(board).items() if key in every}
        more |= {"share": {**board["share"], "people": by_email(db, board), "groups": given}, "groups": [row(k, n) for k, n in {**names, **{k: every[k] for k in given}}.items()]}
    elif can_share := sharable(who, names) if mine == "edit" else {}:
        more |= {"share": {"groups": {k: v for k, v in shared_groups(board).items() if k in can_share}}, "groups": [row(k, n) for k, n in can_share.items()]}
    if manages(board, who):  # 消す前に、だれに見えなくなるかを知らせる
        more |= {"manage": True, "reach": reach(db, board, teams)}
    if (given := board.get("handed")) and given["to"] == who.id:
        more |= {"handed": {"by": given["name"], "at": given["at"]}}
    if board.get("creator", board["owner"]) != board["owner"]:
        more |= {"creator": accounts.called(mails, board["creator"], board["creator_name"])}
    return {"id": board["id"], "title": board["title"], "owner": accounts.called(mails, board["owner"], board.get("owner_name") or board["owner"]), "role": mine, "panels": [draw(p) for p in board["panels"]],
            "schedule": board["schedule"], "next_at": board["next_at"], "upkeep": upkeep.shown(board, upkeep.registered(db)), **more,
            "problems": board["problems"] if full else ["一部のデータを更新できませんでした"] if board["problems"] else [], "editable": mine in EDITORS and full}


NOBODY = "mail:"  # まだ登録していない人への共有。画面には出すが、あとで誰がそのメールで登録しても見せない


def acquainted(db, who: groups.Access, mail: str) -> bool:
    """登録の有無や、見られる表を知ってよい相手か。管理者は全員、ほかの人は自分のグループの人だけ。"""
    return not who.limited or any(mail in g["members"] for key, g in groups.everything(db) if key in who.groups)


def questions(db, board: dict, who: groups.Access, mail: str) -> list[str]:
    """人に渡す前に確かめてもらうこと。知ってよい相手でなければ、登録の有無が分からないよう、いつも同じ文にする。"""
    if auth.MODE == "local":
        return []
    if not acquainted(db, who, mail):
        return ["この人が相手の本人か、確かめてください", "一部が見えないことがあります", "まだ登録していない人には届きません。登録のあとに、外して加え直してください"]
    partner, asks = groups.access(db, mail), []
    if text := accounts.doubt(db.get_auth("user", mail) if auth.MODE == "login" else None):
        asks.append(text)
    if hidden := sum(not sees(board, p, partner) for p in board["panels"]):
        asks.append(f"この人には、{len(board['panels'])}つのうち{hidden}つが見えません")
    return asks


def people_ids(db) -> dict[str, str] | None:
    """{メール: ID}。登録の一覧がない設定では None（メールをそのままIDに使う）。"""
    return {mail: key for key, mail in accounts.ids(db).items()} if auth.MODE == "login" else None


def by_email(db, board: dict) -> dict[str, str]:
    """共有した相手。保存しているIDを、画面に出すメールに直す。削除された人は出さない。"""
    if auth.MODE != "login":
        return board["share"]["people"]
    ids = accounts.ids(db)
    return {ids.get(key) or key[len(NOBODY):]: level for key, level in board["share"]["people"].items() if key in ids or key.startswith(NOBODY)}


def reach(db, board: dict, teams: dict) -> dict:
    """共有している相手の数。"""
    return {"people": len(by_email(db, board)), "groups": sum(k in teams for k in shared_groups(board)), "everyone": bool(board["share"]["everyone"])}


def sharable(who: groups.Access, names: dict[str, str]) -> dict[str, str]:
    """ほかの人が作ったものを共有できる先。管理者はどのグループにも、責任者は自分のグループにだけ。"""
    return {k: n for k, n in names.items() if not who.limited or who.groups.get(k) == "lead"}


# --- 会話で作る
def material(db, board: dict, text: str, who: groups.Access) -> dict:
    """AIに渡すのは、頼んだ人が見られるものだけ。"""
    talk = [t for t in (readable(t, who) for t in board["talk"]) if t]
    return {
        "定義": who.definitions(semantic.load(db)["definitions"]), "マートを作れるか": warehouse.source.can_build,
        "今のマート": [{k: m[k] for k in ("name", "description", "grain", "sql")} | {"足せない列": marks.columns(m["sql"])} for m in who.marts(marts.load(db))],
        "ダッシュボードの名前": board["title"],
        "今の部品": [{k: p[k] for k in ("id", "title", "conditions", "sql", "columns", "chart", "wide")} | {"外せる": removable(board, p, who)} for p in board["panels"]],
        "これまでの会話": [{"依頼": t["text"], "返事": t["reply"]} for t in talk[-10:]], "依頼": text}


def examine(db, plan: llm.BoardPlan, board: dict, agreed: dict, who: groups.Access) -> tuple[list[dict], set[str]]:
    """案を実際に動かして確かめる。返り値: AIに返す指摘と、だめな部品のid。"""
    known, wrong, bad, trial = marts.load(db), [], set(), []
    for m in plan.marts:
        error = ("了承された構成にないマートは作れない" if m.name not in {x["name"] for x in agreed["marts"]} else ""
                 ) or marts.error(m, known, who.run) or "。".join(marks.problems(m.sql))
        if error:
            wrong.append({"対象": m.name, "誤り": error})
        else:
            trial.append(m.model_dump())
    ids, left = {p["id"] for p in board["panels"]}, len(board["panels"])
    for c in plan.changes:
        error = ""
        if (c.id in ids) == (c.action == "追加"):
            error = "id が今の部品と合っていない"
        elif c.action == "削除":
            left -= 1
        else:
            left += c.action == "追加"
            try:
                found = who.run(c.sql, trial)
                error = "結果が0行になる" if not found["rows"] else "行が多すぎる。50行までに絞る" if found["truncated"] else ""
            except warehouse.QueryError as e:
                error = str(e)[:500]
        if left > MAX_PANELS:
            error = f"部品は全部で{MAX_PANELS}個まで"
        if error:
            wrong.append({"対象": f"{c.id} {c.title}", "誤り": error})
            bad.add(c.id)
        elif found := marks.problems(c.sql, [*known, *trial]):  # 正しい計算のこともあるので、直らなければ注意を付けて入れる
            wrong.append({"対象": f"{c.id} {c.title}", "誤り": "。".join(found) + "。合計を合計で割る形に直す。平均を日数ぶん足す計算なら、平均 × 日数 と書く"})
    return wrong, bad


def design(db, ai, board: dict, text: str, agreed: dict, who: groups.Access) -> llm.BoardPlan:
    payload, titles, refused = {**material(db, board, text, who), "了承された構成": agreed}, {p["id"]: p["title"] for p in board["panels"]}, {}
    locked = {p["id"] for p in board["panels"] if not removable(board, p, who)}

    def ask(payload):
        found = ai.board(payload)
        refused.update({c.id: titles[c.id] for c in found.changes if c.action == "削除" and c.id in locked})
        found.changes = [c for c in found.changes if c.id not in refused]
        return found
    plan = ask(payload)
    wrong, bad = examine(db, plan, board, agreed, who)
    if wrong:
        plan = ask({**payload, "前の案": plan.model_dump(), "直すところ": wrong})
        wrong, bad = examine(db, plan, board, agreed, who)
    if wrong:  # 2回目もだめなものは入れず、入れなかったことを伝える
        log.warning("部品を作れない board=%s %s", board["id"], wrong)
        lost = [c.title or c.id for c in plan.changes if c.id in bad]
        plan.changes = [c for c in plan.changes if c.id not in bad]
        if lost:
            plan.message += "\nうまく集計できず、入れていないもの: " + "、".join(lost)
    needed, failed = set().union(*(marts.used(c.sql) for c in plan.changes)), {w["対象"] for w in wrong}
    plan.marts = [m for m in plan.marts if m.name in needed and m.name not in failed]
    if refused:
        note = "ほかの人が足した部品なので、外さずに残しました（外せるのは足した人、オーナー、管理者）: " + "、".join(refused.values())
        plan.message = f"{plan.message}\n{note}" if plan.changes else note
    if not plan.changes and agreed["items"] and not refused:
        raise llm.LLMError("動く部品を作れませんでした")
    return plan


def apply(board: dict, plan: llm.BoardPlan, who: groups.Access) -> None:
    """会話の間に別の人が変えていても、最新の中身に変更だけを当てる。ほかの人が足した部品は外さない。"""
    board["title"] = plan.title.strip()[:40] or board["title"]
    board["past"] = [*board["past"], board["panels"]][-MAX_PAST:]
    panels, renamed = {p["id"]: p for p in board["panels"]}, {}
    for c in plan.changes:
        if c.action == "削除":
            if c.id in panels and removable(board, panels[c.id], who):
                panels.pop(c.id)
        elif c.action == "追加" or c.id in panels:
            renamed[c.id] = key = uuid.uuid4().hex[:8] if c.action == "追加" else c.id
            old, new = panels.get(key), c.model_dump(exclude={"action", "id"})
            # 手で決めた大きさは残す。幅や形を変える依頼だったら、その依頼のほうを使う
            kept = {k: old[k] for k, by in (("span", "wide"), ("height", "chart")) if k in old and old[by] == new[by]} if old else {}
            by = {"by": who.id} if c.action == "追加" else {"by": old["by"]} if "by" in old else {}
            panels[key] = {"id": key, **by, **new, **kept}
    had = {p["id"] for p in board["panels"]}
    for key in [k for k in reversed(panels) if k not in had][:max(0, len(panels) - MAX_PANELS)]:
        panels.pop(key)  # 上限を超えた分は、今回足すほうを減らす。前からある部品を押し出さない
    order = [renamed.get(i, i) for i in plan.order]
    board["panels"] = sorted(panels.values(), key=lambda p: order.index(p["id"]) if p["id"] in order else len(order))


def say(board: dict, who: groups.Access, text: str, reply: str, choices: list[str] = ()) -> None:
    board["talk"] = [*board["talk"], {"at": now(), "by": who.id, "name": who.email, "saw": who.saw(), "text": text, "reply": reply, "choices": list(choices)}][-MAX_TALK:]


def new_board(who: groups.Access, title: str = "") -> dict:
    return {"id": uuid.uuid4().hex, "title": title, "owner": who.id, "owner_name": who.email, "created_at": now(), "panels": [], "past": [], "talk": [], "pending": None,
            "data": {}, "refreshed_at": "", "problems": [], "schedule": {"every": "", "hour": 7, "weekday": 0, "day": 1}, "next_at": "",
            "share": {"everyone": "", "people": {}, "groups": {}}}


def unusable(board: dict, e: Exception) -> HTTPException:
    log.error("AIの返事を使えない board=%s", board["id"], exc_info=e)
    return HTTPException(502, budget.sorry(e))


def hear(request: Request, board: dict, body: Question, who: groups.Access):
    """要望に対する構成を考える。返り値は、最新のダッシュボードに当てる変更。"""
    groups.need_data(who)
    db, text = request.app.state.db, body.text.strip()
    ai = request.app.state.ai
    ai = ai.using(chosen(ai, body.model), memory.for_ai(db, who), who.describe())
    try:
        payload = material(db, board, text, who)
        if waiting := readable(board["pending"], who):
            payload["了承を待っている構成"] = waiting
        found = ai.outline(payload)
        agreed = found.model_dump(exclude={"remember", "choices"})  # 構成は、一緒に編集する人にも見える
        plan = None
        if found.ready and found.look_only and board["panels"]:
            # 見た目だけの変更は、確認を挟まずに反映する。集計が変わる案だったら、構成の確認に回す
            plan = design(db, ai, board, text, {**agreed, "marts": []}, who)
            before = {p["id"]: p["sql"].split() for p in board["panels"]}
            if plan.marts or any(c.action != "削除" and before.get(c.id) != c.sql.split() for c in plan.changes):
                plan = None
    except llm.ERRORS as e:
        raise unusable(board, e) from e
    memory.learn(db, who, found.remember, board["id"])

    def act(b):
        b["title"] = b["title"] or found.title.strip()[:40] or "新しいダッシュボード"
        if plan:
            apply(b, plan, who)
            b["pending"] = None
        elif found.ready:
            b["pending"] = {**agreed, "saw": who.saw()}
        say(b, who, text, plan.message if plan else found.message, [] if found.ready else found.choices[:4])
    return act


@router.get("/api/boards")
def board_list(request: Request, email: User):
    who = groups.access(request.app.state.db, email)
    found = [(b, role(b, who)) for b in request.app.state.db.boards()]
    return [{"id": b["id"], "title": b["title"], "role": r, "editable": r in EDITORS and whole(b, who), "notice": bool(b.get("stop_at")), "handed": (b.get("handed") or {}).get("to") == who.id} for b, r in sorted(found, key=lambda x: x[0]["created_at"]) if r]


@router.post("/api/boards", dependencies=FROM_APP)
def create(body: Question, request: Request, email: User):
    db = request.app.state.db
    who = groups.access(db, email)
    board = new_board(who)
    hear(request, board, body, who)(board)
    db.put_board(board)
    return show(db, board, email)


@router.get("/api/boards/{board_id}")
def read(board_id: str, request: Request, email: User):
    db = request.app.state.db
    who = groups.access(db, email)
    board = db.get_board(board_id)
    if board and shared(board, who):  # 読む表の記録がまだなければ、確かめてから見せてよいかを決める
        board = settle(db, board)
    return show(db, upkeep.seen(db, allowed(board, who), who.id), email)


def change(request: Request, board_id: str, email: str, act, *roles: str) -> dict:
    """権限は、書き換える直前の最新の中身で確かめる。"""
    db = request.app.state.db
    who = groups.access(db, email)

    def write(board):
        allowed(board, who, *(roles or EDITORS))
        act(board)
    board = db.change_board(board_id, write)
    return show(db, allowed(settle(db, board) if board else None, who), email)


@router.post("/api/boards/{board_id}/talk", dependencies=FROM_APP)
def talk(board_id: str, body: Question, request: Request, email: User):
    who = groups.access(request.app.state.db, email)
    board = allowed(request.app.state.db.get_board(board_id), who, *EDITORS)
    return change(request, board_id, email, hear(request, board, body, who))


class Build(BaseModel):
    model: str | None = None
    auto: bool = False  # 直しの依頼から、確認を挟まずに続けて作るとき
    items: list[int] | None = None  # 作るものの番号。なければ、候補を除いた全部


@router.post("/api/boards/{board_id}/build", dependencies=FROM_APP)
def build(board_id: str, body: Build, request: Request, email: User):
    """了承された構成を作る。画面から受け取るのは選んだ番号だけで、中身は保存済みの構成を使う。"""
    db, ai = request.app.state.db, request.app.state.ai
    who = groups.access(db, email)
    board = allowed(db.get_board(board_id), who, *EDITORS)
    waiting, gone = board["pending"], HTTPException(409, "この構成はすでに処理されています。開き直してください")
    agreed = readable(waiting, who)
    if not agreed:
        raise gone
    picked = [i for n, i in enumerate(agreed["items"]) if (n in body.items if body.items is not None else not i.get("later"))]
    if not picked:
        raise HTTPException(400, "作るものを1つ以上選んでください")
    left = [i["title"] for i in agreed["items"] if i not in picked]
    ai = ai.using(chosen(ai, body.model), data=who.describe())
    try:
        plan = design(db, ai, board, board["talk"][-1]["text"], {**agreed, "items": picked}, who)
    except llm.ERRORS as e:
        raise unusable(board, e) from e

    def act(b):
        if b["pending"] != waiting:
            raise gone
        apply(b, plan, who)
        b["pending"] = None
        if body.auto and b["talk"][-1]["reply"] == agreed["message"]:
            b["talk"][-1] = {**b["talk"][-1], "reply": plan.message, "saw": who.saw()}  # 依頼への返事を、したことに置き換える
            return
        say(b, who, "この構成で作る" + (f"（選ばなかったもの: {'、'.join(left)}）" if left else ""), plan.message)
    try:
        made = marts.create(db, plan.marts, who)
    except warehouse.QueryError as e:
        log.exception("マートを作れない board=%s", board_id)
        raise HTTPException(409, "マートを作れませんでした。もう一度、作りたいものを伝えてください") from e
    try:
        return change(request, board_id, email, act)
    except HTTPException:
        marts.remove(db, made)
        raise


@router.post("/api/boards/{board_id}/undo", dependencies=FROM_APP)
def undo(board_id: str, request: Request, email: User):
    who = groups.access(request.app.state.db, email)

    def act(b):
        if not b["past"]:
            raise HTTPException(409, "これより前の状態はありません")
        before = b["past"].pop()
        ids = {p["id"] for p in before}
        kept = [p for p in b["panels"] if p["id"] not in ids and not removable(b, p, who)]  # 戻すと消えてしまう、ほかの人の部品
        if len(before) + len(kept) > MAX_PANELS:
            raise HTTPException(409, f"元に戻すと、ほかの人が足した部品と合わせて{MAX_PANELS}個を超えるため、何も変えていません。いらない部品を外してから、もう一度お試しください")
        b["panels"] = [*before, *kept]
        say(b, who, "元に戻す", "1つ前の状態に戻しました。" + ("ほかの人が足した部品は残しました。" if kept else ""))
    return change(request, board_id, email, act)


class Place(BaseModel):
    id: str = Field(max_length=40)
    title: str = Field(min_length=1, max_length=60)
    chart: Literal[charts.STYLES]
    span: int = Field(ge=3, le=12)  # 横幅。画面を12に割った数
    height: int = Field(ge=0, le=1000)  # グラフの高さ。0は中身に合わせる


class Layout(BaseModel):
    panels: list[Place] = Field(max_length=MAX_PANELS)
    removed: list[str] = Field(default=[], max_length=MAX_PANELS)


@router.post("/api/boards/{board_id}/layout", dependencies=FROM_APP)
def layout(board_id: str, body: Layout, request: Request, email: User):
    """手で決めた並び、大きさ、題名、グラフの形。集計は変えない。画面にない部品は、別の人が足したものなので残す。"""
    who = groups.access(request.app.state.db, email)

    def act(b):
        if any(p["id"] in body.removed and not removable(b, p, who) for p in b["panels"]):
            raise HTTPException(403, "ほかの人が足した部品は外せません。外せるのは、足した人、オーナー、管理者です")
        now = {p["id"]: p for p in b["panels"] if p["id"] not in body.removed}
        placed = [{**now.pop(p.id), **p.model_dump(), "title": p.title.strip() or "名前なし"} for p in body.panels if p.id in now]
        if (panels := [*placed, *now.values()]) != b["panels"]:
            b["past"] = [*b["past"], b["panels"]][-MAX_PAST:]
            b["panels"] = panels
    return change(request, board_id, email, act)


class Look(BaseModel):
    id: str
    chart: Literal[charts.STYLES]


@router.post("/api/boards/{board_id}/look", dependencies=FROM_APP)
def look(board_id: str, body: Look, request: Request, email: User):
    """グラフの形を変えたらどう見えるか。保存しない。"""
    board = allowed(request.app.state.db.get_board(board_id), groups.access(request.app.state.db, email), *EDITORS)
    panel, data = next((p for p in board["panels"] if p["id"] == body.id), None), board["data"].get(body.id)
    if not panel or not data or not data["result"]:
        raise HTTPException(404, "この部品は、もうありません")
    picked = charts.only(data["result"], panel["columns"]) if panel["columns"] else None
    return {"chart": charts.build(picked or data["result"], body.chart)}


@router.post("/api/boards/{board_id}/cancel", dependencies=FROM_APP)
def cancel(board_id: str, request: Request, email: User):
    who = groups.access(request.app.state.db, email)

    def act(b):
        b["pending"] = None
        say(b, who, "この構成はやめる", "作らずに取り消しました。")
    return change(request, board_id, email, act)


@router.post("/api/boards/{board_id}/refresh", dependencies=FROM_APP)
def refresh_now(board_id: str, request: Request, email: User):
    db = request.app.state.db
    who = groups.access(db, email)
    allowed(db.get_board(board_id), who, *EDITORS)
    return show(db, allowed(refresh(db, board_id), who), email)


class Share(BaseModel):
    everyone: Literal["", "view", "edit"]
    people: dict[str, Literal["view", "edit"]] = Field(max_length=100)
    groups: dict[str, Literal["view", "edit"]] | None = Field(default=None, max_length=100)
    sure: bool = False  # 確かめることに、答えた


@router.post("/api/boards/{board_id}/share", dependencies=FROM_APP)
def share(board_id: str, body: Share, request: Request, email: User):
    try:
        people = {accounts.normal(who): level for who, level in body.people.items()}
    except accounts.Refused as e:
        raise HTTPException(400, str(e)) from e
    db = request.app.state.db
    who = groups.access(db, email)
    board = allowed(db.get_board(board_id), who, "owner")
    had = by_email(db, board)
    if not body.sure and (asks := [text for mail in people if mail not in had for text in questions(db, board, who, mail)]):
        raise HTTPException(409, {"ask": list(dict.fromkeys(asks))})
    if (ids := people_ids(db)) is not None:
        if not who.limited and (gone := [mail for mail in people if mail not in ids and mail not in had]):
            raise HTTPException(400, f"まだ登録していない人には共有できません: {'、'.join(gone)}")
        keys = {mail: key for key in board["share"]["people"] for mail in by_email(db, {"share": {"people": {key: ""}}})}
        people = {keys.get(mail) or ids.get(mail) or NOBODY + mail: level for mail, level in people.items()}
    known = {g["id"] for g in groups.choices(db, who)}

    def act(b):
        given = shared_groups(b) if body.groups is None else body.groups
        if not set(given) <= known | set(shared_groups(b)):
            raise HTTPException(403, "自分が入っていないグループには共有できません")
        b["share"] = {"everyone": body.everyone, "people": people, "groups": given}
    return change(request, board_id, email, act, "owner")


class ShareGroup(BaseModel):
    group: str = Field(max_length=40)
    level: Literal["", "view", "edit"]


@router.post("/api/boards/{board_id}/share-group", dependencies=FROM_APP)
def share_group(board_id: str, body: ShareGroup, request: Request, email: User):
    """ほかの人が作ったものを、管理者や責任者がグループに共有する。編集できるものだけ。"""
    db = request.app.state.db
    who = groups.access(db, email)
    if body.group not in sharable(who, {g["id"]: g["name"] for g in groups.choices(db, who)}):
        raise HTTPException(403, "このグループの責任者か、管理者だけができます")

    def act(b):
        given = {k: v for k, v in shared_groups(b).items() if k != body.group}
        b["share"] = {**b["share"], "groups": {**given, body.group: body.level} if body.level else given}
    return change(request, board_id, email, act)


class Pin(BaseModel):
    chat_id: str
    board_id: str | None = None  # なければ新しく作る


@router.post("/api/pins", dependencies=FROM_APP)
def pin(body: Pin, request: Request, email: User):
    """質問の答えを、そのまま部品にする。条件は質問のときに了承済みで、SQLも保存済みのものを使う。"""
    db = request.app.state.db
    chat = db.get(body.chat_id)
    who = groups.access(db, email)
    if not chat or chat["user"] != who.id or chat["status"] != "answered" or not who.covers(chat.get("saw")) or not who.covers(chat.get("tables")):
        raise HTTPException(404, "見つかりません")
    panel = llm.Change(action="追加", id="new1", title=chat["question"][:60], conditions=chat["conditions"], sql=chat["sql"], columns=[],
                       chart=chat.get("chart") or "おまかせ", wide=False)

    def act(b):
        if len(b["panels"]) >= MAX_PANELS:
            raise HTTPException(409, f"部品は{MAX_PANELS}個までです")
        apply(b, llm.BoardPlan(message="", title="", marts=[], changes=[panel], order=[p["id"] for p in b["panels"]]), who)
        say(b, who, f"質問の答えを追加: {chat['question']}", "追加しました。")
    if body.board_id:
        return {"id": change(request, body.board_id, email, act)["id"]}
    board = new_board(who, chat["question"][:40])
    act(board)
    db.put_board(board)
    return {"id": board["id"]}


# --- 定期更新
class Schedule(BaseModel):
    every: Literal["", "day", "week", "month"]
    hour: int = Field(ge=0, le=23)
    weekday: int = Field(default=0, ge=0, le=6)  # 0 が月曜
    day: int = Field(default=1, ge=1, le=28)


def following(schedule: dict, after: datetime) -> str:
    """after より後で、最初に当たる時刻。"""
    if not schedule["every"]:
        return ""
    at = after.astimezone(JST).replace(hour=schedule["hour"], minute=0, second=0, microsecond=0)
    fits = {"day": lambda d: True, "week": lambda d: d.weekday() == schedule["weekday"], "month": lambda d: d.day == schedule["day"]}[schedule["every"]]
    while at <= after or not fits(at):
        at += timedelta(days=1)
    return at.astimezone(timezone.utc).isoformat()


@router.post("/api/boards/{board_id}/schedule", dependencies=FROM_APP)
def set_schedule(board_id: str, body: Schedule, request: Request, email: User):
    schedule = body.model_dump()

    def act(b):
        upkeep.clear(b)
        b.update(schedule=schedule, next_at=following(schedule, datetime.now(timezone.utc)))
    return change(request, board_id, email, act)


@router.post("/api/boards/{board_id}/using", dependencies=FROM_APP)
def using(board_id: str, request: Request, email: User):
    """停止の予告への返事。見るだけの人でもできる。止まった後に元の時刻で再開するのは、編集できる人だけ。"""
    who = groups.access(request.app.state.db, email)

    def act(b):
        if b.get("stopped"):
            allowed(b, who, *EDITORS)
            b.update(schedule=b["before"], next_at=following(b["before"], datetime.now(timezone.utc)))
        upkeep.clear(b)
    return change(request, board_id, email, act, "owner", "edit", "view")


def give(board: dict, key: str, mail: str) -> None:
    """オーナーを替える。作った人の記録は残す。"""
    board.setdefault("creator", board["owner"])
    board.setdefault("creator_name", board.get("owner_name") or board["owner"])
    board["owner"], board["owner_name"] = key, mail
    board["share"]["people"].pop(key, None)


@router.post("/api/boards/{board_id}/adopt", dependencies=FROM_APP)
def adopt(board_id: str, request: Request, email: User):
    """作った人がもういないダッシュボードを、編集できる人が引き継ぐ。"""
    db = request.app.state.db
    people, mine = upkeep.registered(db), auth.identity(db, email)

    def act(b):
        if not upkeep.orphan(b, people):
            raise HTTPException(409, "管理する人がいるため、引き継げません")
        give(b, mine, email)
    return change(request, board_id, email, act)


class Taken(Exception):
    pass


def run_due(db) -> int:
    """時刻が来たものを更新する。先に次の時刻へ進めるので、同時に動いても2回は更新しない。止まっていた間の分は1回にまとめる。"""
    done = 0
    upkeep.purge(db)
    upkeep.look_over(db)
    people = upkeep.registered(db)
    for board in upkeep.live(db):
        def take(b, seen=board["next_at"]):
            if b["next_at"] != seen or b.get("trashed"):
                raise Taken
            b["next_at"] = following(b["schedule"], datetime.now(timezone.utc))
        if not board["next_at"] or board["next_at"] > now():
            continue
        try:
            if db.change_board(board["id"], take):
                after = refresh(db, board["id"])
                done += 1
                if after and after["problems"] and upkeep.orphan(after, people) and not after.get("pinned"):
                    db.change_board(board["id"], lambda b: upkeep.stop(b, "broken"))  # 直す人がいないので、壊れたまま動かし続けない
        except Taken:
            pass
        except Exception:  # 1つの失敗で、ほかの更新を止めない
            log.exception("定期更新に失敗 board=%s", board["id"])
    return done


@asynccontextmanager
async def timer(app):
    """サーバーの起動中、30秒ごとに見る。Cloud Runは待っている間に止まるので使わず、app/refresh.py を外から動かす。"""
    stop = threading.Event()

    def loop():
        while not stop.wait(30):
            try:
                run_due(app.state.db)
            except Exception:
                log.exception("定期更新の確認に失敗")
    if not auth.on_cloud_run():
        threading.Thread(target=loop, daemon=True).start()
    yield
    stop.set()


# --- 依存関係（管理者）
def users(db, mart: str) -> list[dict]:
    """マートを使うダッシュボード。ごみ箱の中のものも、戻せるように、使っているものとして数える。"""
    return [b for b in db.boards() if any(mart in marts.used(p["sql"]) for p in b["panels"])]


@router.get("/api/admin/lineage")
def lineage(request: Request, email: Admin):
    """元の表 → マート → ダッシュボード。"""
    db, source = request.app.state.db, warehouse.source
    people, boards, mails = upkeep.registered(db), [], accounts.ids(db) if auth.MODE == "login" else {}
    teams = {} if auth.MODE == "local" else dict(groups.everything(db))
    for b in sorted(upkeep.live(db), key=lambda b: b["created_at"]):
        names = set().union(*(marts.used(p["sql"]) for p in b["panels"]))
        tables = set().union(*(source.reads(p["sql"]) for p in b["panels"]))
        boards.append({k: b[k] for k in ("id", "title", "schedule", "next_at", "problems")} | {
            "owner": accounts.called(mails, b["owner"], b.get("owner_name") or b["owner"]),
            **upkeep.shown(b, people), "seen_at": upkeep.last_seen(b), "viewers": sorted(mails.get(v, v) for v in upkeep.viewers(b) if not mails or v in mails),
            "reach": reach(db, b, teams), "panels": len(b["panels"]), "marts": sorted(names), "tables": sorted(tables),
            "refreshed_at": max([d["at"] for d in b["data"].values()], default="")})
    return {"tables": [{"name": t["name"], "title": (t["description"] or t["name"]).split("。")[0]} for t in source.tables()],
            "marts": [marts.public(m) | {"owner": accounts.called(mails, m.get("owner_id") or m["owner"], m["owner"]), "in_trash": sum(bool(b.get("trashed")) for b in users(db, m["name"])), "tables": m.get("tables") or source.reads(m["sql"]), "marks": marks.columns(m["sql"])} for m in marts.load(db)], "boards": boards}


class Upkeep(BaseModel):
    action: Literal["notice", "cancel", "pin", "unpin"]
    reason: str = Field(default="", max_length=100)


@router.post("/api/admin/boards/{board_id}/upkeep", dependencies=FROM_APP)
def set_upkeep(board_id: str, body: Upkeep, request: Request, email: Admin):
    """停止を予告するか、決算用など使用頻度が低くても要るものを「止めない」にする。中身は見せない。"""
    if body.action == "pin" and not body.reason.strip():
        raise HTTPException(400, "止めない理由を書いてください")

    def act(b):
        if b.get("trashed"):
            raise HTTPException(404, "見つかりません")
        if body.action == "notice":
            if not b["schedule"]["every"]:
                raise HTTPException(409, "定期更新がないため、止めるものがありません")
            upkeep.notice(b)
        else:
            b["stop_at"] = ""
            b["pinned"] = body.reason.strip() if body.action == "pin" else "" if body.action == "unpin" else b.get("pinned", "")
    if not request.app.state.db.change_board(board_id, act):
        raise HTTPException(404, "見つかりません")
    return lineage(request, email)
