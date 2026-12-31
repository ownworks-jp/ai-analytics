"""間違って消すのを防ぐごみ箱と、オーナーを移すこと。できてはいけない人が、できてはいけない道からしても断る。"""
from datetime import datetime, timedelta, timezone

import pytest
from test_groups import (ADMIN, LEAD, MEMBER, ORDERS, OTHER, STOCK, admin, ai, answered, browser, built, clean, db, group, home, join, lead,  # noqa: F401
                         make, member, post, register, sales, tables)

from app import boards, groups, llm, marts, trash, upkeep

VIEWER = "viewer@example.com"
COUNT = "select count(*) as \"件数（件）\" from orders"
SALES = ORDERS.split(" order by")[0]


@pytest.fixture
def other(admin, sales):
    return join(admin, sales, OTHER)


@pytest.fixture
def viewer(admin, sales):
    return join(admin, sales, VIEWER)


@pytest.fixture
def board(admin, member, other, viewer, ai):
    """member が作り、other は編集できる、viewer は見るだけ。"""
    found = built(member, ai, ("売上", ORDERS))
    post(member, f"/api/boards/{found['id']}/share", {"everyone": "", "people": {OTHER: "edit", VIEWER: "view"}})
    return found


def titles(client, board):
    return [p.get("title") for p in client.get(f"/api/boards/{board['id']}").json()["panels"]]


def add(client, ai, board, title, sql=COUNT):
    ai.panels = [(title, sql)]
    post(client, f"/api/boards/{board['id']}/talk", {"text": "足して"})
    return post(client, f"/api/boards/{board['id']}/build")


def place(p):
    return {"id": p["id"], "title": p["title"], "chart": p["style"], "span": 6, "height": 0}


def expire(db, board, **ago):
    db.change_board(board["id"], lambda b: b["trashed"].update(until=(datetime.now(timezone.utc) + timedelta(**ago)).isoformat()))


def binned(client):
    return client.get("/api/trash").json()["items"]


# --- ダッシュボード

def test_消せるのはオーナーと管理者だけで消すとだれからも見えない(db, admin, member, other, viewer, board):
    path = f"/api/boards/{board['id']}"
    post(other, path + "/delete", code=403)
    post(viewer, path + "/delete", code=403)
    assert member.get(path).json()["reach"] == {"people": 2, "groups": 0, "everyone": False} and "reach" not in other.get(path).json()
    post(member, path + "/delete")
    for client in (member, other, viewer, admin):
        assert client.get(path).status_code == 404 and client.get("/api/boards").json() == []
        for action, body in (("talk", {"text": "x"}), ("undo", {}), ("refresh", {}), ("using", {}), ("delete", {}), ("adopt", {}), ("transfer", {"email": OTHER}),
                             ("layout", {"panels": []}), ("share", {"everyone": "view", "people": {}}), ("schedule", {"every": "day", "hour": 7})):
            post(client, f"{path}/{action}", body, 404)
    post(admin, f"/api/admin/boards/{board['id']}/upkeep", {"action": "pin", "reason": "x"}, 404)
    assert admin.get("/api/admin/lineage").json()["boards"] == []
    assert binned(other) == binned(viewer) == [] and [x["title"] for x in binned(member)] == [x["title"] for x in binned(admin)] == [board["title"]]
    assert binned(member)[0]["by"] == MEMBER
    for client in (other, viewer):
        post(client, f"/api/trash/boards/{board['id']}/restore", code=404)


def test_共有されていない管理者も消して戻せる(admin, member, board):
    assert admin.get(f"/api/boards/{board['id']}").status_code == 404
    post(admin, f"/api/boards/{board['id']}/delete")
    assert binned(member)[0]["by"] == ADMIN
    post(member, f"/api/trash/boards/{board['id']}/restore")
    assert titles(member, board) == ["売上"] and binned(member) == []


def test_戻すと共有も戻るがいまの権限で決める(db, admin, member, other, viewer, sales, board):
    path = f"/api/boards/{board['id']}"
    post(member, path + "/delete")
    post(admin, f"/api/groups/{sales}/drop", {"email": VIEWER})
    make(admin, "delete", OTHER)
    post(member, f"/api/trash/boards/{board['id']}/restore")
    assert viewer.get(path).status_code == 404 and member.get(path).json()["share"]["people"] == {VIEWER: "view"}
    assert join(admin, sales, OTHER).get(path).status_code == 404


def test_30日の前は戻せて過ぎると戻せず完全に消える(db, member, board):
    post(member, f"/api/boards/{board['id']}/delete")
    until = datetime.fromisoformat(db.get_board(board["id"])["trashed"]["until"])
    assert timedelta(days=30) - timedelta(minutes=1) < until - datetime.now(timezone.utc) <= timedelta(days=30)
    expire(db, board, minutes=1)
    upkeep.purge(db)
    post(member, f"/api/trash/boards/{board['id']}/restore")
    post(member, f"/api/boards/{board['id']}/delete")
    expire(db, board, seconds=-1)
    post(member, f"/api/trash/boards/{board['id']}/restore", code=404)  # 片付けがまだでも、戻せない
    assert db.get_board(board["id"])
    boards.run_due(db)
    assert db.get_board(board["id"]) is None and binned(member) == []


def test_ごみ箱の間は定期更新も停止の予告も進まない(db, member, board, monkeypatch):
    path = f"/api/boards/{board['id']}"
    post(member, path + "/schedule", {"every": "day", "hour": 7})
    db.change_board(board["id"], lambda b: b.update(next_at="2020-01-01T00:00:00+00:00", stop_at="2020-01-01T00:00:00+00:00"))
    post(member, path + "/delete")
    assert boards.run_due(db) == 0 and not db.get_board(board["id"]).get("stopped")
    post(member, f"/api/trash/boards/{board['id']}/restore")
    found = db.get_board(board["id"])
    assert found["next_at"] > found["created_at"] and found["stop_at"] > found["created_at"] and found["schedule"]["every"] == "day"


def test_作っている途中でごみ箱に入れば反映もマートも残さない(db, member, board, ai):
    ai.panels, ai.marts = [("件数", "select * from mart_n")], [llm.NewMart(name="mart_n", description="d", grain=[], sql=COUNT)]
    post(member, f"/api/boards/{board['id']}/talk", {"text": "足して"})
    real = marts.create

    def slow(*a):
        found, who = real(*a), groups.access(db, ADMIN)
        db.change_board(board["id"], lambda b: b.update(trashed=upkeep.discarded(who)))
        return found
    with pytest.MonkeyPatch.context() as m:
        m.setattr(marts, "create", slow)
        post(member, f"/api/boards/{board['id']}/build", code=404)
    assert marts.load(db) == []


# --- 部品

def test_編集できる人は自分が足した部品だけ外せる(admin, member, other, board, ai):
    path = f"/api/boards/{board['id']}"
    seen = add(other, ai, board, "件数")
    first, own = seen["panels"]
    assert (first["removable"], own["removable"]) == (False, True) and all(p["removable"] for p in member.get(path).json()["panels"])
    post(other, path + "/layout", {"panels": [place(own)], "removed": [first["id"]]}, 403)
    assert len(post(other, path + "/layout", {"panels": [place(own)]})["panels"]) == 2  # 黙って書かないだけでも、消えない
    assert [p["title"] for p in post(other, path + "/layout", {"panels": [place(first) | {"title": "直した"}], "removed": [own["id"]]})["panels"]] == ["直した"]
    again = add(other, ai, board, "件数")["panels"][-1]
    assert len(post(member, path + "/layout", {"panels": [], "removed": [again["id"]]})["panels"]) == 1  # オーナーは、だれが足したものも外せる


def test_AIに頼んでもほかの人の部品は外せない(member, other, board, ai, monkeypatch):
    path, first = f"/api/boards/{board['id']}", board["panels"][0]
    blank = dict(title="", conditions=[], sql="", columns=[], chart="おまかせ", wide=False)
    plan = lambda *a, **k: llm.BoardPlan(message="外しました", title="板", marts=[], order=[], changes=[llm.Change(action="削除", id=first["id"], **blank)])
    monkeypatch.setattr(type(ai), "board", plan)
    post(other, path + "/talk", {"text": "売上を外して"})
    assert '"外せる": false' in ai.sent[-1]
    seen = post(other, path + "/build")
    assert titles(other, board) == ["売上"] and "外さずに残しました" in seen["talk"][-1]["reply"] and "外しました" not in seen["talk"][-1]["reply"]
    post(member, path + "/talk", {"text": "売上を外して"})
    post(member, path + "/build")
    assert titles(member, board) == []


def test_元に戻してもほかの人の部品は消えない(member, other, board, ai):
    path = f"/api/boards/{board['id']}"
    add(other, ai, board, "件数")
    add(member, ai, board, "注文の数")
    assert [p["title"] for p in post(other, path + "/undo")["panels"]] == ["売上", "件数", "注文の数"]
    assert [p["title"] for p in post(other, path + "/undo")["panels"]] == ["売上", "注文の数"]  # 自分が足した分は戻る
    seen = post(other, path + "/undo")
    assert {p["title"] for p in seen["panels"]} == {"売上", "注文の数"} and "ほかの人が足した部品は残しました" in seen["talk"][-1]["reply"]


def test_上限を超えて足しても前からの部品を押し出さない(db, member, board):
    full = [{**db.get_board(board["id"])["panels"][0], "id": str(n)} for n in range(boards.MAX_PANELS)]
    found = {**db.get_board(board["id"]), "panels": full}
    new = llm.Change(action="追加", id="new1", title="新", conditions=[], sql=COUNT, columns=[], chart="おまかせ", wide=False)
    boards.apply(found, llm.BoardPlan(message="", title="", marts=[], changes=[new], order=["new1"]), groups.access(db, OTHER))
    assert [p["id"] for p in found["panels"]] == [p["id"] for p in full]


def test_足した人の記録がない部品はオーナーのもの(db, member, other, board):
    db.change_board(board["id"], lambda b: [p.pop("by") for p in b["panels"]])
    assert not other.get(f"/api/boards/{board['id']}").json()["panels"][0]["removable"] and member.get(f"/api/boards/{board['id']}").json()["panels"][0]["removable"]


# --- マート

@pytest.fixture
def mart(member, ai):
    ai.marts = [llm.NewMart(name="mart_sales", description="1行は区分", grain=["カテゴリ"], sql=SALES)]
    found = built(member, ai, ("売上", "select * from mart_sales"))
    ai.marts = []
    return found


def test_マートは使われていないときだけオーナーと管理者が消して戻せる(db, admin, member, other, mart):
    path = "/api/marts/mart_sales/delete"
    post(other, path, code=404)
    assert "1個" in post(member, path, code=409)["detail"]
    post(member, f"/api/boards/{mart['id']}/delete")
    assert "ごみ箱の中" in post(member, path, code=409)["detail"]
    db.delete_board(mart["id"])
    assert [m["used"] for m in member.get("/api/trash").json()["marts"]] == [0] and other.get("/api/trash").json() == {"items": [], "days": 30, "marts": []}
    post(member, path)
    assert marts.load(db) == [] and binned(other) == [] and [x["title"] for x in binned(member)] == [x["title"] for x in binned(admin)] == ["mart_sales"]
    key = binned(member)[0]["id"]
    post(other, f"/api/trash/marts/{key}/restore", code=404)
    assert post(member, f"/api/trash/marts/{key}/restore")["items"] == []
    assert marts.load(db)[0]["rows"] and groups.access(db, MEMBER).run("select * from mart_sales", [])["rows"]


def test_同じ名前のマートが先にあれば上書きせず期限で消える(db, member, mart, ai):
    db.delete_board(mart["id"])
    post(member, "/api/marts/mart_sales/delete")
    key = binned(member)[0]["id"]
    ai.marts = [llm.NewMart(name="mart_sales", description="別のもの", grain=[], sql=COUNT)]
    built(member, ai, ("件数", "select * from mart_sales"))
    post(member, f"/api/trash/marts/{key}/restore", code=409)
    assert marts.load(db)[0]["description"] == "別のもの" and len(binned(member)) == 1
    items = upkeep.bin_of_marts(db)
    items[0]["trashed"]["until"] = "2020-01-01T00:00:00+00:00"
    upkeep.put_bin(db, items)
    post(member, f"/api/trash/marts/{key}/restore", code=404)
    assert binned(member) == [] and upkeep.bin_of_marts(db) == []


def test_元の表を見られなくなった人はマートを扱えない(db, admin, member, sales, mart):
    db.delete_board(mart["id"])
    post(member, "/api/marts/mart_sales/delete")
    key = binned(member)[0]["id"]
    tables(admin, sales, "営業", "inventory")
    assert binned(member) == []
    post(member, f"/api/trash/marts/{key}/restore", code=404)
    post(admin, f"/api/trash/marts/{key}/restore")
    assert member.get("/api/trash").json()["marts"] == []
    post(member, "/api/marts/mart_sales/delete", code=404)


# --- オーナーを移す

def move(client, board, to, code=200, **more):
    return post(client, f"/api/boards/{board['id']}/transfer", {"email": to, **more}, code)


def test_移すと消す共有する移す権限も移り元のオーナーは編集だけになる(db, admin, member, other, board, ai):
    path = f"/api/boards/{board['id']}"
    move(member, board, OTHER)
    mine, was = other.get(path).json(), member.get(path).json()
    assert (mine["role"], was["role"]) == ("owner", "edit") and mine["owner"] == was["owner"] == OTHER and mine["creator"] == MEMBER
    assert mine["share"]["people"] == {MEMBER: "edit", VIEWER: "view"} and mine["handed"]["by"] == MEMBER and "handed" not in was
    post(member, path + "/delete", code=403)
    post(member, path + "/share", {"everyone": "view", "people": {}}, 403)
    move(member, board, VIEWER, 403)
    own = member.get(path).json()["panels"][0]
    assert own["removable"] and mine["panels"][0]["removable"]  # 足した人の記録は変わらない。新しいオーナーも外せる
    assert next(b for b in other.get("/api/boards").json())["handed"]
    post(member, path + "/noted", code=404)
    post(other, path + "/noted")
    assert "handed" not in other.get(path).json()
    post(other, path + "/share", {"everyone": "", "people": {}})
    assert member.get(path).status_code == 404
    moved = db.get_board(board["id"])["moved"]
    ids = {u["email"]: u["id"] for _, u in db.atomic(lambda tx: tx.find("user"))}
    assert [(m["by"], m["from"], m["to"]) for m in moved] == [(ids[MEMBER], ids[MEMBER], ids[OTHER])]
    assert any(e["what"] == "オーナーを移した" and OTHER in e["who"] and e["by"] == MEMBER for e in admin.get("/api/groups").json()["log"])


def test_オーナーと管理者のほかは移せない(admin, member, other, viewer, board):
    for client in (other, viewer):
        move(client, board, OTHER, 403)
        assert client.get(f"/api/boards/{board['id']}/heirs").status_code == 403
    assert member.get(f"/api/boards/{board['id']}/heirs").json() == [OTHER, VIEWER]
    move(admin, board, VIEWER)
    assert viewer.get(f"/api/boards/{board['id']}").json()["role"] == "owner"
    move(admin, board, ADMIN)
    assert "handed" not in admin.get(f"/api/boards/{board['id']}").json()


def test_移せない相手への返事から登録の有無は分からない(admin, member, board):
    outside = "outside@example.com"
    join(admin, group(admin, "物流", "inventory"), outside)
    post(member, f"/api/boards/{board['id']}/share", {"everyone": "", "people": {outside: "view", "nobody@example.com": "view"}, "sure": True})
    answers = [move(member, board, mail, 400, **more) for mail in (outside, "nobody@example.com") for more in ({}, {"sure": True})]
    assert all(a == answers[0] for a in answers) and outside not in member.get(f"/api/boards/{board['id']}/heirs").json()
    post(admin, "/api/admin/users/invite", {"email": "invited@example.com", "role": "member"})
    move(admin, board, "invited@example.com", 400)  # 招待中
    move(admin, board, MEMBER, 400)  # すでにオーナー


def test_削除された人には移せない(admin, member, other, board):
    make(admin, "delete", OTHER)
    move(member, board, OTHER, 400)
    move(admin, board, OTHER, 400)


def test_相手に見えない部品と確かめていない人は移す前に知らせる(db, admin, member, lead, sales, ai):
    stock = group(admin, "物流", "inventory")
    post(admin, f"/api/groups/{stock}/add", {"email": MEMBER})
    fake = join(lead, sales, "cfo@example.com")
    board = built(member, ai, ("売上", ORDERS), ("出荷数", STOCK), ("件数", COUNT))
    asked = move(member, board, "cfo@example.com", 409)["detail"]["ask"]
    assert len(asked) == 2 and LEAD in asked[0] and asked[1] == "この人には、3つのうち1つが見えません" and fake.get("/api/boards").json() == []
    move(member, board, "cfo@example.com", sure=True)
    seen = fake.get(f"/api/boards/{board['id']}").json()
    assert seen["role"] == "owner" and not seen["editable"] and clean(seen)


def test_同時に2人が移しても先の1人だけが通る(db, admin, member, board, monkeypatch):
    real = boards.questions

    def meanwhile(*a):
        monkeypatch.setattr(boards, "questions", real)
        move(admin, board, VIEWER)  # member が確かめている間に、管理者が移す
        return []
    monkeypatch.setattr(boards, "questions", meanwhile)
    move(member, board, OTHER, 409)
    found = db.get_board(board["id"])
    assert len(found["moved"]) == 1 and found["owner_name"] == VIEWER


def test_ごみ箱の中のものは戻してから移す(admin, member, board):
    post(member, f"/api/boards/{board['id']}/delete")
    for client in (member, admin):
        move(client, board, OTHER, 404)


def test_いない人のものを管理者が移しても元の人は共有に残らない(db, admin, member, other, board):
    make(admin, "delete", MEMBER)
    move(admin, board, OTHER)
    seen = other.get(f"/api/boards/{board['id']}").json()
    assert seen["share"]["people"] == {VIEWER: "view"} and seen["creator"] == f"{MEMBER}（もういない人）"


def test_引き継いでも作った人の記録は残る(admin, member, other, board):
    make(admin, "delete", MEMBER)
    seen = post(other, f"/api/boards/{board['id']}/adopt")
    assert seen["role"] == "owner" and seen["creator"] == f"{MEMBER}（もういない人）"


def test_マートは元の表を全部見られる人にだけ移せる(db, admin, member, other, sales, mart):
    path = "/api/marts/mart_sales/transfer"
    outside = join(admin, group(admin, "物流", "inventory"), "outside@example.com")
    post(admin, path, {"email": "outside@example.com"}, 400)
    post(member, path, {"email": "outside@example.com"}, 400)
    post(other, path, {"email": OTHER}, 404)
    assert member.get("/api/marts/mart_sales/heirs").json() == [OTHER]
    post(member, path, {"email": OTHER})
    assert member.get("/api/trash").json()["marts"] == [] and other.get("/api/trash").json()["marts"][0]["handed"]["by"] == MEMBER and other.get("/api/me").json()["handed"] == 1
    post(member, path, {"email": MEMBER}, 404)
    post(other, "/api/marts/mart_sales/noted")
    assert other.get("/api/me").json()["handed"] == 0 and marts.load(db)[0]["creator"] == MEMBER and outside.get("/api/trash").json()["marts"] == []
    shown = admin.get("/api/admin/lineage").json()["marts"][0]
    assert shown["owner"] == OTHER and not {"owner_id", "creator_id", "moved", "handed"} & set(shown)
