"""見られない表やマートを、別の書き方や関数で読もうとする操作を止める。"""
import json
from types import SimpleNamespace

import pytest
from test_groups import (ADMIN, LEAD, MEMBER, ORDERS, STOCK, admin, ai, answered, browser, built, clean, db, group, home, join, lead,  # noqa: F401
                         make, member, post, register, sales, tables)

from app import boards, groups, llm, marts, warehouse

HIDDEN = [{"name": "mart_hidden", "sql": STOCK, "description": "", "grain": []}]
SHADOWED = [
    'with "demo.main.inventory" as (select 1) select category, sum(stock_qty) from demo.main.inventory group by 1',
    'with "demo.inventory" as (select 1) select * from demo.inventory',
    'with "memory.main.inventory" as (select 1) select * from memory.main.inventory',
    'with "system.information_schema.tables" as (select 1) select table_name from system.information_schema.tables',
    'with "information_schema.tables" as (select 1) select table_name from information_schema.tables',
    'with "marts.mart_hidden" as (select 1) select * from marts.mart_hidden',
    'with "main.mart_hidden" as (select 1) select * from main.mart_hidden']
FUNCTIONS = [
    "select json_serialize_plan('select max(stock_qty) from inventory', optimize:=true)", "select json_execute_serialized_sql('{}')",
    "select current_query()", "select current_setting('temp_directory')", "select pg_get_viewdef(1)", "select write_log('x')", "select getvariable('x')",
    "select category, main.current_setting('threads') from orders", "select sum(amount) filter (where current_setting('threads') = '1') from orders",
    "select max(current_query()) over () from orders", "select nextval('x')", "select txid_current()", "select version()", "select getenv('PATH')"]


@pytest.mark.parametrize("sql", SHADOWED + FUNCTIONS)
def test_名前のかぶせと値の漏れる関数を通さない(sql):
    who = groups.Access("x", {"orders"}, known=HIDDEN)
    assert not who.can(sql)
    with pytest.raises(warehouse.QueryError):
        who.run(sql, [])


@pytest.mark.parametrize("sql", ["select * from `p.d.inventory`", "select * from p.d.inventory", "select * from p.d.INFORMATION_SCHEMA.TABLES", "select * from `p.d.mart_x`"])
def test_BigQueryでも名前のかぶせを通さない(monkeypatch, sql):
    from app.warehouse.bq import BigQuerySource
    source = BigQuerySource.__new__(BigQuerySource)
    source.tables, source.allowed, source.can_build, source.mart_dataset = lambda: [{"name": "p.d.orders", "columns": []}, {"name": "p.d.inventory", "columns": []}], ["p.d.orders"], False, ""
    monkeypatch.setattr(warehouse, "source", source)
    name = sql.split("from ")[1].strip("`")
    tricky = f"with `{name}` as (select 1) {sql}"
    assert not groups.Access("x", {"p.d.orders"}).can(tricky)
    with pytest.raises(warehouse.QueryError):
        source._inspect(tricky)


def test_同じメールで入り直した別人に前の人のものを見せない(db, admin, member, sales, ai):
    chat, board = answered(member, ai), built(member, ai, ("売上", ORDERS))
    shared = built(admin, ai, ("売上", ORDERS))
    post(admin, f"/api/boards/{shared['id']}/share", {"everyone": "", "people": {MEMBER: "edit"}})
    post(member, "/api/memory", {"text": "前の人のこと"})
    assert member.get(f"/api/boards/{shared['id']}").json()["role"] == "edit"
    assert make(admin, "delete").status_code == 200
    again = join(admin, sales, MEMBER)
    assert again.get("/api/chats").json() == again.get("/api/boards").json() == again.get("/api/memory").json() == []
    assert again.get(f"/api/chats/{chat['id']}").status_code == 404
    for found in (board, shared):
        assert again.get(f"/api/boards/{found['id']}").status_code == 404
    assert admin.get(f"/api/boards/{shared['id']}").json()["share"]["people"] == {}


def test_ドメイン制限の前に責任者が出した招待も登録時に確かめる(admin, lead, sales):
    link = lambda by, email: post(by, f"/api/groups/{sales}/add", {"email": email})["link"]["token"]
    old, fine, by_admin = link(lead, "x@example.com"), link(lead, "y@ok.example"), link(admin, "z@example.com")
    post(admin, f"/api/groups/{sales}", {"name": "営業", "tables": ["orders"], "domains": ["ok.example"]})
    assert [register(browser(), t).status_code for t in (old, fine, by_admin)] == [400, 200, 200]


def test_過去の回答は当時AIに見えていた表を全部見られるときだけ出す(admin, member, sales, ai):
    tables(admin, sales, "営業", "orders", "inventory")
    ai._ask, real = lambda system, payload, schema, effort: llm.Answer(text="家電は出荷数が多い", points=[], next="") if schema is llm.Answer else real(system, payload, schema, effort), ai._ask
    chat = answered(member, ai)
    assert "出荷数" in chat["answer"]
    tables(admin, sales, "営業", "orders")
    assert member.get(f"/api/chats/{chat['id']}").json()["status"] == "hidden"


@pytest.mark.parametrize("path", ["/login", "/", "/api/me", "/assets/common.js", "/nothing"])
def test_ほかのサイトの枠の中に出させない(admin, path):
    headers = admin.get(path).headers
    assert headers["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in headers["content-security-policy"]


# --- 検査がだまされても読めないこと

@pytest.fixture
def fooled(monkeypatch):
    """検査が、どのSQLも「注文だけを読む」と答えてしまう状態。"""
    monkeypatch.setattr(groups, "needs", lambda *a, **k: (frozenset({"orders"}), frozenset()))


@pytest.mark.parametrize("sql", [*SHADOWED, "select max(stock_qty) from inventory", "select * from demo.main.inventory", "select * from marts.mart_hidden", "select * from src.inventory",
                                 "select * from read_text('C:/Windows/win.ini')", "select * from 'data/raw_inventory.csv'", "select * from query('select * from inventory')"])
def test_検査がだまされてもほかの表は読めない(fooled, sql):
    warehouse.source.build_mart("mart_hidden", STOCK)
    try:
        with pytest.raises(warehouse.QueryError):
            found = groups.Access("x", {"orders"}, known=HIDDEN).run(sql, [])
            if "tables" in sql:  # 管理用の一覧は開けても、名前が出るのは見てよい表だけ
                assert "inventory" not in str(found) and "mart_hidden" not in str(found)
                raise warehouse.QueryError
        if "tables" not in sql:
            with pytest.raises(warehouse.QueryError):
                groups.compute(sql, HIDDEN)
    finally:
        warehouse.source.drop_mart("mart_hidden")


def test_検査がだまされてもDBの中の別の読み方で値が出ない(fooled):
    who = groups.Access("x", {"orders"})
    plan = str(who.run("select json_serialize_plan('select max(stock_qty) from inventory', optimize:=true)")["rows"])
    assert '"error":true' in plan and "stock_qty" not in plan
    assert "inventory" not in str(who.run("select * from duckdb_tables()")["rows"]) and "inventory" not in str(who.run("select * from duckdb_columns()")["rows"])


def test_隔離した場所では設定も外部ファイルも開けられない():
    con = warehouse.source.scope(frozenset({"orders"})).con
    for sql in ("set enable_external_access=true", "set lock_configuration=false", "attach 'x.db'", "install httpfs", "load httpfs", "copy orders to 'x.csv'", "import database 'x'"):
        with pytest.raises(Exception):
            con.cursor().execute(sql)


def test_全体の集計も検査で見つけた表だけで行い読めた表を残す(db, admin, ai):
    board = built(admin, ai, ("売上", ORDERS), ("設定", "select current_setting('threads') as x, count(*) as n from inventory"))
    data = list(db.get_board(board["id"])["data"].values())
    assert [d["tables"] for d in data] == [["orders"], None]  # 確かめられないSQLは、管理者だけに見せる


def test_隔離した場所のマートは中身が変われば作り直す():
    who = lambda n: groups.Access("x", {"orders"}, known=[{"name": "mart_v", "sql": f"select {n} as n from orders limit 1"}])
    assert [who(n).run("select n from mart_v", [])["rows"] for n in (1, 2)] == [[[1]], [[2]]]


# --- BigQuery（模擬）

@pytest.fixture
def bq(monkeypatch):
    from test_bigquery import FakeClient

    from app.warehouse.bq import BigQuerySource
    monkeypatch.setenv("BIGQUERY_TABLES", "p.shop.*")
    monkeypatch.setenv("BIGQUERY_MART_DATASET", "p.marts")
    found = BigQuerySource(FakeClient())
    found.main_table = "p.shop.orders"
    monkeypatch.setattr(warehouse, "source", found)
    found.tables()
    return found


SALES = "select sum(amount) as n from `p.shop.orders`"


def test_BigQueryが読むと答えた表が検査と違えば止める(bq):
    who = groups.Access("x", {"p.shop.orders"})
    assert who.run(SALES)["rows"]
    bq.client.referenced = ["p.shop.orders", "p.shop.inventory"]
    for run in (lambda: who.run(SALES), lambda: groups.compute(SALES, [])):
        with pytest.raises(warehouse.QueryError, match="許可されていない"):
            run()
    bq.client.referenced = [f"p.shop.orders{n}" for n in range(50)]
    with pytest.raises(warehouse.QueryError):
        who.run(SALES)


def test_BigQueryの中身の分からない関数とジョブの情報を止める(bq):
    who = groups.Access("x", {"p.shop.orders"})
    for sql in ("select session_user()", "select @@project_id", "select keys.new_keyset('x')", "select some_new_function(1)", "select current_user()"):
        assert not who.can(sql), sql
    assert who.can("select countif(amount > 1), safe_divide(1, 2), format_date('%Y-%m', ordered_at) from `p.shop.orders` group by 3")


def tables_of(*names):
    return [{"projectId": "p", "datasetId": "shop", "tableId": n} for n in names]


def test_BigQueryの答えが空や不明なら定数だけのSQLのほかは止める(bq):
    everyone = groups.Access("x")  # 管理者でも、確かめられないSQLは動かさない
    who = groups.Access("x", {"p.shop.orders"})
    bq.client.referenced = []
    bq.client.sent.clear()
    for run in (lambda: who.run(SALES), lambda: everyone.run(SALES), lambda: groups.compute(SALES, []), lambda: warehouse.run(SALES),
                lambda: bq.build_mart("mart_x", SALES)):
        with pytest.raises(warehouse.QueryError, match="確かめられない"):
            run()
    assert all(config.dry_run for _, config in bq.client.sent)
    assert who.read("select 1 as one") == ({"columns": ["one"], "rows": [[1]], "truncated": False}, [])
    bq.client.referenced = ["p.shop.orders"]  # 書いていない表を読むと答えたとき
    with pytest.raises(warehouse.QueryError):
        everyone.run("select 1 as one")


def test_BigQueryへ実行するのは確かめたのと同じ文字列(bq):
    who = groups.Access("x", {"p.shop.orders"}, known=[{"name": "mart_s", "sql": SALES, "tables": ["p.shop.orders"]}])
    bq.client.sent.clear()
    who.run("select sum(amount) as n from `p.shop.orders` where status = 'completed'")
    (tried, a), (ran, b) = bq.client.sent
    assert a.dry_run and not b.dry_run and tried == ran


def test_ビューは元の表も見られる人だけが読める(bq):
    bq.views = frozenset({"p.shop.sales"})
    sql, base = "select * from `p.shop.sales`", {"p.shop.sales", "p.shop.orders"}
    bq.client.referenced, bq.client.more = ["p.shop.orders"], {"referencedLogicalViews": tables_of("sales")}
    assert groups.Access("x", base).read(sql)[1] == sorted(base)
    assert groups.Access("x").read(sql)[1] == sorted(base)  # 記録にも元の表が残る
    with pytest.raises(warehouse.QueryError):
        groups.Access("x", {"p.shop.sales"}).run(sql)
    bq.client.referenced = ["p.other.secret"]  # ツールで使わない表を読むビュー
    with pytest.raises(warehouse.QueryError):
        groups.Access("x").run(sql)
    bq.client.referenced, bq.client.more = ["p.shop.sales"], {}  # 元の表を答えないとき
    with pytest.raises(warehouse.QueryError, match="確かめられない"):
        groups.Access("x").run(sql)


@pytest.mark.parametrize("more", [{"referencedRoutines": [{"routineId": "f"}]}, {"referencedPropertyGraphs": [{}]}])
def test_BigQueryが関数やグラフを読むと答えたら止める(bq, more):
    bq.client.more = more
    with pytest.raises(warehouse.QueryError):
        groups.Access("x").run(SALES)


@pytest.mark.parametrize("sql", [
    "select * from `p.shop.order*`", "select * from `p.shop.*`", "select * from `p.shop.INFORMATION_SCHEMA.TABLES`", "select * from p.shop.INFORMATION_SCHEMA.COLUMNS",
    "select * from `p.region-us.INFORMATION_SCHEMA.JOBS`", "select * from `p.shop.__TABLES__`", "select * from `p.shop.orders$20260101`", "select * from `p.shop.orders@-3600`",
    "select * from external_query('p.us.c', 'select 1')", "select * from `p.shop.f`(1)", "select * from p.shop.f(1)", "select * from appends(table `p.shop.orders`, null, null)",
    "select `p.shop.f`(1)", "select p.shop.f(amount) from `p.shop.orders`"])
def test_一覧にどう出るか公式文書で確かめられないものは管理者でも送らない(bq, sql):
    bq.client.sent.clear()
    for run in (groups.Access("x").run, warehouse.run, lambda s: groups.compute(s, []), lambda s: bq.build_mart("mart_x", s)):
        with pytest.raises(warehouse.QueryError):
            run(sql)
    assert bq.client.sent == []


def test_BigQueryのマートは元の表の記録で判定し記録がなければ止める(bq):
    top = "select n from mart_s"
    mart = {"name": "mart_s", "sql": SALES, "tables": ["p.shop.orders", "p.shop.inventory"]}  # 作ったときに確かめた表
    sent = lambda who: who.run(top, [])
    with pytest.raises(warehouse.QueryError):
        sent(groups.Access("x", {"p.shop.orders"}, known=[mart]))
    with pytest.raises(warehouse.QueryError, match="確かめていないマート"):
        sent(groups.Access("x", known=[{"name": "mart_s", "sql": SALES}]))
    assert groups.Access("x", {"p.shop.orders"}).marts([mart, {**mart, "tables": ["p.shop.orders"]}, {"name": "mart_o", "sql": SALES}]) == [{**mart, "tables": ["p.shop.orders"]}]


# --- 見せるかどうかは、確かめた記録で決める

def test_表示はSQLを読み直さず記録で決める(db, admin, member, sales, ai, monkeypatch):
    chat, board = answered(member, ai), built(admin, ai, ("売上", ORDERS), ("売上2", ORDERS))
    path = f"/api/boards/{board['id']}"
    post(admin, path + "/share", {"everyone": "view", "people": {}})
    assert db.get(chat["id"])["tables"] == ["orders"]
    first = board["panels"][0]["id"]
    db.change_board(board["id"], lambda b: b["data"][first].update(tables=["inventory", "orders"]))
    db.save({**db.get(chat["id"]), "tables": ["inventory", "orders"]})
    shown = member.get(path).json()["panels"]
    assert [bool(p.get("hidden")) for p in shown] == [True, False]
    assert member.get(f"/api/chats/{chat['id']}").json()["status"] == "hidden"


def test_記録のない古いものは確かめ直すまで隠す(db, admin, member, sales, ai):
    chat, board = answered(member, ai), built(admin, ai, ("売上", ORDERS), ("出荷数", STOCK))
    post(admin, f"/api/boards/{board['id']}/share", {"everyone": "view", "people": {}})
    db.save({k: v for k, v in db.get(chat["id"]).items() if k != "tables"})

    def forget(b):
        for d in b["data"].values():
            d.pop("tables")
    db.change_board(board["id"], forget)
    assert member.get("/api/boards").json() == [] and member.get(f"/api/chats/{chat['id']}").json()["status"] == "hidden"
    shown = member.get(f"/api/boards/{board['id']}").json()["panels"]  # 共有された人が開くと、確かめ直す
    assert [bool(p.get("hidden")) for p in shown] == [False, True]
    assert [d["tables"] for d in db.get_board(board["id"])["data"].values()] == [["orders"], ["inventory"]] and len(member.get("/api/boards").json()) == 1


def test_マートの記録がなければ作り直して確かめる(db, admin, ai):
    warehouse.source.build_mart("mart_old", STOCK)
    db.put_setting(marts.KEY, {"marts": [{"name": "mart_old", "description": "", "grain": [], "sql": STOCK, "owner": ADMIN, "created_at": "", "built_at": "9999", "rows": 1, "error": ""}]})
    try:
        found = boards.compute(db, [{"id": "a", "sql": "select * from mart_old"}], {})
        assert found["a"]["tables"] == ["inventory"] == marts.load(db)[0]["tables"]
    finally:
        marts.remove(db, ["mart_old"])


# --- 利用者のID、共有

def test_IDのない前からの利用者はデータを移さずに使え別人には渡らない(db, admin, sales, member, ai):
    db.atomic(lambda tx: tx.put("user", MEMBER, {k: v for k, v in tx.get("user", MEMBER).items() if k != "id"}))
    chat, board = answered(member, ai), built(member, ai, ("売上", ORDERS))
    assert db.get(chat["id"])["user"] == db.get_board(board["id"])["owner"] == MEMBER
    token = make(admin, "reset").json()["token"]
    again = browser()
    register(again, token)
    assert [c["id"] for c in again.get("/api/chats").json()] == [chat["id"]]  # 再設定しただけの本人には残る
    make(admin, "delete")
    other = join(admin, sales, MEMBER)
    assert other.get("/api/chats").json() == other.get("/api/boards").json() == []


def test_まだいない人には共有できず画面にはIDを出さない(db, admin, member, ai):
    board = built(admin, ai, ("売上", ORDERS))
    path = f"/api/boards/{board['id']}"
    post(admin, path + "/share", {"everyone": "", "people": {"later@example.com": "edit"}, "sure": True}, 400)
    post(admin, path + "/share", {"everyone": "", "people": {MEMBER: "edit"}})
    post(member, path + "/talk", {"text": "x"})
    seen = admin.get(path).json()
    assert seen["share"]["people"] == {MEMBER: "edit"} and seen["owner"] == ADMIN and [t["by"] for t in seen["talk"]] == [ADMIN, ADMIN, MEMBER]
    ids = [u["id"] for _, u in db.atomic(lambda tx: tx.find("user"))]
    shown = json.dumps([seen, admin.get("/api/admin/lineage").json(), admin.get("/api/admin/chats").json(), admin.get("/api/admin/users").json()])
    assert len(set(ids)) == 2 and not any(i in shown for i in ids)


def test_共有する前に見えない部品の数を知らせる(admin, member, sales, ai):
    stock = group(admin, "物流", "orders", "inventory")
    board = built(admin, ai, ("売上", ORDERS), ("出荷数", STOCK), ("売上2", ORDERS))
    assert {g["id"]: g["hidden"] for g in board["groups"]} == {sales: 1, stock: 0}
    path, body = f"/api/boards/{board['id']}/share", {"everyone": "", "people": {MEMBER: "view"}}
    assert post(admin, path, body, 409)["detail"]["ask"] == ["この人には、3つのうち1つが見えません"]
    assert member.get(f"/api/boards/{board['id']}").status_code == 404  # 確かめるまで共有しない
    post(admin, path, {**body, "sure": True})
    post(admin, path, {**body, "everyone": "view"})  # もう共有している人のことは、くり返し聞かない
    post(member, path, body, 403)
