"""利用者ごとのメモリ。仕事の役割、課題、いつも見たい切り口など、毎回説明しなくて済むように覚えておくこと。
本人だけが見て、直して、消せる。管理画面には出さない。"""
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import auth, groups
from .store import now

router = APIRouter()
User = Annotated[str, Depends(auth.user)]
MAX_ITEMS, MAX_LENGTH = 50, 200
lock = threading.Lock()


def key(email: str) -> str:
    return "memory:" + quote(email, safe="@")  # Firestoreの名前に / は使えない


def load(db, owner: str) -> list[dict]:
    """owner は利用者のID（groups.Access.id）。"""
    return (db.get_setting(key(owner)) or {"items": []})["items"]


def shown(db, who: groups.Access, items: list[dict] | None = None) -> list[dict]:
    """AIが会話から拾ったものは、そのとき使っていた表をいまも見られるときだけ出す。記録がなければ、何を元にしたか分からないので出さない。"""
    return [{k: v for k, v in m.items() if k != "tables"} for m in (load(db, who.id) if items is None else items) if who.covers(m.get("tables", None if m["by"] == "AI" else []))]


def for_ai(db, who: groups.Access) -> list[dict]:
    return [{"id": m["id"], "内容": m["text"]} for m in shown(db, who)]


def save(db, owner: str, items: list[dict]) -> list[dict]:
    db.put_setting(key(owner), {"items": items})
    return items


def learn(db, who: groups.Access, found: list, source: str) -> None:
    """AIが会話から拾ったこと。source は、どの質問・ダッシュボードで覚えたか。そのときAIに見えていた表も残す。"""
    with lock:
        items = load(db, who.id)
        for f in found[:3]:
            text = f.text.strip()[:MAX_LENGTH]
            if not text or any(m["text"] == text for m in items):
                continue
            items = [m for m in items if m["id"] != f.replaces]
            if len(items) < MAX_ITEMS:
                items.append({"id": uuid.uuid4().hex[:8], "text": text, "by": "AI", "from": source, "at": now(), "tables": who.saw()})
        if found:
            save(db, who.id, items)


def learned(db, who: groups.Access, source: str) -> list[dict]:
    """覚えたばかりのものだけ。画面で知らせて、その場で取り消せるようにする。"""
    recent = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    return [{"id": m["id"], "text": m["text"]} for m in shown(db, who) if m.get("from") == source and m["at"] > recent]


class Item(BaseModel):
    id: str = ""  # なければ追加
    text: str = Field(min_length=1, max_length=MAX_LENGTH)


@router.get("/api/memory")
def read(request: Request, email: User):
    db = request.app.state.db
    return shown(db, groups.access(db, email))


@router.post("/api/memory", dependencies=[Depends(auth.from_app)])
def write(body: Item, request: Request, email: User):
    db, text = request.app.state.db, body.text.strip()
    if not text:
        raise HTTPException(400, "覚えることを書いてください")
    who = groups.access(db, email)
    with lock:
        items = load(db, who.id)
        if body.id:
            if not any(m["id"] == body.id for m in shown(db, who, items)):
                raise HTTPException(404, "見つかりません")
            return shown(db, who, save(db, who.id, [{**m, "text": text, "by": "本人", "at": now()} if m["id"] == body.id else m for m in items]))
        if len(items) >= MAX_ITEMS:
            raise HTTPException(409, f"覚えられるのは{MAX_ITEMS}件までです。使わないものを消してください")
        return shown(db, who, save(db, who.id, [*items, {"id": uuid.uuid4().hex[:8], "text": text, "by": "本人", "from": "", "at": now()}]))


@router.post("/api/memory/{item_id}/delete", dependencies=[Depends(auth.from_app)])
def delete(item_id: str, request: Request, email: User):
    db = request.app.state.db
    who = groups.access(db, email)
    with lock:
        return shown(db, who, save(db, who.id, [m for m in load(db, who.id) if m["id"] != item_id]))
