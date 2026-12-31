"""グループと、見られるデータの分離。制限を破ろうとする操作を、SQLiteと模擬のFirestoreの両方で試す。"""
import json
from datetime import timedelta

import pytest
from test_login import ADMIN, MEMBER, PASSWORD, admin, browser, db, later, login, make, register  # noqa: F401
from test_mcp import body as mcp_body, home, talk as mcp_talk  # noqa: F401

from app import accounts, auth, boards, groups, llm, main, marts, memory, semantic, store, warehouse

LEAD, OTHER = "lead@example.com", "other@example.com"
ORDERS = "select category as カテゴリ, sum(amount) as \"売上（円）\" from orders where status = 'completed' group by 1 order by 2 desc"
STOCK = "select category as カテゴリ, sum(sold_qty) as \"出荷数（点）\" from inventory group by 1 order by 2 desc"
SECRET = ("inventory", "stock_qty", "出荷数")  # 注文だけを見られる人に、出てはいけない言葉


class FakeAI(llm.BaseLLM):
    """渡されたものを全部覚え、決めた返事をする。"""
    models = ["m"]

    def __init__(self):
        self.sent, self.sql, self.extra, self.remember, self.marts, self.panels = [], ORDERS, [], [], [], [("売上", ORDERS)]

    def _ask(self, system, payload, schema, effort):
        self.sent.append(system + json.dumps(payload, ensure_ascii=False))
        blank = dict(conditions=["条件"], columns=[], chart="おまかせ", wide=False)
        if schema is llm.Plan:
            return llm.Plan(can_answer=True, message="集計します", conditions=["条件"], sql=self.sql, chart="おまかせ", remember=self.remember)
        if schema is llm.Exploration:
            return llm.Exploration(queries=[llm.Query(title="内訳", sql=s, columns=[]) for s in self.extra])
        if schema is llm.Answer:
            return llm.Answer(text="答えです", points=[], next="")
        if schema is llm.Review:
            return llm.Review(suspicious=False, issues=[])
        if schema is llm.Outline:
            return llm.Outline(ready=True, look_only=False, title="板", message="構成です", conditions=[], checked=[], choices=[], remember=self.remember,
                               items=[llm.OutlineItem(action="追加", title=t, form="棒", shows="見る") for t, _ in self.panels],
                               marts=[llm.OutlineMart(name=m.name, description="説明", reason="理由") for m in self.marts])
        return llm.BoardPlan(message="作りました", title="板", marts=self.marts, order=[],
                             changes=[llm.Change(action="追加", id=f"new{n}", title=t, sql=s, **blank) for n, (t, s) in enumerate(self.panels)])


@pytest.fixture
def ai(monkeypatch):
    fake = FakeAI()
    monkeypatch.setattr(main, "ai", fake)
    monkeypatch.setitem(main.app.state._state, "ai", fake)
    yield fake
    for name in list(warehouse.source.built):
        warehouse.source.drop_mart(name)


def post(client, path, body=None, code=200):
    r = client.post(path, json=body or {})
    assert r.status_code == code, r.text
    return r.json()


def group(admin, name, *tables, domains=()):
    key = next(g["id"] for g in post(admin, "/api/groups", {"name": name})["groups"] if g["name"] == name)
    post(admin, f"/api/groups/{key}", {"name": name, "tables": list(tables), "domains": list(domains)})
    return key


def tables(admin, key, name, *now):
    post(admin, f"/api/groups/{key}", {"name": name, "tables": list(now), "domains": []})


def join(by, key, email):
    client = browser()
    assert register(client, post(by, f"/api/groups/{key}/add", {"email": email})["link"]["token"]).status_code == 200
    return client


@pytest.fixture
def sales(admin):
    return group(admin, "営業", "orders")


@pytest.fixture
def member(admin, sales):
    return join(admin, sales, MEMBER)


@pytest.fixture
def lead(admin, sales):
    client = join(admin, sales, LEAD)
    post(admin, f"/api/groups/{sales}/lead", {"email": LEAD, "lead": True})
    return client


def answered(client, ai, sql=ORDERS):
    ai.sql = sql
    chat = post(client, "/api/chats", {"text": "教えて"})
    return post(client, f"/api/chats/{chat['id']}/confirm")


def built(client, ai, *panels):
    ai.panels = list(panels)
    board = post(client, "/api/boards", {"text": "見たい"})
    return post(client, f"/api/boards/{board['id']}/build")


def clean(value):
    return not any(word in json.dumps(value, ensure_ascii=False) for word in SECRET)


# --- 読む表の判定

@pytest.mark.parametrize("sql", [
    "select * from inventory", "select * from main.inventory", "select * from \"Inventory\"", "from inventory",
    "select (select max(stock_qty) from inventory) from orders", "select * from orders where store_id in (select store_id from inventory)",
    "select 1 from orders union all select stock_qty from inventory", "with a as (select * from inventory) select * from a",
    "select * from (with inventory as (select 1) select * from inventory), inventory", "with inventory as (select * from inventory) select * from inventory",
    "select * from orders o, lateral (select * from inventory i where i.store_id = o.store_id)", "select exists(from inventory) from orders",
    "select * from query('select * from inventory')", "select * from query_table('inventory')", "select * from duckdb_tables()", "select * from duckdb_columns",
    "select * from information_schema.columns", "select * from pg_catalog.pg_class", "select * from sqlite_master", "with duckdb_tables as (select 1) select * from duckdb_tables",
    "select * from (describe inventory)", "summarize inventory", "select * from (show tables)", "pivot inventory on category using sum(stock_qty)",
    "select * from read_csv('data/raw_inventory.csv')", "select * from 'data/raw_inventory.csv'", "select * from marts.mart_x", "select * from mart_x",
    "select * from orders; select * from inventory", "select * from no_such_table", "これはSQLではない", ""])
def test_読んでよいと確かめられないSQLは通さない(sql):
    who = groups.Access("x", {"orders"})
    assert not who.can(sql)
    with pytest.raises(warehouse.QueryError):
        who.run(sql)


@pytest.mark.parametrize("sql", [
    ORDERS, "select 1", "select * from ORDERS o", "with a as (select * from orders), b as (select * from a) select * from b join orders using (order_id)",
    "with recursive t as (select 1 as n union all select n + 1 from t where n < 3) select * from t, orders", "select * from generate_series(1, 3), orders",
    "select sum(amount) over (partition by category) from orders qualify row_number() over (order by amount) < 3"])
def test_見られる表だけのSQLは止めない(sql):
    assert groups.Access("x", {"orders"}).can(sql)


def test_マートは元の表を全部見られる人だけ():
    known = [{"name": "mart_both", "sql": "select * from orders, inventory"}, {"name": "mart_one", "sql": "select * from orders"},
             {"name": "mart_loop", "sql": "select * from mart_loop"}]
    can = lambda *names: [m["name"] for m in known if groups.Access("x", set(names), known=known).can(f"select * from {m['name']}")]
    assert can("orders") == ["mart_one"] and can("inventory") == [] and can("orders", "inventory") == ["mart_both", "mart_one"]


def test_BigQueryでも同じように調べる(monkeypatch):
    from app.warehouse.bq import BigQuerySource
    source = BigQuerySource.__new__(BigQuerySource)
    source.tables = lambda: [{"name": f"p.d.{n}", "columns": []} for n in ("orders", "inventory")]
    monkeypatch.setattr(warehouse, "source", source)
    who = groups.Access("x", {"p.d.orders"}, known=[{"name": "mart_i", "sql": "select * from `p.d.inventory`"}])
    assert who.can("with a as (select * from `p.d.orders`) select * from a cross join unnest([1, 2])") and who.can("select * from p.d.orders")
    for sql in ("select * from `p.d.inventory`", "select * from `p.d.inv*`", "select * from `p.d.INFORMATION_SCHEMA.TABLES`", "select * from inventory", "select * from mart_i",
                "select * from `p.d.orders` where 1 in (select 1 from p.d.inventory)", "select * from external_query('c', 'select 1')", "select * from p.d.f(1)",
                "with `p.d.inventory` as (select 1) select * from `p.d.inventory`", "delete from `p.d.orders` where true", "select 1; select 2", "select * from ("):
        assert not who.can(sql), sql


def test_関係する表を見られない人には定義を見せない():
    found = [{"name": "売上", "description": "amount の合計", "expression": "sum(amount)"}, {"name": "欠品", "description": "stock_qty が0の日", "expression": ""},
             {"name": "週", "description": "月曜から", "expression": ""}, {"name": "在庫表", "description": "inventoryを使う", "expression": ""}, {"name": "店", "description": "store_id ごと", "expression": ""}]
    found = [{**d, "tables": semantic.about(d)} for d in found]
    names = lambda *tables: [d["name"] for d in groups.Access("x", set(tables)).definitions(found)]
    assert names("orders") == ["売上"] and names("inventory") == ["欠品", "在庫表"] and names() == [] and names("orders", "inventory") == ["売上", "欠品", "在庫表"]
    assert len(groups.Access("x").definitions(found)) == 5  # どの表の話か分からないものは、管理者にだけ


def test_関係する表は管理者が選べて選ぶまで本人たちに出さない(db, admin, member, monkeypatch):
    db.put_setting(semantic.KEY, {"definitions": [{"name": "欠品", "description": "在庫がなくて売れなかった日"}], "proposals": [], "decisions": [], "summary": "", "analyzed_at": "", "analyzed": 0})
    shown = lambda: [d["name"] for d in member.get("/api/data").json()["definitions"]]
    assert shown() == [] and [d["tables"] for d in admin.get("/api/admin/semantic").json()["definitions"]] == [None]
    choose = lambda who, *names, code=200: post(who, "/api/admin/semantic/tables", {"name": "欠品", "tables": list(names)}, code)
    choose(member, "orders", code=403)
    choose(admin, "inventory")
    assert shown() == []
    choose(admin, "orders")
    assert shown() == ["欠品"] and "tables" not in member.get("/api/data").json()["definitions"][0]
    choose(admin)
    assert shown() == []
    post(admin, "/api/admin/semantic/tables", {"name": "ない", "tables": []}, 404)


# --- 質問

def test_AIにも画面にも見られる表だけを渡す(member, admin, ai):
    assert answered(member, ai)["status"] == "answered" and ai.sent and all("orders" in s and clean(s) for s in ai.sent)
    me, data = member.get("/api/me").json(), member.get("/api/data").json()
    assert me["tables"] == ["注文"] and me["starters"] == ["売上の推移と、その背景は？", "11月の家電の売上が落ちたのはなぜ？"]
    assert [t["name"] for t in data["tables"]] == ["orders"] and clean(data) and len(admin.get("/api/data").json()["tables"]) == 6


def test_AIが見られない表を読むSQLを書いても動かさない(db, member, ai):
    ai.sql = STOCK
    chat = post(member, "/api/chats", {"text": "在庫は？"})
    assert chat["status"] == "declined" and "見られるデータだけでは" in chat["message"] and chat["sql"] == ""
    ai.extra = [STOCK, ORDERS]
    done = answered(member, ai)
    assert [e["sql"] for e in done["extras"]] and all(e["sql"] == ORDERS for e in done["extras"]) and clean(done)


def test_保存済みのSQLを差し替えても集計しない(db, member, ai):
    chat = post(member, "/api/chats", {"text": "売上は？"})
    db.save({**db.get(chat["id"]), "sql": STOCK})
    post(member, f"/api/chats/{chat['id']}/confirm")
    seen = member.get(f"/api/chats/{chat['id']}").json()
    assert seen["status"] == "failed" and not seen["result"]  # 動かす直前にも、読む表を確かめ直す


def test_どのグループにもいない人には何も見せない(admin, member, sales, ai):
    chat, board = answered(member, ai), built(admin, ai, ("売上", ORDERS))
    post(admin, f"/api/boards/{board['id']}/share", {"everyone": "edit", "people": {}})
    assert member.get(f"/api/boards/{board['id']}").status_code == 200
    post(admin, f"/api/groups/{sales}/drop", {"email": MEMBER})
    me = member.get("/api/me").json()
    assert me["tables"] == me["starters"] == [] and "見られるデータがまだありません" in me["nothing"]
    assert member.get("/api/data").json()["tables"] == member.get("/api/data").json()["definitions"] == [] == member.get("/api/boards").json()
    assert member.get(f"/api/boards/{board['id']}").status_code == 404 and member.get(f"/api/chats/{chat['id']}").json()["status"] == "hidden"
    calls = len(ai.sent)
    post(member, "/api/chats", {"text": "売上は？"}, 403), post(member, "/api/boards", {"text": "売上"}, 403)
    assert len(ai.sent) == calls


def test_権限を外すと過去の回答も見えず続きもできない(admin, member, sales, ai):
    tables(admin, sales, "営業", "orders", "inventory")
    ai.extra = [STOCK]
    chat, waiting = answered(member, ai), post(member, "/api/chats", {"text": "もう1つ"})
    assert chat["extras"] and not clean(chat)
    ai.sql = STOCK
    stuck = post(member, "/api/chats", {"text": "在庫"})
    tables(admin, sales, "営業", "orders")
    hidden = member.get(f"/api/chats/{chat['id']}").json()  # 追加の集計だけが在庫を読んでいても隠す
    assert set(hidden) == {"id", "question", "created_at", "status", "message"} and hidden["status"] == "hidden"
    post(member, f"/api/chats/{chat['id']}/rating", {"rating": "良い"}, 403)
    for action in ("confirm", "revise"):  # 注文だけの質問も、AIが在庫の説明を見て書いた条件なので進めない
        for asked in (stuck, waiting):
            post(member, f"/api/chats/{asked['id']}/{action}", {"text": "x"}, 403)
    tables(admin, sales, "営業", "orders", "inventory")
    assert member.get(f"/api/chats/{chat['id']}").json()["result"]["rows"]
    assert post(member, f"/api/chats/{waiting['id']}/confirm")["status"] == "answered"


def test_集計の途中で外されたら続きを読ませない(admin, member, sales, ai, monkeypatch):
    chat, run = post(member, "/api/chats", {"text": "売上は？"}), groups.run_only

    def leave(*args, **more):
        found = run(*args, **more)
        post(admin, f"/api/groups/{sales}/drop", {"email": MEMBER})
        monkeypatch.setattr(groups, "run_only", run)
        return found
    monkeypatch.setattr(groups, "run_only", leave)
    assert post(member, f"/api/chats/{chat['id']}/confirm")["status"] == "hidden"


def test_メモリも元の表を見られなくなれば出さない(db, admin, member, sales, ai):
    tables(admin, sales, "営業", "orders", "inventory")
    ai.remember = [llm.Remember(text="在庫が多いのは家電", replaces="")]
    ai.sql = STOCK
    post(member, "/api/chats", {"text": "在庫"})
    post(member, "/api/memory", {"text": "家電の担当"})
    assert [m["text"] for m in member.get("/api/memory").json()] == ["在庫が多いのは家電", "家電の担当"]
    tables(admin, sales, "営業", "orders")
    left = member.get("/api/memory").json()
    assert [m["text"] for m in left] == ["家電の担当"] and "tables" not in left[0]
    hidden = memory.load(db, auth.identity(db, MEMBER))[0]["id"]
    post(member, "/api/memory", {"id": hidden, "text": "x"}, 404)
    ai.sent.clear(), ai.remember.clear()
    answered(member, ai)
    assert not any("在庫が多い" in s for s in ai.sent)


# --- ダッシュボード

@pytest.fixture
def mixed(admin, ai):
    """管理者が作った、注文と在庫の両方を使うダッシュボード。全員が編集できる共有。"""
    board = built(admin, ai, ("売上", ORDERS), ("出荷数", STOCK))
    post(admin, f"/api/boards/{board['id']}/share", {"everyone": "edit", "people": {}})
    return board


def test_共有されても見られない部品は場所だけを返す(db, admin, member, mixed, ai):
    seen = member.get(f"/api/boards/{mixed['id']}").json()
    assert seen["role"] == "view" and [p.get("hidden", False) for p in seen["panels"]] == [False, True] and set(seen["panels"][1]) == {"id", "hidden", "span", "wide"}
    assert clean(seen) and not {"talk", "pending", "share"} & set(seen)
    db.change_board(mixed["id"], lambda b: b.update(problems=["「出荷数」を集計できませんでした"]))
    assert member.get(f"/api/boards/{mixed['id']}").json()["problems"] == ["一部のデータを更新できませんでした"]
    assert member.get("/api/boards").json()[0]["editable"] is False
    hidden = mixed["panels"][1]["id"]
    chat = answered(member, ai)
    for action, body in (("talk", {"text": "在庫も"}), ("build", {}), ("undo", {}), ("cancel", {}), ("refresh", {}), ("look", {"id": hidden, "chart": "棒"}),
                         ("layout", {"panels": [], "removed": [hidden]}), ("schedule", {"every": "day", "hour": 7}), ("share", {"everyone": "edit", "people": {}})):
        post(member, f"/api/boards/{mixed['id']}/{action}", body, 403)
    post(member, "/api/pins", {"chat_id": chat["id"], "board_id": mixed["id"]}, 403)
    assert len(db.get_board(mixed["id"])["panels"]) == 2


def test_見られる部品が1つもなければダッシュボードも見せない(admin, member, ai):
    board = built(admin, ai, ("出荷数", STOCK))
    post(admin, f"/api/boards/{board['id']}/share", {"everyone": "view", "people": {MEMBER: "edit"}, "sure": True})
    assert member.get(f"/api/boards/{board['id']}").status_code == 404 and member.get("/api/boards").json() == []


def test_編集できる人にもほかの人の会話は見えていた表が同じときだけ(admin, member, ai):
    board = built(admin, ai, ("売上", ORDERS))
    post(admin, f"/api/boards/{board['id']}/share", {"everyone": "edit", "people": {}})
    post(admin, f"/api/boards/{board['id']}/talk", {"text": "在庫も足したい inventory"})
    seen = member.get(f"/api/boards/{board['id']}").json()
    assert seen["editable"] and seen["talk"] == [] and seen["unseen"] == 3 and seen["pending"] is None and clean(seen)
    post(member, f"/api/boards/{board['id']}/build", code=409)  # 見えない構成案は進められない
    ai.sent.clear()
    mine = post(member, f"/api/boards/{board['id']}/talk", {"text": "カテゴリ別も"})
    assert [t["by"] for t in mine["talk"]] == [MEMBER] and mine["pending"] and all(map(clean, ai.sent))
    assert len(admin.get(f"/api/boards/{board['id']}").json()["talk"]) == 4


def test_AIが見られない表の部品やマートを作ろうとしても入れない(db, member, ai):
    ai.marts = [llm.NewMart(name="mart_stock", description="1行は区分", grain=["カテゴリ"], sql=STOCK)]
    ai.panels = [("在庫", "select * from mart_stock"), ("在庫2", STOCK), ("売上", ORDERS)]
    board = post(member, "/api/boards", {"text": "見たい"})
    done = post(member, f"/api/boards/{board['id']}/build")
    assert [p["title"] for p in done["panels"]] == ["売上"] and marts.load(db) == [] and not warehouse.source.built


def test_見られないマートはAIにも教えず使わせない(db, admin, member, ai):
    ai.marts = [llm.NewMart(name="mart_hidden", description="1行は区分", grain=["カテゴリ"], sql=STOCK)]
    board = built(admin, ai, ("出荷数", "select * from mart_hidden"))
    assert board["panels"][0]["result"]["rows"] and [m["name"] for m in marts.load(db)] == ["mart_hidden"]
    ai.marts, ai.panels = [], [("盗み見", "select * from mart_hidden"), ("売上", ORDERS)]
    ai.sent.clear()
    mine = post(member, "/api/boards", {"text": "見たい"})
    assert not any("mart_hidden" in s for s in ai.sent)
    assert [p["title"] for p in post(member, f"/api/boards/{mine['id']}/build")["panels"]] == ["売上"]


def test_マートを使う部品を作った本人がすぐ見られる(member, ai):
    ai.marts = [llm.NewMart(name="mart_sales", description="1行は区分", grain=["カテゴリ"], sql=ORDERS.split(" order by")[0])]
    assert built(member, ai, ("売上", "select * from mart_sales"))["panels"][0]["result"]["rows"]


def test_作った本人も権限が外れた部品は見えず消すことはできる(admin, member, sales, ai):
    tables(admin, sales, "営業", "orders", "inventory")
    board = built(member, ai, ("売上", ORDERS), ("出荷数", STOCK))
    tables(admin, sales, "営業", "orders")
    seen = member.get(f"/api/boards/{board['id']}").json()
    assert seen["role"] == "owner" and not seen["editable"] and clean(seen) and "talk" not in seen
    post(member, f"/api/boards/{board['id']}/undo", code=403)
    assert clean(post(member, f"/api/boards/{board['id']}/share", {"everyone": "", "people": {}}))
    post(member, f"/api/boards/{board['id']}/delete")


def test_定期更新は全員分を集計し見せるときに隠す(db, admin, member, mixed):
    post(admin, f"/api/boards/{mixed['id']}/schedule", {"every": "day", "hour": 7})
    db.change_board(mixed["id"], lambda b: b.update(next_at="2026-01-01T00:00:00+00:00", data={}))
    assert boards.run_due(db) == 1 and all(d["result"]["rows"] for d in db.get_board(mixed["id"])["data"].values())
    assert clean(member.get(f"/api/boards/{mixed['id']}").json())


# --- グループへの共有

def test_グループに共有し外れた人はすぐ見られない(db, admin, member, sales, ai):
    board = built(admin, ai, ("売上", ORDERS))
    path = f"/api/boards/{board['id']}"
    assert member.get(path).status_code == 404
    post(admin, path + "/share", {"everyone": "", "people": {}, "groups": {sales: "view"}})
    assert member.get(path).json()["role"] == "view" and [b["id"] for b in member.get("/api/boards").json()] == [board["id"]]
    stock = group(admin, "物流", "orders", "inventory")
    other = join(admin, stock, OTHER)
    assert other.get(path).status_code == 404
    post(admin, f"/api/groups/{sales}/drop", {"email": MEMBER})
    assert member.get(path).status_code == 404
    db.change_board(board["id"], lambda b: b["share"].pop("groups"))  # グループができる前に作ったもの
    assert admin.get(path).json()["share"]["groups"] == {} and other.get(path).status_code == 404


def test_共有できるグループは役割で決まる(admin, member, lead, sales, ai):
    stock = group(admin, "物流", "orders")
    mine = built(member, ai, ("売上", ORDERS))
    path = f"/api/boards/{mine['id']}"
    assert [g["name"] for g in mine["groups"]] == ["営業"]
    post(member, path + "/share", {"everyone": "", "people": {}, "groups": {stock: "view"}}, 403)
    post(member, path + "/share", {"everyone": "", "people": {LEAD: "view"}})
    post(lead, path + "/share-group", {"group": sales, "level": "view"}, 403)  # 見るだけの人は広げられない
    post(member, path + "/share", {"everyone": "", "people": {LEAD: "edit"}})
    assert [g["name"] for g in lead.get(path).json()["groups"]] == ["営業"]
    post(lead, path + "/share-group", {"group": stock, "level": "view"}, 403)
    post(member, path + "/share-group", {"group": sales, "level": "view"}, 403)
    assert post(lead, path + "/share-group", {"group": sales, "level": "view"})["share"]["groups"] == {sales: "view"}
    assert member.get(path).json()["share"]["people"] == {LEAD: "edit"}
    assert post(lead, path + "/share-group", {"group": sales, "level": ""})["share"]["groups"] == {}


# --- グループの管理

def test_メンバーと責任者はほかのことをできない(admin, member, lead, sales):
    stock = group(admin, "物流", "inventory")
    assert member.get("/api/groups").status_code == 403 and [g["name"] for g in lead.get("/api/groups").json()["groups"]] == ["営業"]
    assert lead.get("/api/groups").json()["tables"] == [] and lead.get("/admin").status_code == 403 and lead.get("/group").status_code == 200
    settings = {"name": "営業", "tables": ["orders", "inventory"], "domains": []}
    for client in (member, lead):
        post(client, "/api/groups", {"name": "新しい"}, 400)
        for action, body in (("", settings), ("/delete", {}), ("/lead", {"email": MEMBER, "lead": True})):
            post(client, f"/api/groups/{sales}{action}", body, 400)
        for action in ("add", "drop"):
            post(client, f"/api/groups/{stock}/{action}", {"email": MEMBER}, 400)
        assert make(client, "invite", "x@example.com").status_code == make(client, "reset").status_code == make(client, "delete").status_code == 403
    post(member, f"/api/groups/{sales}/add", {"email": "x@example.com"}, 400)
    post(member, f"/api/groups/{sales}/drop", {"email": LEAD}, 400)
    post(lead, f"/api/groups/{sales}/drop", {"email": LEAD}, 400)  # 責任者を外すのは管理者だけ
    assert [m["email"] for m in post(lead, f"/api/groups/{sales}/drop", {"email": MEMBER})["groups"][0]["members"]] == [LEAD]
    assert member.get("/api/me").json()["tables"] == []


def test_責任者の招待は利用者としてだけ自分のグループに入る(db, admin, lead, sales):
    client = join(lead, sales, "new@example.com")
    me = client.get("/api/me").json()
    assert (me["admin"], me["lead"], me["tables"]) == (False, False, ["注文"])
    for kind, role in (("invite", "admin"), ("invite", ""), ("reset", "member")):
        with pytest.raises(accounts.Refused):
            accounts.issue(db, LEAD, kind, "x@example.com" if kind == "invite" else MEMBER, role, sales)
    with pytest.raises(accounts.Refused):
        accounts.issue(db, LEAD, "invite", "x@example.com", "member")


def test_登録済みの人はリンクなしで入り2つのグループの表を合わせて見られる(admin, member, sales):
    stock = group(admin, "物流", "inventory")
    assert "link" not in post(admin, f"/api/groups/{stock}/add", {"email": MEMBER.upper()})
    assert member.get("/api/me").json()["tables"] == ["注文", "在庫の日次の記録"]
    post(admin, f"/api/groups/{stock}/add", {"email": MEMBER}, 400)


def test_招待できるドメインを責任者だけに効かせる(admin, lead, sales):
    post(admin, f"/api/groups/{sales}", {"name": "営業", "tables": ["orders"], "domains": ["@Example.co.jp "]})
    for email in ("x@example.com", "x@example.co.jp.evil.com", "x@evil-example.co.jp"):
        post(lead, f"/api/groups/{sales}/add", {"email": email}, 400)
    assert post(lead, f"/api/groups/{sales}/add", {"email": "x@example.co.jp"})["link"] and post(admin, f"/api/groups/{sales}/add", {"email": "y@example.com"})["link"]
    post(admin, f"/api/groups/{sales}", {"name": "営業", "tables": [], "domains": ["*"]}, 400)


def test_役割を失った人の招待は使えない(admin, lead, sales):
    token = post(lead, f"/api/groups/{sales}/add", {"email": "x@example.com"})["link"]["token"]
    post(admin, f"/api/groups/{sales}/lead", {"email": LEAD, "lead": False})
    assert register(browser(), token).status_code == 400
    post(admin, f"/api/groups/{sales}/lead", {"email": LEAD, "lead": True})
    post(admin, f"/api/groups/{sales}/delete")
    assert register(browser(), token).status_code == 400


def test_責任者は管理者の招待を取り消せない(admin, lead, sales, monkeypatch):
    token = make(admin, "invite", "boss@example.com", role="admin").json()["token"]
    post(lead, f"/api/groups/{sales}/add", {"email": "boss@example.com"}, 400)
    boss = browser()
    assert register(boss, token).status_code == 200 and boss.get("/api/me").json()["admin"] is True


def test_削除した人はグループにも残らず入り直しても戻らない(admin, member, sales):
    assert make(admin, "delete").status_code == 200
    assert admin.get("/api/groups").json()["groups"][0]["members"] == []
    again = browser()
    register(again, make(admin, "invite").json()["token"])
    assert again.get("/api/me").json()["tables"] == []


def test_誰が何をしたかを残し責任者には自分のグループの分だけ見せる(admin, lead, sales):
    group(admin, "物流", "inventory")
    join(lead, sales, "new@example.com")
    post(lead, f"/api/groups/{sales}/drop", {"email": "new@example.com"})
    seen = [(e["by"], e["what"], e["who"]) for e in lead.get("/api/groups").json()["log"]]
    assert seen[:3] == [(LEAD, "外した", "new@example.com"), (LEAD, "招待した人が登録", "new@example.com"), (LEAD, "招待", "new@example.com")]
    assert {e["name"] for e in lead.get("/api/groups").json()["log"]} == {"営業"}
    assert "物流" in {e["name"] for e in admin.get("/api/groups").json()["log"]}


@pytest.mark.parametrize("name", ["", "  ", "営業"])
def test_名前のないグループと同じ名前のグループは作れない(admin, sales, name):
    assert admin.post("/api/groups", json={"name": name}).status_code in (400, 422)
    post(admin, f"/api/groups/{sales}", {"name": "営業", "tables": ["secret"], "domains": []}, 400)


def test_IAPでも表を分けられる(db, monkeypatch):
    monkeypatch.setattr(auth, "MODE", "iap")
    key = groups.create(db, ADMIN, "営業")
    groups.update(db, ADMIN, key, "営業", ["orders"], [])
    assert groups.access(db, MEMBER).names == set() and not groups.access(db, ADMIN).limited
    assert groups.add(db, ADMIN, key, MEMBER) == {} and groups.access(db, MEMBER).names == {"orders"}
    with pytest.raises(accounts.Refused):
        groups.add(db, MEMBER, key, OTHER)


# --- MCP

def test_グループで分けた保存先ではMCPを動かさない(home):
    found = store.SQLiteStore(str(home / "history.db"))
    found.atomic(lambda tx: tx.put("group", "x", {"name": "営業"}))
    found.con.close()
    query = {"question": "売上は？", "conditions": ["全部"], "sql": ORDERS}
    _, answers = mcp_talk(home, ("describe_data", {}), ("run_query", query))
    assert all(a.is_error and "グループ" in a.content[0].text for a in answers)
