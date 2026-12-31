"""名義の取り違え、登録の有無、古い記録、エラー文、ヘッダー。"""
import json

import pytest
from test_groups import (ADMIN, LEAD, MEMBER, ORDERS, OTHER, STOCK, admin, ai, answered, browser, built, clean, db, group, home, join, lead,  # noqa: F401
                         make, member, post, register, sales, tables)

from app import auth, groups, main, memory, warehouse

BOSS = "cfo@example.com"


def add(by, key, email, code=200, **more):
    return post(by, f"/api/groups/{key}/add", {"email": email, **more}, code)


def test_責任者の招待で登録した人は確かめてから別のグループや共有に入れる(admin, lead, sales, ai):
    fake = join(lead, sales, BOSS)  # 責任者が、他人のメールで登録できてしまう
    seen = next(u for u in admin.get("/api/admin/users").json() if u["email"] == BOSS)
    assert seen["invited_by"] == seen["unchecked"] == LEAD
    assert next(m for g in admin.get("/api/groups").json()["groups"] for m in g["members"] if m["email"] == BOSS)["unchecked"] == LEAD
    stock, board = group(admin, "物流", "inventory"), built(admin, ai, ("売上", ORDERS))
    asked = add(admin, stock, BOSS, 409)["detail"]["ask"]
    assert asked == [f"この人は{LEAD}さんの招待で登録しました。本人か確かめましたか"]
    path, body = f"/api/boards/{board['id']}/share", {"everyone": "", "people": {BOSS: "view"}}
    assert post(admin, path, body, 409)["detail"]["ask"] == asked
    assert fake.get("/api/boards").json() == [] and not any(m["email"] == BOSS for g in admin.get("/api/groups").json()["groups"] if g["id"] == stock for m in g["members"])
    post(lead, "/api/admin/users/confirm", {"email": BOSS}, 403)
    post(admin, "/api/admin/users/confirm", {"email": BOSS})
    add(admin, stock, BOSS)
    post(admin, path, body)


def test_確かめたと答えれば進められ管理者の招待では聞かない(admin, lead, sales):
    join(lead, sales, BOSS)
    stock = group(admin, "物流", "inventory")
    add(admin, stock, BOSS, sure=True)
    join(admin, sales, OTHER)
    add(admin, stock, OTHER)
    assert next(u for u in admin.get("/api/admin/users").json() if u["email"] == OTHER)["unchecked"] == ""


def test_再設定しても確認していない印は消えない(admin, lead, sales):
    join(lead, sales, BOSS)
    register(browser(), make(admin, "reset", BOSS).json()["token"], password="another long password")
    assert next(u for u in admin.get("/api/admin/users").json() if u["email"] == BOSS)["unchecked"] == LEAD


def test_同じグループでない人の登録の有無と見える数は分からない(admin, member, sales, ai):
    outside = join(admin, group(admin, "物流", "inventory"), OTHER)
    board = built(member, ai, ("売上", ORDERS))
    path = f"/api/boards/{board['id']}/share"
    ask = lambda who, code=409, **more: post(member, path, {"everyone": "", "people": {who: "view"}, **more}, code)
    known, unknown = ask(OTHER), ask("nobody@example.com")
    assert known == unknown and "登録しました" not in json.dumps(known, ensure_ascii=False)
    strip = lambda found: {k: v for k, v in found.items() if k not in ("share",)}
    one, two = ask(OTHER, 200, sure=True), ask("nobody@example.com", 200, sure=True)
    assert strip(one) == strip(two) and list(one["share"]["people"]) == [OTHER] and list(two["share"]["people"]) == ["nobody@example.com"]
    assert outside.get("/api/boards").json() == []


def test_登録前のメールに共有してもあとで登録した人には見せない(admin, member, sales, ai):
    board = built(member, ai, ("売上", ORDERS))
    post(member, f"/api/boards/{board['id']}/share", {"everyone": "", "people": {OTHER: "edit"}, "sure": True})
    later = join(admin, sales, OTHER)
    assert later.get("/api/boards").json() == [] and later.get(f"/api/boards/{board['id']}").status_code == 404
    path = f"/api/boards/{board['id']}/share"
    post(member, path, {"everyone": "", "people": {}})
    post(member, path, {"everyone": "", "people": {OTHER: "edit"}, "sure": True})
    assert later.get(f"/api/boards/{board['id']}").json()["role"] == "edit"


def test_自分が入っていないグループの見えない数は出さない(admin, member, sales, ai):
    stock, board = group(admin, "物流", "inventory"), built(member, ai, ("売上", ORDERS))
    post(admin, f"/api/groups/{stock}/add", {"email": MEMBER})
    post(member, f"/api/boards/{board['id']}/share", {"everyone": "", "people": {}, "groups": {stock: "view"}})
    row = lambda: next(g for g in member.get(f"/api/boards/{board['id']}").json()["groups"] if g["id"] == stock)
    assert row()["hidden"] == 1
    post(admin, f"/api/groups/{stock}/drop", {"email": MEMBER})
    assert row()["hidden"] is None


def test_表の記録がないAIのメモリは出さない(db, member):
    who, row = groups.access(db, MEMBER), lambda text, **more: {"id": text, "text": text, "at": "2026-12-01", "from": "", **more}
    memory.save(db, who.id, [row("在庫の担当", by="AI"), row("自分で書いた", by="本人"), row("注文を見る", by="AI", tables=["orders"])])
    assert [m["text"] for m in member.get("/api/memory").json()] == ["自分で書いた", "注文を見る"] and len(memory.for_ai(db, who)) == 2


def test_ログインなしではグループのある保存先を開かない(db, admin, sales, monkeypatch):
    monkeypatch.setattr(auth, "MODE", "local")
    with pytest.raises(RuntimeError, match="AUTH_MODE=local"):
        groups.alone(db)


def test_途中の結果の名前が重なるときは別の名前にするよう伝える():
    who = groups.Access("x", {"orders"})
    with pytest.raises(warehouse.QueryError, match="step_1") as found:
        who.run("with inventory as (select category from orders) select * from inventory", [])
    assert clean(str(found.value))
    with pytest.raises(warehouse.QueryError) as found:
        who.run(STOCK, [])
    assert "step_1" not in str(found.value) and clean(str(found.value))


def test_時差つきの日時も結果に出せる():
    found = warehouse.run("select now() as a, current_timestamp as a, max(amount) as b from orders")
    assert found["columns"][:2] == ["a", "a"] and all(isinstance(v, str) for v in found["rows"][0][:2]) and found["rows"][0][2] > 0


def test_種類を推測させずデータを残させない(admin):
    page, data = admin.get("/"), admin.get("/api/me")
    assert page.headers["x-content-type-options"] == data.headers["x-content-type-options"] == "nosniff" and data.headers["cache-control"] == "no-store"
    assert page.headers["cache-control"] == "no-cache"


def test_入り直した人と前の人を見分けられる(admin, member, sales, ai):
    chat, board = answered(member, ai), built(member, ai, ("売上", ORDERS))
    post(member, f"/api/boards/{board['id']}/share", {"everyone": "view", "people": {}})
    make(admin, "delete")
    join(admin, sales, MEMBER)
    gone = f"{MEMBER}（もういない人）"
    assert admin.get(f"/api/boards/{board['id']}").json()["owner"] == gone
    assert next(c for c in admin.get("/api/admin/chats").json() if c["id"] == chat["id"])["user"] == gone
