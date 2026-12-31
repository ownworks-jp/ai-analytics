"""ごみ箱と、オーナーを移すこと。対象はダッシュボードとマート。できるのは、いまのオーナーと管理者だけ。
消したものは30日間戻せる（期限と片付けは upkeep.py）。オーナーを移しても、作った人の記録は残す。"""
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import accounts, auth, boards, groups, marts, upkeep, warehouse
from .store import now

router = APIRouter()
User = Annotated[str, Depends(auth.user)]
FROM_APP = [Depends(auth.from_app)]
Kind = Literal["boards", "marts"]
MISSING = HTTPException(404, "見つかりません")
FIRST = HTTPException(409, "先にほかの人が変えました。画面を開き直してください")


def holds(mart: dict, who: groups.Access) -> bool:
    """マートのオーナーか、管理者。オーナーでも、元の表を見られなくなっていれば扱えない。IDの記録がない前からのマートは、管理者だけ。"""
    return not who.limited or mart.get("owner_id") == who.id and who.covers(mart.get("tables"))


def mine(db, name: str, who: groups.Access) -> dict:
    found = next((m for m in marts.load(db) if m["name"] == name), None)
    if not found or not holds(found, who):
        raise MISSING
    return found


def edit(db, name: str, change) -> None:
    with marts.lock:
        found = marts.load(db)
        for m in found:
            if m["name"] == name:
                change(m)
                db.put_setting(marts.KEY, {"marts": found})
                return
    raise MISSING


# --- 消す
@router.post("/api/boards/{board_id}/delete", dependencies=FROM_APP)
def delete_board(board_id: str, request: Request, email: User):
    db = request.app.state.db
    who = groups.access(db, email)

    def act(b):
        if b.get("trashed") or not boards.manages(b, who):
            boards.allowed(b, who, "owner")
        b["trashed"] = upkeep.discarded(who)
    if not db.change_board(board_id, act):
        raise MISSING
    return {}


@router.post("/api/marts/{name}/delete", dependencies=FROM_APP)
def delete_mart(name: str, request: Request, email: User):
    db = request.app.state.db
    who = groups.access(db, email)
    with marts.lock:
        found = mine(db, name, who)
        if using := boards.users(db, name):
            hidden = sum(bool(b.get("trashed")) for b in using)
            raise HTTPException(409, f"{len(using)}個のダッシュボードが使っているため、消せません" + (f"（うち{hidden}個はごみ箱の中）" if hidden else ""))
        before = upkeep.bin_of_marts(db)
        upkeep.put_bin(db, [*before, {**found, "id": f"{name}:{now()}", "trashed": upkeep.discarded(who)}])  # 先に定義を残してから、中身を消す
        try:
            marts.remove(db, [name])
        except warehouse.QueryError as e:
            upkeep.put_bin(db, before)
            raise HTTPException(502, str(e)) from e
    return {}


# --- 一覧と、戻す
@router.get("/api/trash")
def listing(request: Request, email: User):
    """本人には自分が消せるもの、管理者には全部。あわせて、自分がオーナーのマート。"""
    db = request.app.state.db
    upkeep.purge(db)
    who, mails = groups.access(db, email), accounts.ids(db) if auth.MODE == "login" else {}
    row = lambda kind, key, title, x: {"kind": kind, "id": key, "title": title, "at": x["trashed"]["at"], "until": x["trashed"]["until"],
                                       "by": accounts.called(mails, x["trashed"]["by"], x["trashed"]["name"])}
    items = [row("boards", b["id"], b["title"], b) | {"owner": accounts.called(mails, b["owner"], b.get("owner_name") or b["owner"])}
             for b in db.boards() if b.get("trashed") and boards.manages(b, who)]
    items += [row("marts", m["id"], m["name"], m) | {"owner": accounts.called(mails, m.get("owner_id") or m["owner"], m["owner"])} for m in upkeep.bin_of_marts(db) if holds(m, who)]
    own = [m for m in marts.load(db) if m.get("owner_id") == who.id and holds(m, who)]
    return {"items": sorted(items, key=lambda x: x["at"], reverse=True), "days": upkeep.KEEP_TRASH,
            "marts": [{"name": m["name"], "description": m["description"], "used": len(boards.users(db, m["name"]))}
                      | ({"handed": {"by": h["name"], "at": h["at"]}} if (h := m.get("handed")) and h["to"] == who.id else {}) for m in own]}


@router.post("/api/trash/boards/{board_id}/restore", dependencies=FROM_APP)
def restore_board(board_id: str, request: Request, email: User):
    """共有も元のまま戻る。見られるかは、これまでどおり表示のたびに、いまの権限で決める。"""
    db = request.app.state.db
    who = groups.access(db, email)

    def act(b):
        if not b.get("trashed") or b["trashed"]["until"] <= now() or not boards.manages(b, who):
            raise MISSING
        del b["trashed"]
        b["next_at"] = boards.following(b["schedule"], datetime.now(timezone.utc))
        if b.get("stop_at"):  # ごみ箱にある間は返事ができないので、予告の日数を数え直す
            upkeep.notice(b)
    if not db.change_board(board_id, act):
        raise MISSING
    return listing(request, email)


@router.post("/api/trash/marts/{key}/restore", dependencies=FROM_APP)
def restore_mart(key: str, request: Request, email: User):
    """残しておいた定義から作り直す。同じ名前のマートが先に作られていたら、上書きしない。"""
    db = request.app.state.db
    who = groups.access(db, email)
    with marts.lock:
        items = upkeep.bin_of_marts(db)
        found = next((m for m in items if m["id"] == key and m["trashed"]["until"] > now() and holds(m, who)), None)
        if not found:
            raise MISSING
        if any(m["name"] == found["name"] for m in marts.load(db)):
            raise HTTPException(409, "同じ名前のマートが、先に作られています。それを消してから戻してください")
        mart = {k: v for k, v in found.items() if k not in ("id", "trashed")}
        try:
            who.run(mart["sql"], [], True)  # 戻す人が、いまも読んでよい表だけか
            mart["tables"] = warehouse.source.build_mart(mart["name"], mart["sql"], new=True)
            db.put_setting(marts.KEY, {"marts": [*marts.load(db), marts._built(mart)]})
        except warehouse.QueryError as e:
            raise HTTPException(409, "元の表が変わったか、読めなくなったため、作り直せませんでした") from e
        upkeep.put_bin(db, [m for m in items if m["id"] != key])
    return listing(request, email)


# --- オーナーを移す
def heirs(db, who: groups.Access) -> set[str]:
    """移せる相手。登録済みの人だけで、管理者には全員、ほかの人には自分のグループの人まで。
    共有しているだけの相手は入れない。移せるかどうかで、登録しているかが分かってしまうため。"""
    teams = groups.everything(db)
    every = set(accounts.ids(db).values()) if auth.MODE == "login" else accounts.ADMINS.union(*(g["members"] for _, g in teams))
    return every if not who.limited else every & set().union(*(g["members"] for key, g in teams if key in who.groups))


def owned(db, kind: str, key: str, who: groups.Access) -> dict:
    """移してよいものか。ごみ箱の中のものは、戻してから移す。"""
    if auth.MODE == "local":
        raise MISSING
    if kind == "marts":
        return mine(db, key, who)
    board = db.get_board(key)
    if not board or board.get("trashed") or not boards.manages(board, who):
        return boards.allowed(board, who, "owner")
    return board


@router.get("/api/{kind}/{key}/heirs")
def candidates(kind: Kind, key: str, request: Request, email: User):
    db = request.app.state.db
    who = groups.access(db, email)
    found = owned(db, kind, key, who)
    now_owner = found["owner"] if kind == "boards" else found.get("owner_id")
    return sorted(mail for mail in heirs(db, who) if auth.identity(db, mail) != now_owner)


class Heir(BaseModel):
    email: str = Field(max_length=254)
    sure: bool = False  # 確かめることに、答えた


@router.post("/api/{kind}/{key}/transfer", dependencies=FROM_APP)
def transfer(kind: Kind, key: str, body: Heir, request: Request, email: User):
    db = request.app.state.db
    who = groups.access(db, email)
    found = owned(db, kind, key, who)
    try:
        mail = accounts.normal(body.email)
    except accounts.Refused as e:
        raise HTTPException(400, str(e)) from e
    heir = auth.identity(db, mail) if mail in heirs(db, who) else ""
    if not heir:  # 登録していない人にも、別のグループの人にも、同じ返事をする
        raise HTTPException(400, "まだ登録していない人には移せません" if not who.limited else "移せるのは、同じグループの人だけです。ほかの人に移すときは、管理者に頼んでください")
    before, name = (found["owner"], found.get("owner_name") or found["owner"]) if kind == "boards" else (found.get("owner_id", ""), found["owner"])
    if heir == before:
        raise HTTPException(400, "この人は、すでにオーナーです")
    if kind == "marts":
        if not groups.access(db, mail).covers(found.get("tables")):
            raise HTTPException(400, "この人は元の表を全部は見られないため、このマートを移せません")
        text = accounts.doubt(db.get_auth("user", mail) if auth.MODE == "login" else None)
        asks = [text] if text else []
    else:
        asks = boards.questions(db, found, who, mail)
    if asks and not body.sure:
        raise HTTPException(409, {"ask": asks})
    stays = auth.MODE != "login" or before in accounts.ids(db)  # 元のオーナーが、まだいるか
    record = {"at": now(), "by": who.id, "name": who.email}

    def move(x, owner):
        """確かめている間に、ほかの人が移していたら、やめる。"""
        if x.get(owner, "") != before:
            raise FIRST
        x["moved"] = [*x.get("moved", []), {**record, "from": before, "to": heir}][-50:]
        x["handed"] = {**record, "to": heir} if heir != who.id else None  # 自分に移したときは、知らせなくてよい

    def board(b):
        if b.get("trashed"):
            raise FIRST
        move(b, "owner")
        boards.give(b, heir, mail)
        if stays:  # 元のオーナーは「編集できる」共有で残す。新しいオーナーが外せる
            b["share"]["people"][before] = "edit"

    def mart(m):
        move(m, "owner_id")
        m.setdefault("creator", m["owner"])
        m.setdefault("creator_id", before)
        m["owner"], m["owner_id"] = mail, heir
    if kind == "marts":
        edit(db, key, mart)
    elif not db.change_board(key, board):
        raise MISSING
    title = found["title"] if kind == "boards" else found["name"]
    db.atomic(lambda tx: accounts.note(tx, email, "オーナーを移した", f"「{title}」を {name} から {mail} へ"))
    return {}


@router.post("/api/{kind}/{key}/noted", dependencies=FROM_APP)
def noted(kind: Kind, key: str, request: Request, email: User):
    """移されたことを、本人が確かめた。"""
    db = request.app.state.db
    me = auth.identity(db, email)

    def act(x):
        if (x.get("handed") or {}).get("to") != me:
            raise MISSING
        x["handed"] = None
    if kind == "marts":
        edit(db, key, act)
    elif not db.change_board(key, act):
        raise MISSING
    return {}
