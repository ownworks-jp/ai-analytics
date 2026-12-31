"""ダッシュボード、マート、定期更新、メモリ。"""
from types import SimpleNamespace
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from test_app import HERE, client, confirm, ask
from test_login import FakeFirestore

from app import auth, boards, charts, demo_llm, groups, llm, main, marks, marts, memory, store, upkeep, warehouse

A, B, C = "a@example.com", "b@example.com", "c@example.com"
SALES = "select sum(amount) from orders where status = 'completed'"


@pytest.fixture(params=["sqlite", "firestore"])
def db(request, monkeypatch):
    if request.param == "sqlite":
        found = store.SQLiteStore(":memory:")
    else:
        found = store.FirestoreStore.__new__(store.FirestoreStore)
        found.chats, found.board_docs, found.settings, found.auth, found.fs = (FakeFirestore() for _ in range(5))
        found.board_docs.stream = lambda: [found.board_docs.document(n).get() for n in found.board_docs.docs]
    monkeypatch.setitem(main.app.state._state, "db", found)
    monkeypatch.setattr(main, "db", found)
    yield found
    for name in list(warehouse.source.built):
        warehouse.source.drop_mart(name)


@pytest.fixture
def as_user(monkeypatch):
    who = {"now": A}
    main.app.dependency_overrides[auth.user] = lambda: who["now"]
    yield lambda email: who.update(now=email)
    main.app.dependency_overrides.clear()


def post(path, body=None, code=200):
    r = client.post(path, json=body or {})
    assert r.status_code == code, r.text
    return r.json()


def made(text="売上を見たい"):
    board = post("/api/boards", {"text": text})
    return post(f"/api/boards/{board['id']}/build")


def test_構成を確かめるまで集計もマート作成もしない(db):
    board = post("/api/boards", {"text": "売上を見たい"})
    assert board["panels"] == [] and [i["title"] for i in board["pending"]["items"] if not i["later"]] == ["売上", "売上の推移", "店舗別の売上"]
    assert marts.load(db) == [] and "sql" not in str(board["pending"])
    done = post(f"/api/boards/{board['id']}/build")
    assert done["pending"] is None and [p["title"] for p in done["panels"]] == ["売上", "売上の推移", "店舗別の売上"]
    total = warehouse.run(SALES)["rows"][0][0]
    assert sum(r[1] for r in done["panels"][2]["result"]["rows"]) == sum(r[1] for r in done["panels"][1]["result"]["rows"]) == total
    assert done["panels"][0]["result"]["rows"][0][0] == 2560925
    assert done["panels"][1]["chart"]["kind"] == "line" and marts.load(db)[0]["rows"] == warehouse.run(f"select count(*) from marts.{demo_llm.MART}")["rows"][0][0]
    post(f"/api/boards/{board['id']}/build", code=409)  # 2回押しても1回だけ


def test_会話で足し外し元に戻す(db):
    board = made()
    asked = post(f"/api/boards/{board['id']}/talk", {"text": "カテゴリ別も追加して"})
    assert len(asked["panels"]) == 3 and asked["pending"]["checked"][0]["enough"] and asked["pending"]["marts"] == []
    grown = post(f"/api/boards/{board['id']}/build")
    assert len(grown["panels"]) == 4 and [p["id"] for p in grown["panels"][:3]] == [p["id"] for p in board["panels"]]
    less = post(f"/api/boards/{board['id']}/talk", {"text": "最後のを外して"})  # 見た目だけなら確認を挟まない
    assert len(less["panels"]) == 3 and less["pending"] is None
    assert len(post(f"/api/boards/{board['id']}/undo")["panels"]) == 4
    assert len(marts.load(db)) == 1
    assert post(f"/api/boards/{board['id']}/talk", {"text": "何が見られる？"})["talk"][-1]["reply"] == "見て、何を決めたいですか？"


def test_直しの依頼は続けて反映し返事を済んだことに置き換える(db):
    board = made()
    asked = post(f"/api/boards/{board['id']}/talk", {"text": "カテゴリ別も追加して"})
    done = post(f"/api/boards/{board['id']}/build", {"auto": True})
    assert len(done["panels"]) == 4 and done["pending"] is None and len(done["talk"]) == len(asked["talk"])
    assert (done["talk"][-1]["text"], done["talk"][-1]["reply"]) == ("カテゴリ別も追加して", "構成のとおりに変えました。")


def test_手で変えた配置は集計を変えず元に戻せる(db):
    board = made()
    a, b, c = board["panels"]
    place = lambda p, **v: {"id": p["id"], "title": p["title"], "chart": p["style"], "span": 6, "height": 0, **v}
    after = post(f"/api/boards/{board['id']}/layout", {"panels": [place(c, title="店ごと", span=4, height=400), place(a)], "removed": [b["id"]]})
    assert [(p["id"], p["title"], p["span"], p["height"]) for p in after["panels"]] == [(c["id"], "店ごと", 4, 400), (a["id"], a["title"], 6, 0)]
    assert after["panels"][0]["result"] == c["result"] and after["panels"][0]["sql"] == c["sql"]
    kept = post(f"/api/boards/{board['id']}/layout", {"panels": [place(a)]})  # 画面が知らない部品は消さない
    assert [p["id"] for p in kept["panels"]] == [a["id"], c["id"]]
    post(f"/api/boards/{board['id']}/undo")
    assert [p["id"] for p in post(f"/api/boards/{board['id']}/undo")["panels"]] == [a["id"], b["id"], c["id"]]
    post(f"/api/boards/{board['id']}/layout", {"panels": [place(a, span=2)]}, 422)


def test_グラフの形の試し見は保存しない(db):
    board = made()
    line = board["panels"][1]
    seen = post(f"/api/boards/{board['id']}/look", {"id": line["id"], "chart": "表だけ"})
    assert seen["chart"] is None and client.get(f"/api/boards/{board['id']}").json()["panels"][1]["chart"]["kind"] == "line"
    post(f"/api/boards/{board['id']}/look", {"id": "x", "chart": "棒"}, 404)


def test_AIの直しは手で決めた大きさを残す():
    old = {"id": "a", "title": "t", "conditions": [], "sql": "s", "columns": [], "chart": "棒", "wide": False, "span": 4, "height": 300}
    change = lambda **v: llm.Change(**{**{k: old[k] for k in ("id", "title", "conditions", "sql", "columns", "chart", "wide")}, "action": "変更", **v})
    def after(c):
        board = {"title": "x", "past": [], "panels": [old]}
        boards.apply(board, llm.BoardPlan(message="", title="x", marts=[], changes=[c], order=["a"]), SimpleNamespace(id="x", admin=False))
        return board["panels"][0].get("span"), board["panels"][0].get("height")
    assert after(change(sql="s2")) == (4, 300) and after(change(wide=True)) == (None, 300) and after(change(chart="折れ線")) == (4, None)


def test_区分が2つの棒は2つ目で色分けする():
    rows = [[c, s, n * 10 + m] for n, c in enumerate(["食品", "衣料"]) for m, s in enumerate(["渋谷店", "横浜店", "梅田店"])]
    chart = lambda rows: charts.build({"columns": ["カテゴリ", "店舗", "残り日数（日）"], "rows": rows, "truncated": False}, "棒")
    found = chart(rows)
    assert found["kind"] == "bar" and found["labels"] == ["食品", "衣料"]
    assert [(s["name"], s["values"]) for s in found["charts"][0]["series"]] == [("渋谷店", [0, 10]), ("横浜店", [1, 11]), ("梅田店", [2, 12])]
    assert chart(rows[:-1])["charts"][0]["series"][2]["values"] == [2, None]  # ない組み合わせを0にしない
    assert len(chart([*rows, ["合計", "渋谷店", 10]])["charts"][0]["series"]) == 1


def test_見た目の変更と言いながら集計を変える案は確認に回す(db, monkeypatch):
    board = made()
    real = main.ai.outline
    monkeypatch.setattr(main.ai, "outline", lambda p: real(p).model_copy(update={"look_only": True}))
    after = post(f"/api/boards/{board['id']}/talk", {"text": "カテゴリ別も追加して"})
    assert len(after["panels"]) == 3 and after["pending"]


def test_動かない部品は直させ直らなければ入れない(db, monkeypatch):
    real, seen = main.ai.board, []

    def broken(payload):
        seen.append(payload)
        plan = real(payload)
        plan.changes[1].sql = "select ない列 from orders"
        return plan
    monkeypatch.setattr(main.ai, "board", broken)
    done = made()
    assert "ない列" in str(seen[1]["直すところ"]) and len(done["panels"]) == 2 and "売上の推移" in done["talk"][-1]["reply"]


@pytest.mark.parametrize("change, word", [
    ({"grain": ["月"]}, "1行に決まらない"), ({"name": "orders"}, "名前"), ({"sql": "select 1 as 月 from mart_other"}, "ほかのマート"),
    ({"sql": "delete from orders"}, "SELECT"), ({"name": "mart_x\"; drop"}, "名前")])
def test_マートを作る前に確かめる(db, change, word):
    good = {"name": "mart_t", "description": "", "grain": ["月", "store_id"],
            "sql": "select strftime(ordered_at, '%Y-%m') as 月, store_id, sum(amount) as 売上 from orders group by 1, 2"}
    assert marts.error(llm.NewMart(**good), []) == ""
    assert word in marts.error(llm.NewMart(**{**good, **change}), [])


def test_了承していないマートは作らせない(db, monkeypatch):
    real = main.ai.outline
    monkeypatch.setattr(main.ai, "outline", lambda p: real(p).model_copy(update={"marts": []}))
    real_board = main.ai.board
    monkeypatch.setattr(main.ai, "board", lambda p: real_board({**p, "了承された構成": {**p["了承された構成"], "marts": ["x"]}}))
    board = post("/api/boards", {"text": "売上を見たい"})
    post(f"/api/boards/{board['id']}/build", code=502)
    assert marts.load(db) == [] and client.get(f"/api/boards/{board['id']}").json()["pending"]  # 構成は残り、やり直せる


def test_共有した人だけが決めた範囲で使える(db, as_user):
    board = made()
    path = f"/api/boards/{board['id']}"
    as_user(B)
    assert client.get(path).status_code == 404 and client.get("/api/boards").json() == []
    as_user(A)
    post(path + "/share", {"everyone": "", "people": {" B@Example.com": "view"}})
    as_user(B)
    seen = client.get(path).json()
    assert seen["role"] == "view" and len(seen["panels"]) == 3 and not {"talk", "pending", "share"} & set(seen)
    for action in ("talk", "build", "undo", "refresh", "cancel", "schedule", "share", "delete"):
        body = {"talk": {"text": "x"}, "schedule": {"every": "day", "hour": 7}, "share": {"everyone": "edit", "people": {}}}.get(action)
        post(f"{path}/{action}", body, 403)
    as_user(A)
    post(path + "/share", {"everyone": "edit", "people": {B: "view"}})
    as_user(C)
    post(path + "/undo")
    post(path + "/delete", code=403)
    post(path + "/share", {"everyone": "", "people": {}}, 403)
    as_user(A)
    post(path + "/share", {"everyone": "", "people": {"だれか": "view"}}, 400)
    post(path + "/delete")
    assert client.get(path).status_code == 404


def test_質問の答えを部品にする(db, as_user):
    chat = ask(demo_llm.BY_STORE)
    post("/api/pins", {"chat_id": chat["id"]}, 404)  # 答えが出る前
    confirm(chat)
    board = post("/api/pins", {"chat_id": chat["id"]})["id"]
    post("/api/pins", {"chat_id": chat["id"], "board_id": board})
    assert len(client.get(f"/api/boards/{board}").json()["panels"]) == 2
    as_user(B)
    post("/api/pins", {"chat_id": chat["id"]}, 404)


JST = boards.JST


@pytest.mark.parametrize("schedule, after, expected", [
    ({"every": "day", "hour": 7}, (2026, 12, 30, 6, 59), (2026, 12, 30, 7)), ({"every": "day", "hour": 7}, (2026, 12, 30, 7, 0), (2026, 12, 31, 7)),
    ({"every": "week", "hour": 0, "weekday": 0}, (2026, 12, 30, 12, 0), (2027, 1, 4, 0)), ({"every": "month", "hour": 9, "day": 1}, (2026, 12, 30, 12, 0), (2027, 1, 1, 9))])
def test_次の更新は日本時間で決まる(schedule, after, expected):
    found = boards.following(schedule, datetime(*after, tzinfo=JST))
    assert datetime.fromisoformat(found) == datetime(*expected, tzinfo=JST)
    assert boards.following({"every": ""}, datetime.now(JST)) == ""


def test_時刻が来たらマートごと更新し二重には動かない(db):
    board = made()
    path = f"/api/boards/{board['id']}"
    assert post(path + "/schedule", {"every": "day", "hour": 7})["next_at"] and boards.run_due(db) == 0
    old = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()

    def age(b):
        b["next_at"] = old
        for d in b["data"].values():
            d["at"] = old
    db.change_board(board["id"], age)
    db.put_setting(marts.KEY, {"marts": [m | {"built_at": old} for m in marts.load(db)]})
    assert client.get(path).json()["panels"][0]["at"] == old  # 定期更新があれば、開いただけでは集計しない
    assert boards.run_due(db) == 1 and boards.run_due(db) == 0
    after = client.get(path).json()
    assert after["panels"][0]["at"] > old and after["next_at"] > old and marts.load(db)[0]["built_at"] > old


def test_更新に失敗しても前の結果を残して知らせる(db, monkeypatch):
    board = made()
    db.put_setting(marts.KEY, {"marts": [m | {"built_at": "", "sql": "select x from orders"} for m in marts.load(db)]})
    after = post(f"/api/boards/{board['id']}/refresh")
    assert "作り直せません" in after["problems"][0] and after["panels"][0]["result"]
    monkeypatch.setattr(warehouse, "run", lambda sql: (_ for _ in ()).throw(warehouse.QueryError("止まっている")))
    after = post(f"/api/boards/{board['id']}/refresh")
    assert after["panels"][0]["failed"] and after["panels"][0]["result"] and len(after["problems"]) == 4


def test_起動し直してもマートを作り直して開ける(db):
    board = made()
    warehouse.source.drop_mart(demo_llm.MART)
    after = post(f"/api/boards/{board['id']}/refresh")
    assert after["problems"] == [] and after["panels"][1]["result"]["rows"]


def test_依存関係を管理者が見て使っていないマートだけ消せる(db, as_user):
    board = made()
    main.app.dependency_overrides[auth.admin] = lambda: A
    found = client.get("/api/admin/lineage").json()
    assert found["marts"][0]["tables"] == ["orders"] and found["marts"][0]["owner"] == A
    assert found["boards"][0]["marts"] == [demo_llm.MART] and found["boards"][0]["tables"] == ["stores"]
    post(f"/api/marts/{demo_llm.MART}/delete", code=409)
    post(f"/api/boards/{board['id']}/delete")
    post(f"/api/marts/{demo_llm.MART}/delete", code=409)  # ごみ箱の中でも、戻せるように使っているものとして数える
    assert client.get("/api/admin/lineage").json()["marts"][0]["in_trash"] == 1
    db.delete_board(board["id"])
    post(f"/api/marts/{demo_llm.MART}/delete")
    assert client.get("/api/admin/lineage").json()["marts"] == []


def test_メモリは本人だけのもので次の質問に渡る(db, as_user, monkeypatch):
    post("/api/memory", {"text": "家電の担当"})
    seen = []

    class Spy(demo_llm.DemoLLM):
        def plan(self, *args):
            seen.append(self.memory)
            return super().plan(*args).model_copy(update={"remember": [llm.Remember(text="関東の店舗を見る", replaces="")]})
    monkeypatch.setattr(main, "ai", Spy())
    chat = ask(demo_llm.BY_STORE)
    assert seen[0][0]["内容"] == "家電の担当" and [m["text"] for m in chat["learned"]] == ["関東の店舗を見る"]
    items = client.get("/api/memory").json()
    assert [(m["text"], m["by"]) for m in items] == [("家電の担当", "本人"), ("関東の店舗を見る", "AI")]
    post("/api/memory", {"id": items[0]["id"], "text": "食品の担当"})
    as_user(B)
    assert client.get("/api/memory").json() == []
    post("/api/memory", {"id": items[0]["id"], "text": "x"}, 404)
    post(f"/api/memory/{items[0]['id']}/delete")
    ask(demo_llm.BY_STORE)
    assert seen[-1] == []
    as_user(A)
    assert client.get("/api/memory").json()[0]["text"] == "食品の担当"
    post(f"/api/memory/{items[1]['id']}/delete")
    assert client.get(f"/api/chats/{chat['id']}").json()["learned"] == []


def test_メモリを同じ内容で増やさず変わったら置き換える(db):
    say = lambda text, replaces="": memory.learn(db, groups.Access(A), [llm.Remember(text=text, replaces=replaces)], "x")
    say("家電の担当"), say("家電の担当")
    say("食品の担当", memory.load(db, A)[0]["id"])
    assert [m["text"] for m in memory.load(db, A)] == ["食品の担当"]


def test_画面を開けてログイン後に戻れる(db, monkeypatch):
    from app import login
    board = made()
    for path in ("/board", f"/board/{board['id']}", "/memory"):
        assert TestClient(main.app, **HERE).get(path).status_code == 200 and login.inside(path) == path
    monkeypatch.setattr(auth, "is_admin", lambda request, email: False)
    assert client.get("/api/admin/lineage").status_code == 403
    assert login.inside("/board/../admin") == "/" and login.inside("//evil.example") == "/"


def test_選んだものだけを作る(db):
    """大まかな要望には質問を返し、構成のうち選んだものだけを作る。"""
    board = post("/api/boards", {"text": "いい感じのを作れる？"})
    assert board["pending"] is None and len(board["talk"][-1]["choices"]) == 2
    board = post(f"/api/boards/{board['id']}/talk", {"text": board["talk"][-1]["choices"][0]})
    assert board["talk"][-1]["choices"] == [] and [i["later"] for i in board["pending"]["items"]] == [False, False, False, True]
    post(f"/api/boards/{board['id']}/build", {"items": []}, code=400)
    post(f"/api/boards/{board['id']}/build", {"items": [99]}, code=400)
    done = post(f"/api/boards/{board['id']}/build", {"items": [0, 3]})
    assert [p["title"] for p in done["panels"]] == ["売上", "カテゴリ別の売上"] and "売上の推移" in done["talk"][-1]["text"]


# --- 見直し
def later(db, board_id, days):
    """最後に開いた日と作った日を、days 日前にする。"""
    old = datetime.now(timezone.utc) - timedelta(days=days)
    db.change_board(board_id, lambda b: b.update(created_at=old.isoformat(), seen={upkeep._day(days): [A]}))


def test_使われなければ予告してから更新だけを止める(db, as_user):
    board = made()
    path = f"/api/boards/{board['id']}"
    post(path + "/share", {"everyone": "view", "people": {}})
    post(path + "/schedule", {"every": "day", "hour": 7})
    later(db, board["id"], 45)
    boards.run_due(db)
    assert upkeep.state(db.get_board(board["id"]), None) == "あまり使われていない"
    later(db, board["id"], 61)
    boards.run_due(db)
    as_user(B)  # 見るだけの人でも、使っていると言える
    assert client.get("/api/boards").json()[0]["notice"] and client.get(path).json()["upkeep"]["state"] == "停止を予告中"
    assert post(path + "/using")["upkeep"]["state"] == "使われている"
    boards.run_due(db)
    assert not db.get_board(board["id"])["stop_at"]
    later(db, board["id"], 61)
    boards.run_due(db)
    db.change_board(board["id"], lambda b: b.update(stop_at="2020-01-01T00:00:00+00:00"))
    boards.run_due(db)
    after = client.get(path).json()
    assert after["upkeep"]["state"] == "停止中" and after["schedule"]["every"] == "" and len(after["panels"]) == 3
    post(path + "/using", code=403)
    as_user(A)
    after = post(path + "/using")
    assert after["schedule"]["every"] == "day" and after["next_at"] and after["upkeep"]["stopped"] == ""


def test_止めないと決めたものには予告しない(db, as_user):
    board = made()
    main.app.dependency_overrides[auth.admin] = lambda: A
    path = f"/api/admin/boards/{board['id']}/upkeep"
    post(path, {"action": "notice"}, 409)  # 定期更新がない
    post(f"/api/boards/{board['id']}/schedule", {"every": "day", "hour": 7})
    assert post(path, {"action": "notice"})["boards"][0]["state"] == "停止を予告中"
    post(path, {"action": "pin"}, 400)
    assert post(path, {"action": "pin", "reason": "決算"})["boards"][0]["state"] == "止めない"
    later(db, board["id"], 200)
    boards.run_due(db)
    assert not db.get_board(board["id"])["stop_at"]
    assert post(path, {"action": "unpin"})["boards"][0]["state"] == "使われていない"


def test_管理者がいなければ壊れたときに止め引き継げる(db, as_user, monkeypatch):
    board = made()
    path = f"/api/boards/{board['id']}"
    post(path + "/share", {"everyone": "edit", "people": {}})
    as_user(B)
    post(path + "/adopt", code=409)
    monkeypatch.setattr(upkeep, "registered", lambda db: {B})
    due = lambda b: b.update(next_at="2020-01-01T00:00:00+00:00")
    post(path + "/schedule", {"every": "day", "hour": 7})
    db.change_board(board["id"], due)
    assert boards.run_due(db) == 1 and client.get(path).json()["upkeep"]["state"] == "管理者なし"  # 動くうちは、そのまま動かす
    db.change_board(board["id"], lambda b: (due(b), b["panels"][0].update(sql="select x from orders")))
    boards.run_due(db)
    assert client.get(path).json()["upkeep"]["why"] == "broken"
    after = post(path + "/adopt")
    assert after["role"] == "owner" and not after["upkeep"]["orphan"]


# --- 足してはいけない数字の印
@pytest.mark.parametrize("sql, wrong", [
    ("select sum(a) as x from (select category, sum(amount) / count(distinct ordered_at) as a from orders group by 1)", "平均"),  # 1日平均を足す
    ("with d as (select ordered_at, avg(amount) as a from orders group by 1) select avg(a) as x from d", "平均"),
    ("select sum(n) as x from (select visit_date, count(distinct visitor_id) as n from web_visits group by 1)", "平均"),
    ("select store_id, sum(stock_qty) as x from inventory group by 1", "在庫"),
    ("select sum(amount) / count(*) as x from orders", ""),
    ("select sum(a * n) as x from (select category, avg(amount) as a, count(*) as n from orders group by 1)", ""),  # 合計に戻す
    ("select sum(a) as x from (select store_id, sum(amount) / 7 as a from orders group by 1)", ""),  # 決まった日数で割るだけ
    ("select stock_date, sum(stock_qty) as x from inventory group by 1", ""),
    ("select sum(stock_qty) as x from inventory where stock_date = (select max(stock_date) from inventory)", ""),
    ("with l as (select max(stock_date) as d from inventory) select sum(i.stock_qty) as x from inventory i join l on i.stock_date = l.d", ""),
    ("select sum(case when stock_qty = 0 then 1 else 0 end) as x from inventory", ""),  # 欠品日数
])
def test_足してはいけない数字を見つける(sql, wrong):
    warehouse.source.check(sql)
    found = marks.problems(sql)
    assert (wrong in found[0] and len(found) == 1) if wrong else found == []


def test_印はマートを通しても引き継ぐ(db):
    mart = {"name": "mart_x", "sql": "select stock_date, store_id, sum(stock_qty) as zaiko, sum(sold_qty) as sold from inventory group by 1, 2"}
    assert marks.columns(mart["sql"]) == {"zaiko": "日をまたいで足さない"}
    assert marks.problems("select sum(zaiko) as x from mart_x", [mart]) and marks.problems("select sum(sold) as x from mart_x", [mart]) == []
    made()
    assert client.get("/api/admin/lineage").json()["marts"][0]["marks"] == {}


def test_画面の文言はすべて英語にできる():
    """訳し忘れを見つける。{} の数も合わせる。"""
    static = main.STATIC
    english = dict(re.findall(r"'([^'\n]*)': '([^'\n]*)'", (static / "lang.js").read_text(encoding="utf-8").split("const LANG")[0]))
    japanese = re.compile("[\u3040-\u30ff\u4e00-\u9fff]")
    for page in [*static.glob("*.html"), static / "common.js", static / "chart.js", static / "groups.js"]:
        text = page.read_text(encoding="utf-8")
        body = re.sub(r"<script.*?</script>", "", text, flags=re.S) if page.suffix == ".html" else ""
        fixed = [t.strip() for t in re.findall(r">([^<]+)<", body) + re.findall(r'(?:placeholder|aria-label)="([^"]+)"', body)]
        wanted = [t for t in fixed + re.findall(r"\bL`([^`$]*)`", text) if japanese.search(t) and t not in ("億", "万", "・")]
        wanted += [t for t in (re.sub(r"\$\{[^{}]*\}", "{}", t) for t in re.findall(r"\bL`([^`]*\$\{[^`]*)`", text)) if japanese.search(t) and "$" not in t]
        assert [t for t in wanted if t not in english] == [], page.name
    assert [k for k, v in english.items() if len(re.findall(r"\{\d?\}", k)) != len(re.findall(r"\{\d?\}", v))] == []
