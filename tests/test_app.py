import os
from concurrent.futures import ThreadPoolExecutor

os.environ.update(LLM_MODE="demo", STORE_MODE=os.getenv("STORE_MODE", "sqlite"), SQLITE_PATH=":memory:", AUTH_MODE="local")

import pytest
from fastapi.testclient import TestClient

from app import auth, charts, checks, demo_llm, llm, main, metrics, warehouse

HERE = {"base_url": "http://localhost", "client": ("127.0.0.1", 50000)}  # ログインなしの設定は、このPCからだけ使える
client = TestClient(main.app, headers={"X-Requested-With": "ai-analytics-demo"}, **HERE)


def ask(question):
    return client.post("/api/chats", json={"text": question}).json()


def confirm(chat):
    return client.post(f"/api/chats/{chat['id']}/confirm", json={})


def test_質問から回答と記録まで():
    chat = ask(demo_llm.BY_STORE)
    assert chat["status"] == "waiting" and chat["result"] is None
    done = confirm(chat).json()
    assert done["status"] == "answered" and done["issues"] == []
    # 元のCSVから別に計算した2026年11月の売上（重複とキャンセルを除く）
    assert sum(r[1] for r in done["result"]["rows"]) == 2560925
    kinds = [e["kind"] for e in client.get(f"/api/admin/chats/{chat['id']}").json()["events"]]
    assert kinds == ["質問", "条件を提示", "条件を了承", "集計", "回答", "プログラムのチェック", "AIのチェック"]
    assert confirm(chat).status_code == 409


def test_条件を直すと結果が変わる():
    chat = ask(demo_llm.BY_STORE)
    fixed = client.post(f"/api/chats/{chat['id']}/revise", json={"text": "キャンセルも含めて"}).json()
    assert "キャンセルも含める" in fixed["conditions"][0]
    done = confirm(chat).json()
    assert sum(r[1] for r in done["result"]["rows"]) == 2695195
    assert done["issues"] == []  # 了承済みの条件には警告しない


def test_条件とSQLのずれを見つける():
    assert len(confirm(ask(demo_llm.WRONG)).json()["issues"]) == 2


def test_答えられない質問は実行しない():
    chat = ask(demo_llm.FUTURE)
    assert chat["status"] == "declined" and confirm(chat).status_code == 409


def test_チェックの失敗を問題なしにしない(monkeypatch):
    def broken(*args):
        raise llm.LLMError("refusal")
    monkeypatch.setattr(main.ai, "review", broken)
    done = confirm(ask(demo_llm.BY_STORE)).json()
    assert done["issues"] == ["AIのチェックを実行できませんでした。"]


def test_失敗の詳細は管理画面だけに出す(monkeypatch):
    def broken(*args):
        raise llm.LLMError("内部の詳細")
    monkeypatch.setattr(main.ai, "plan", broken)
    chat = ask("何か")
    assert chat["status"] == "failed" and "内部の詳細" not in str(chat)
    assert "内部の詳細" in str(client.get(f"/api/admin/chats/{chat['id']}").json())


def test_同時に進められるのは1回だけ():
    chat = main.db.get(ask(demo_llm.BY_STORE)["id"])
    assert main.db.claim(chat, "running") is True
    assert main.db.claim(chat, "running") is False


@pytest.mark.parametrize("sql", [
    "drop table orders", "select 1; select 2", "insert into orders select * from orders",
    "copy orders to 'x.csv'", "select * from read_csv('data/raw_orders.csv')", "select * from 'data/raw_orders.csv'",
    "set enable_external_access=true", "select * from no_such_table", "attach 'x.db'"])
def test_危険なSQLを拒む(sql):
    with pytest.raises(warehouse.QueryError):
        warehouse.run(sql)


def test_重いSQLを止める(monkeypatch):
    monkeypatch.setattr(warehouse.base, "TIMEOUT_SEC", 0.5)
    with pytest.raises(warehouse.QueryError):
        warehouse.run("select count(*) from orders a, orders b, orders c where a.amount + b.amount > c.amount")


def test_表にない数字を見つける():
    result = {"columns": ["10月の売上"], "rows": [[1234.0], [-69212]], "truncated": False}
    sql = "select amount from orders where status = 'completed'"
    assert checks.run([], sql, result, "11月は1,234円、69,212円の減少、1注文あたり") == []
    assert "999" in checks.run([], sql, result, "999円です")[0]


def test_他人の質問と別サイトからの操作を拒む():
    chat = ask(demo_llm.BY_STORE)
    main.app.dependency_overrides[auth.user] = lambda: "other"
    try:
        assert confirm(chat).status_code == 404
    finally:
        main.app.dependency_overrides.clear()
    assert TestClient(main.app, **HERE).post("/api/chats", json={"text": "x"}).status_code == 403


def test_IAPの署名がなければ入れない(monkeypatch):
    monkeypatch.setattr(auth, "MODE", "iap")
    monkeypatch.setattr(auth, "AUDIENCE", "/projects/1/locations/x/services/y")
    fake = {"x-goog-authenticated-user-email": "accounts.google.com:admin@example.com", "x-goog-iap-jwt-assertion": "bad"}
    for path in ("/", "/admin", "/api/me", "/api/admin/chats"):
        assert client.get(path, headers=fake).status_code == 401
    monkeypatch.setattr(auth, "user", lambda request: "member@example.com")
    assert client.get("/admin").status_code == 403


def test_ClaudeCodeはCloudRunで起動しない(monkeypatch):
    monkeypatch.setenv("K_SERVICE", "x")
    monkeypatch.setenv("LLM_MODE", "claude_code")
    with pytest.raises(RuntimeError, match="手元専用"):
        llm.create()


def test_ClaudeCodeの失敗を扱う(monkeypatch):
    import subprocess

    from app import claude_code_llm

    monkeypatch.setattr(claude_code_llm, "_command", lambda: "claude")
    for out in ("", '{"is_error": true, "result": "limit"}', '{"is_error": false, "result": "x"}'):
        monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, out, "err"))
        with pytest.raises(llm.LLMError):
            claude_code_llm.ClaudeCodeLLM().plan("q", [], [])


def test_提案は採用したときだけ定義になる(monkeypatch):
    monkeypatch.setattr(main.semantic, "KEY", os.urandom(4).hex())
    chat = ask(demo_llm.BY_STORE)
    client.post(f"/api/chats/{chat['id']}/revise", json={"text": "キャンセルも含めて"})
    confirm(chat)
    state = client.post("/api/admin/semantic/analyze", json={}).json()
    proposal = state["proposals"][0]
    assert chat["id"] in [e["id"] for e in proposal["evidence"]]
    assert [d["name"] for d in state["definitions"]] == ["売上"]
    url = f"/api/admin/semantic/proposals/{proposal['id']}"
    state = client.post(url, json={"accept": True, "description": "直した文"}).json()
    assert state["definitions"][-1] == {"name": "受注額", "description": "直した文", "expression": "sum(amount)", "unit": "円", "tables": ["orders"]} and not state["proposals"]
    assert client.post(url, json={"accept": True}).status_code == 404
    ask(demo_llm.BY_STORE)
    assert main.db.recent(1)[0]["definitions"][-1]["name"] == "受注額"


def test_根拠のない提案と存在しない定義の削除は捨てる(monkeypatch):
    monkeypatch.setattr(main.semantic, "KEY", os.urandom(4).hex())
    ask(demo_llm.FUTURE)
    P = lambda kind, name, evidence: llm.Proposal(kind=kind, name=name, description="d", expression="", unit="", reason="r", evidence=evidence)
    monkeypatch.setattr(main.ai, "improve", lambda *a: llm.Improvement(summary="s", proposals=[
        P("定義を追加", "A", [9999]), P("定義を削除", "ない", [1]), P("定義を追加", "売上", [1])]))
    proposals = client.post("/api/admin/semantic/analyze", json={}).json()["proposals"]
    assert [(p["kind"], p["name"]) for p in proposals] == [("定義を変更", "売上")]
    assert client.post(f"/api/admin/semantic/proposals/{proposals[0]['id']}", json={"accept": False}).json()["definitions"] == main.semantic.START


def use_state(monkeypatch, definitions, proposals=()):
    monkeypatch.setattr(main.semantic, "KEY", os.urandom(4).hex())
    main.db.put_setting(main.semantic.KEY, {"definitions": definitions, "proposals": list(proposals), "decisions": [],
                                            "summary": "", "analyzed_at": "", "analyzed": 0})


OLD_SALES = {"name": "売上", "description": main.semantic.START[0]["description"]}


@pytest.mark.parametrize("expression", [
    "amount", "1", "sum(amount), 1", "sum(amount) from orders where (1=1", "sum(amount)) from orders where (true",
    "sum(amount)) as value from orders union select (1", "(select count(*) from customers)", "sum(amount) over ()",
    "sum(amount) -- x", "sum(amount); drop table orders", "sum(no_such)", "max(category)", "count(*) > 1", "sum(", "",
    "sum(amount)) as value from orders group by (category", "sum(amount)) as value from orders, stores where (true"])
def test_使えない式を拒む(expression):
    with pytest.raises(warehouse.ExpressionError):
        metrics.check(expression)


def test_式を確かめてから採用する(monkeypatch):
    # 式を持たせる前に保存された提案
    use_state(monkeypatch, [OLD_SALES], [
        {"id": i, "kind": "定義を追加", "name": n, "description": "d", "reason": "r", "evidence": []}
        for i, n in (("a", "受注金額"), ("b", "文だけ"))])
    assert main.semantic.load(main.db)["definitions"] == main.semantic.START  # 古い「売上」には式が補われる
    url = "/api/admin/semantic/proposals/"
    bad = client.post(url + "a", json={"accept": True, "description": "d", "expression": "amount", "unit": "円"})
    assert bad.status_code == 400 and len(client.get("/api/admin/semantic").json()["proposals"]) == 2
    assert client.post(url + "a", json={"accept": True, "expression": "sum(amount)", "unit": "円"}).status_code == 200
    assert client.post(url + "b", json={"accept": True}).status_code == 200
    assert [(d["name"], d["expression"]) for d in main.semantic.load(main.db)["definitions"][1:]] == [("受注金額", "sum(amount)"), ("文だけ", "")]


def test_文が変わった売上に古い式を補わない(monkeypatch):
    use_state(monkeypatch, [{"name": "売上", "description": "別の意味"}])
    assert main.semantic.load(main.db)["definitions"] == [{"name": "売上", "description": "別の意味", "tables": None}]


def test_画面と同梱ファイルを配る():
    assert client.get("/dashboard").status_code == 404
    for name in main.VENDOR:
        assert client.get(f"/assets/vendor/{name}").status_code == 200
    assert client.get("/assets/vendor/x.js").status_code == 404


@pytest.mark.parametrize("path", ["/", "/data", "/admin", "/assets/common.js", "/assets/chart.js", "/assets/style.css"])
def test_画面は毎回新しいか確かめる(path):
    assert client.get(path).headers["cache-control"] == "no-cache"


def table(columns, *rows, truncated=False):
    return {"columns": columns, "rows": [list(r) for r in rows], "truncated": truncated}


def series(chart, at=0):
    return {s["name"]: s["values"] for s in chart["charts"][at]["series"]}


def test_店舗別は横棒で表と同じ値を使う():
    done = confirm(ask(demo_llm.BY_STORE)).json()
    chart, rows = done["chart"], done["result"]["rows"]
    assert (chart["kind"], chart["labels"]) == ("bar", [r[0] for r in rows])
    assert series(chart) == {"売上": [r[1] for r in rows]} and chart["charts"][0]["unit"] == "円"
    assert client.get(f"/api/admin/chats/{done['id']}").json()["chart"] == chart


def test_月別は折れ線で抜けた月を詰めない():
    chart = charts.build(table(["月", "売上（円）"], ["2026-01", 10], ["2026-02", 20], ["2026-04", 40]))
    assert (chart["kind"], chart["labels"]) == ("line", ["1月", "2月", "3月", "4月"])
    assert series(chart)["売上"] == [10, 20, None, 40]
    # date_trunc の結果と、年をまたぐ場合
    chart = charts.build(table(["注文月", "件数"], ["2025-12-01", 1], ["2026-01-01", 2], ["2026-02-01", 3]))
    assert chart["labels"] == ["2025年12月", "2026年1月", "2026年2月"]


def test_月とカテゴリは項目ごとの線にする():
    rows = [[m, c, i * 10 + j] for i, m in enumerate(["2026-01", "2026-02", "2026-03"]) for j, c in enumerate(["食品", "家電"])]
    chart = charts.build(table(["月", "カテゴリ", "売上（円）"], *rows))
    assert chart["kind"] == "line" and series(chart) == {"食品": [0, 10, 20], "家電": [1, 11, 21]}
    many = [[m, f"商品{i}", 1] for m in ("2026-01", "2026-02", "2026-03") for i in range(7)]
    chart = charts.build(table(["月", "商品", "売上（円）"], *many))
    assert chart["kind"] is None and "7個" in chart["note"]


def test_2つの月は並べて比べる():
    chart = confirm(ask(demo_llm.WHY)).json()["chart"]
    assert chart["kind"] == "bar" and list(series(chart)) == ["10月の売上", "11月の売上"]
    chart = charts.build(table(["月", "客単価（円）"], ["2026-10", 7347], ["2026-11", 7359]))
    assert chart["kind"] == "column"


def test_単位や大きさや符号が違う数字は別のグラフにする():
    chart = charts.build(table(["店舗名", "売上（円）", "件数（件）", "単価（円）", "売上差（円）", "割合（%）"],
                               ["渋谷店", 900000, 100, 9000, -10, 60.0], ["横浜店", 600000, 80, 7500, 20, 40.0]))
    assert [(c["title"], c["unit"]) for c in chart["charts"]] == [("売上", "円"), ("件数", "件"), ("単価", "円")]
    assert "下の表" in chart["note"]


def test_IDの列と合計の行は描かない():
    chart = charts.build(table(["店舗ID", "店舗名", "地域", "売上（円）"], [1, "渋谷店", "関東", 5], [2, "横浜店", "関東", 3], [None, "合計", None, 8]))
    assert chart["labels"] == ["渋谷店", "横浜店"] and series(chart) == {"売上": [5, 3]} and "合計" in chart["note"]


@pytest.mark.parametrize("result", [
    table(["売上（円）"], [10]), table(["店舗名", "売上（円）"], ["渋谷店", 1], ["横浜店", 2], truncated=True),
    table(["店舗名", "地域"], ["渋谷店", "関東"], ["横浜店", "関東"]), table(["店舗名", "売上（円）"]),
    table(["切り口", "区分", "売上（円）"], ["地域", "関東", 9], ["店舗", "渋谷店", 5]),
    table(["店舗名", "売上（円）"], ["渋谷店", 1], ["渋谷店", 2])])
def test_向かない結果は描かず頼まれたときは理由を書く(result):
    assert charts.build(result) is None
    asked = charts.build(result, "棒")
    assert asked["kind"] is None and "表で示します" in asked["note"]


def test_頼まれた形に従う():
    months = table(["月", "売上（円）"], ["2026-01", 1], ["2026-02", 2], ["2026-03", 3])
    assert charts.build(months, "棒")["kind"] == "column"
    assert charts.build(months, "表だけ") is None
    stores = charts.build(table(["店舗名", "売上（円）"], ["渋谷店", 1], ["横浜店", 2]), "折れ線")
    assert stores["kind"] == "bar" and "折れ線でなく" in stores["note"]


def test_グラフの指定がない前の記録も開ける():
    chat = main.db.get(confirm(ask(demo_llm.BY_STORE)).json()["id"])
    chat.pop("chart")
    main.db.save(chat)
    assert client.get(f"/api/admin/chats/{chat['id']}").json()["chart"]["kind"] == "bar"


def test_同時に集計しても失敗しない():
    with ThreadPoolExecutor(8) as pool:
        found = list(pool.map(lambda _: warehouse.run("select count(*) from orders")["rows"][0][0], range(40)))
    assert set(found) == {6000}


def test_評価とコメントが管理画面と改善提案に届く(monkeypatch):
    monkeypatch.setattr(main.semantic, "KEY", os.urandom(4).hex())
    chat = ask(demo_llm.BY_STORE)
    url = f"/api/chats/{chat['id']}/rating"
    assert client.post(url, json={"rating": "悪い"}).status_code == 409  # 回答の前
    confirm(chat)
    assert client.post(url, json={"rating": "最高"}).status_code == 422
    assert client.post(url, json={"rating": "良い"}).json()["rating"] == {"評価": "良い", "コメント": ""}
    done = client.post(url, json={"rating": "悪い", "comment": " ECは別にしたい "}).json()
    assert done["rating"] == {"評価": "悪い", "コメント": "ECは別にしたい"} and done["answer"]
    assert client.get("/api/admin/chats").json()[0]["rating"] == done["rating"]
    events = [e["message"] for e in client.get(f"/api/admin/chats/{chat['id']}").json()["events"] if e["kind"] == "利用者の評価"]
    assert events == ["良い", "悪い\nECは別にしたい"]
    seen = []
    monkeypatch.setattr(main.ai, "improve", lambda definitions, chats, decisions: seen.extend(chats) or llm.Improvement(summary="s", proposals=[]))
    client.post("/api/admin/semantic/analyze", json={})
    assert seen[0]["利用者の評価"] == done["rating"]


def test_他人の質問は評価できない():
    chat = ask(demo_llm.FUTURE)
    main.app.dependency_overrides[auth.user] = lambda: "other"
    try:
        assert client.post(f"/api/chats/{chat['id']}/rating", json={"rating": "良い"}).status_code == 404
    finally:
        main.app.dependency_overrides.clear()
    assert client.post(f"/api/chats/{chat['id']}/rating", json={"rating": "普通"}).status_code == 200  # 答えられなかった質問にも付けられる


def test_内訳を調べて答えに使う(monkeypatch):
    done = confirm(ask(demo_llm.WHY)).json()
    extra = done["extras"][0]
    assert [r[1] for r in extra["result"]["rows"]] == [521, 508] and "508件" in done["answer"]
    assert done["issues"] == []  # 追加の集計にある数字は、根拠があるものとして扱う
    shown = client.get(f"/api/admin/chats/{done['id']}").json()
    assert shown["extras"] == done["extras"] and "追加の集計" in [e["kind"] for e in shown["events"]]


def test_内訳は2回まで掘り失敗しても答えは返す(monkeypatch):
    seen = []

    def explore(question, requests, conditions, sql, result, extras, definitions):
        seen.append(len(extras))
        good = llm.Query(title="良い", sql="select sum(amount) as \"売上（円）\" from orders where status = 'completed'", columns=[])
        return [good, llm.Query(title="悪い", sql="drop table orders", columns=[])]
    monkeypatch.setattr(main.ai, "explore", explore)
    done = confirm(ask(demo_llm.BY_STORE)).json()
    assert seen == [0, 1] and [e["title"] for e in done["extras"]] == ["良い", "良い"] and done["status"] == "answered"

    def broken(*args):
        raise llm.LLMError("x")
    monkeypatch.setattr(main.ai, "explore", broken)
    done = confirm(ask(demo_llm.BY_STORE)).json()
    assert done["status"] == "answered" and done["extras"] == [] and "最後まで" in done["issues"][0]


def test_追加の集計も同じ決まりで調べる():
    result = {"columns": ["売上（円）"], "rows": [[5]], "truncated": False}
    extra = {"title": "内訳", "sql": "select sum(amount) from orders", "result": {"columns": ["差（円）"], "rows": [[-777]], "truncated": False}}
    issues = checks.run(["キャンセルは除く"], "select sum(amount) from orders where status = 'completed'", result, "777円減り、888円でした", [extra])
    assert len(issues) == 2 and "内訳" in issues[0] and "888" in issues[1] and "777" not in issues[1]


def test_追加の架空データは注文と食い違わない():
    one = lambda sql: warehouse.run(sql)["rows"][0]
    # 前の日の在庫 + 入荷 - 出荷 = その日の在庫。欠品のまま始まり終わる日に注文はない
    assert one("select count(*) from (select *, lag(stock_qty) over (partition by store_id, category order by stock_date) as before from inventory) "
               "where before is not null and before + received_qty - sold_qty <> stock_qty") == [0]
    assert one("select count(*), min(stock_qty) from inventory") == [334 * 20, 0]
    assert one("select sum(sold_qty) from inventory") == one("select count(*) from orders where status = 'completed'")
    assert one("select count(*) from inventory i join orders o on o.ordered_at = i.stock_date and o.store_id = i.store_id and o.category = i.category "
               "where i.stock_qty = 0 and i.sold_qty = 0 and i.received_qty = 0 and i.category = '家電' and i.store_id in (1, 2) and i.stock_date >= date '2026-09-01' "
               "and o.status = 'completed'") == [0]
    assert one("select count(*) from orders o where store_id = 5 and not exists (select 1 from web_visits v where v.visit_date = o.ordered_at "
               "and v.customer_id = o.customer_id and v.category = o.category)") == [0]
    assert one("select count(*) from sales where end_date < start_date") == [0]


def test_自分の履歴だけを開き直せる():
    chat = ask(demo_llm.WHY)
    confirm(chat)
    assert client.get("/api/chats").json()[0]["id"] == chat["id"]
    again = client.get(f"/api/chats/{chat['id']}").json()
    assert again["report"]["points"] and again["extras"][0]["chart"]["charts"][0]["title"] == "注文数" and again["steps"] == []
    main.app.dependency_overrides[auth.user] = lambda: "other"
    try:
        assert client.get("/api/chats").json() == [] and client.get(f"/api/chats/{chat['id']}").status_code == 404
    finally:
        main.app.dependency_overrides.clear()


def test_集計の途中で進み具合を読め二重に実行できない(monkeypatch):
    chat = ask(demo_llm.WHY)
    seen = []
    original = main.ai.answer

    def answer(*args):
        seen.append((client.get(f"/api/chats/{chat['id']}").json(), confirm(chat).status_code))
        return original(*args)
    monkeypatch.setattr(main.ai, "answer", answer)
    assert confirm(chat).json()["status"] == "answered"
    now, second = seen[0]
    assert (now["status"], len(now["steps"]), second) == ("running", 2, 409)


def test_追加の集計は選ばれた列だけを描く():
    result = {"columns": ["店舗", "前（円）", "後（円）", "差（円）"], "rows": [["渋谷店", 5, 4, -1], ["横浜店", 3, 2, -1]], "truncated": False}
    assert [s["name"] for s in charts.build(charts.only(result, ["前（円）", "後（円）"]))["charts"][0]["series"]] == ["前", "後"]
    assert charts.build(charts.only(result, ["ない列"])) is None


def test_データソースにAIへ渡す表と列を出す():
    found = client.get("/api/data").json()
    tables = {t["name"]: t for t in found["tables"]}
    assert found["main"] == "orders" and tables["orders"]["rows"] == 6000 and found["definitions"][0]["name"] == "売上"
    assert "completed" in next(c["sample"] for c in tables["orders"]["columns"] if c["name"] == "status")

def test_選んだモデルを最後まで使い記録する(monkeypatch):
    used = []

    class Spy(demo_llm.DemoLLM):
        models = ["claude-opus-5-6", "claude-haiku-5-5"]

    for name in ("plan", "explore", "answer", "review"):
        def call(self, *args, name=name):
            used.append((name, self.model))
            return getattr(demo_llm.DemoLLM, name)(self, *args)
        monkeypatch.setattr(Spy, name, call, raising=False)
    monkeypatch.setattr(main, "ai", Spy())
    assert client.get("/api/me").json()["models"][1] == {"id": "claude-haiku-5-5", "name": "Haiku 5.5"}

    chat = client.post("/api/chats", json={"text": demo_llm.WHY, "model": "claude-haiku-5-5"}).json()
    client.post(f"/api/chats/{chat['id']}/revise", json={"text": "そのまま"})
    assert confirm(chat).json()["model"] == "Haiku 5.5"
    assert {n for n, _ in used} == {"plan", "explore", "answer", "review"} and {m for _, m in used} == {"claude-haiku-5-5"}
    assert next(c for c in client.get("/api/admin/chats").json() if c["id"] == chat["id"])["model"] == "Haiku 5.5"

    assert ask(demo_llm.WHY)["model"] == "Opus 5.6"  # 選ばなければ既定
    assert client.post("/api/chats", json={"text": "x", "model": "claude-fable-5-2"}).status_code == 400


def test_モデルの選択がなかった頃の記録も開ける():
    chat = ask(demo_llm.BY_STORE)  # サンプル表示では、モデルを記録しない
    assert chat["model"] is None and confirm(chat).json()["model"] is None
    assert client.get(f"/api/admin/chats/{chat['id']}").json()["model"] == ""


def test_モデルをAIの呼び出しに渡す():
    calls = []

    class Messages:
        def parse(self, **sent):
            calls.append(sent["model"])
            return type("Reply", (), {"stop_reason": "end_turn", "parsed_output": "ok"})()
    ai = llm.VertexLLM.__new__(llm.VertexLLM)
    ai.client = type("Client", (), {"messages": Messages()})()
    ai.using("claude-sonnet-5-6").review("", [], [], "", {}, [], "", [])
    ai.using(None).review("", [], [], "", {}, [], "", [])
    assert calls == ["claude-sonnet-5-6", llm.MODEL]
    assert llm.label("claude-sonnet-5-6") == "Sonnet 5.6" and llm.label("claude-opus-4-5@20251101") == "claude-opus-4-5@20251101"

def test_動かないSQLは条件を見せる前に1回だけ直させる(monkeypatch):
    good = main.ai.plan(demo_llm.BY_STORE, [], [])
    seen = []

    def plan(question, history, definitions):
        seen.append(history)
        return good if len(seen) == 2 else good.model_copy(update={"sql": "select count(*) as 割合（%） from orders"})
    monkeypatch.setattr(main.ai, "plan", plan)
    chat = ask("x")
    assert chat["status"] == "waiting" and "誤り" in seen[1][-1]["修正依頼"]
    assert main.db.get(chat["id"])["history"] == []  # 利用者の修正としては残さない
    assert confirm(chat).json()["status"] == "answered"


@pytest.mark.parametrize("sql", ["select 1; select 2", "delete from orders", "select x from orders", "select 1 as 割合（%）"])
def test_実行前の検査で動かないSQLを見つける(sql):
    with pytest.raises(warehouse.QueryError):
        warehouse.source.check(sql)
