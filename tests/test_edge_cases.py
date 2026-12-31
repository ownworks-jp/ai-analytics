"""元に戻す、記録の件数、エラー文、定義に関係する表、接続のやり直しの、境目の動き。"""
from types import SimpleNamespace

import pytest
from test_mcp_http import (ADMIN, BASE, MEMBER, ORDERS, OTHER, admin, ai, answered, authorize, built, connect, db, enroll, group, installed, join, lead,  # noqa: F401
                           later, member, post, query, raw, sales, server, tables)

from app import accounts, boards, groups, main, mcp_http, semantic, store, warehouse

COUNT = "select count(*) as \"件数（件）\" from orders"


# --- 元に戻す

@pytest.fixture
def crowded(admin, member, sales, ai):
    """オーナー(admin)が O0、編集者(member)が E0〜E10 を足し、E10 を外したあと、オーナーが X を足した。"""
    board = built(admin, ai, ("O0", ORDERS))
    path = f"/api/boards/{board['id']}"
    post(admin, path + "/share", {"everyone": "", "people": {MEMBER: "edit"}})

    def add(client, title):
        ai.panels = [(title, COUNT)]
        post(client, path + "/talk", {"text": "足して"})
        return post(client, path + "/build")
    for n in range(11):
        last = add(member, f"E{n}")["panels"][-1]
    post(member, path + "/layout", {"panels": [], "removed": [last["id"]]})
    add(admin, "X")
    return path


def test_元に戻しても上限のために他人の部品を消さない(db, admin, member, crowded):
    titles = lambda: [p["title"] for p in admin.get(crowded).json()["panels"]]
    first = post(member, crowded + "/undo")
    assert "X" in titles() and len(first["panels"]) == 12
    before = db.get_board(crowded.rsplit("/", 1)[1])
    assert "12個" in post(member, crowded + "/undo", code=409)["detail"]
    assert "X" in titles() and "O0" in titles() and db.get_board(before["id"])["panels"] == before["panels"] and db.get_board(before["id"])["past"] == before["past"]


# --- 1人の記録で埋まる

def flood(db, who, n):
    for i in range(n):
        db.save({**store.new_chat(who.id, f"q{i}", who=who.email, via="MCP", conditions=[], message=""), "status": "answered"})


def test_ほかの人の記録が多くても自分の履歴は出る(db, admin, member, ai):
    mine = answered(member, ai)
    flood(db, groups.access(db, ADMIN), 301)
    assert [c["id"] for c in member.get("/api/chats").json()] == [mine["id"]] and admin.get("/api/chats").json() == []


def test_MCPの集計は1人ずつ回数を数える(db, server, admin, member, sales, monkeypatch):
    monkeypatch.setattr(mcp_http, "LIMITS", ((3, 3600, "1時間に3回"), (5, 86400, "1日に5回")))
    other = join(admin, sales, OTHER)
    (_, mine), (_, second), (_, theirs) = connect(server, member), connect(server, member), connect(server, other)
    assert all("結果" in query(server, mine["access_token"], COUNT) for _ in range(3))
    for token in (mine, second):  # つなぎ直しても、数え直しにならない
        assert "1時間に3回" in query(server, token["access_token"], COUNT)
    assert "結果" in query(server, theirs["access_token"], COUNT) and len(db.recent(300)) == 4  # 断った分は記録しない
    assert raw(server, mine["access_token"]).status_code == 200


def test_1日の回数は1時間たっても残る(db, server, member, monkeypatch):
    from datetime import timedelta
    monkeypatch.setattr(mcp_http, "LIMITS", ((3, 3600, "1時間に3回"), (5, 86400, "1日に5回")))
    who = groups.access(db, MEMBER)
    for _ in range(3):
        mcp_http.count(db, who)
    later(monkeypatch, timedelta(minutes=61))
    for _ in range(2):
        mcp_http.count(db, who)
    with pytest.raises(Exception, match="1日に5回"):
        mcp_http.count(db, who)
    later(monkeypatch, timedelta(hours=24))
    mcp_http.count(db, who)


def test_定義改善の材料は1人の記録だけで埋まらない(db, admin, member, ai, monkeypatch):
    answered(member, ai)
    flood(db, groups.access(db, ADMIN), 130)
    given = []
    monkeypatch.setattr(ai, "improve", lambda d, records, x: given.extend(records) or SimpleNamespace(proposals=[], summary=""), raising=False)
    semantic.analyze(db, ai, store.now())
    assert len(given) == semantic.MAX_CHATS and "教えて" in [r["質問"] for r in given]


# --- エラー文

PAIRS = [("with x as (select 1 as a) select * from x, {}"), "select * from {}", "select * from main.{}", "with x as (select * from {}) select * from x", "select (select count(*) from {}) as a from orders"]


@pytest.mark.parametrize("sql", PAIRS)
@pytest.mark.parametrize("hidden", ["inventory", "mart_hidden"])
def test_見られない表やマートとない名前で同じ返事をする(sql, hidden):
    who = groups.Access("x", {"orders"}, known=[{"name": "mart_hidden", "sql": "select category from inventory", "description": "", "grain": []}])

    def told(name, *trial):
        with pytest.raises(warehouse.QueryError) as found:
            who.read(sql.format(name), *trial)
        return str(found.value)
    assert told(hidden, []) == told("nosuch", []) and told(hidden) == told("nosuch")  # MCP・ダッシュボードと、画面の質問


BROKEN_MARTS = [{"name": "mart_with", "sql": "with a as (select * from nosuch) select * from a", "description": "", "grain": []},
                {"name": "mart_bad", "sql": "select getenv('X') as a from orders", "description": "", "grain": []}]


@pytest.mark.parametrize("name", ["mart_with", "mart_bad"])
def test_壊れたマートでもない名前と同じ返事をする(name):
    who = groups.Access("x", {"orders"}, known=BROKEN_MARTS)

    def told(name):
        with pytest.raises(warehouse.QueryError) as found:
            who.read(f"select * from {name}", [])
        return str(found.value)
    assert told(name) == told("nosuch")


def test_元の表を確かめていないマートがあることを教えない(monkeypatch):
    monkeypatch.setattr(warehouse.source, "proves", True, raising=False)
    who = groups.Access("x", {"orders"}, known=[{"name": "mart_old", "sql": "select category from orders", "description": "", "grain": []}])
    with pytest.raises(warehouse.QueryError) as old:
        who.read("select * from mart_old", [])
    with pytest.raises(warehouse.QueryError) as none:
        who.read("select * from nosuch", [])
    assert str(old.value) == str(none.value)


# --- 定義に関係する表

@pytest.mark.parametrize("text, expected", [
    ("会員ランクがゴールドの顧客の売上", ["customers", "orders"]), ("完了した注文の注文金額の合計。キャンセルは除く", ["orders"]), ("在庫数が0の日の売上", ["inventory", "orders"]),
    ("店舗ごとの売上", ["orders"]), ("顧客あたりの売上", None), ("store_name ごとの売上", ["orders", "stores"])])
def test_式のある定義も文に出る表を拾う(text, expected):
    assert semantic.about({"description": text, "expression": "sum(amount)"}) == expected


def test_顧客の話をする定義は顧客の表を見られない人に出さない(db, admin, member):
    db.put_setting(semantic.KEY, {"definitions": [{"name": "金の売上", "description": "会員ランクがゴールドの顧客の売上", "expression": "sum(amount)"}],
                                  "proposals": [], "decisions": [], "summary": "", "analyzed_at": "", "analyzed": 0})
    assert member.get("/api/data").json()["definitions"] == [] and len(admin.get("/api/data").json()["definitions"]) == 1


# --- 接続のやり直し

def test_登録が消えていたらやり直し方を画面で見せる(server):
    r = authorize(server, "gone")
    assert r.status_code == 400 and r.headers["content-type"].startswith("text/html") and "接続をやり直してください" in r.text and "claude mcp remove ai-analytics" in r.text
    assert r.headers["cache-control"] == "no-store" and r.headers["x-frame-options"] == "DENY"
    assert authorize(server, enroll(server)).status_code == 302


def test_許可待ちの記録は接続元ごとに上限がある(db, server):
    one, two = enroll(server), enroll(server)
    waiting = lambda: len(db.atomic(lambda tx: tx.find("mcp_ask")))
    for _ in range(mcp_http.MAX_ASKS):
        assert "/connect/" in authorize(server, one).headers["location"]
    refused = authorize(server, one).headers["location"]
    assert "error=temporarily_unavailable" in refused and waiting() == mcp_http.MAX_ASKS
    assert "/connect/" in authorize(server, two).headers["location"]  # ほかの接続元は止めない
