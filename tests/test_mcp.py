"""MCPサーバーを、実際に別のプロセスとして起動して確かめる。デスクトップアプリと同じく、別のフォルダと最小限の環境変数で動かす。"""
import asyncio
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from app import demo_llm, main, store

SERVER = Path(__file__).resolve().parent.parent / "mcp_server.py"
SALES = "select sum(amount) as \"売上（円）\" from orders where status = 'completed' and strftime(ordered_at, '%Y-%m') = '2026-11'"


@pytest.fixture
def home(tmp_path):
    """日本語と空白を含むフォルダに、質問画面が作った保存先がある状態。"""
    folder = tmp_path / "日本語 と空白" / "ai-analytics-demo"
    folder.mkdir(parents=True)
    store.SQLiteStore(str(folder / "history.db")).con.close()
    return folder


def environment(home):
    return {"LOCALAPPDATA": str(home.parent), "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""), "TEMP": str(home), "PATH": ""}


def body(result):
    return json.loads(result.content[0].text)


def talk(home, *calls):
    async def go():
        server = StdioServerParameters(command=sys.executable, args=[str(SERVER)], cwd=str(home.parent), env=environment(home))
        async with Client(stdio_client(server)) as client:
            tools = (await client.list_tools()).tools
            return tools, [await client.call_tool(name, arguments) for name, arguments in calls]
    return asyncio.run(go())


def test_道具の一覧から実行と記録まで(home):
    query = {"question": "11月の売上は？", "conditions": ["売上はキャンセルを除く"], "sql": SALES, "corrections": ["10月でなく11月"]}
    tools, (about, done, bad) = talk(home, ("describe_data", {}), ("run_query", query), ("run_query", {**query, "sql": "drop table orders"}))
    assert [t.name for t in tools] == ["describe_data", "run_query"] and "了承" in tools[1].description
    about = body(about)
    assert about["定義"][0]["name"] == "売上" and "ordered_at" in about["データ"] and "（仮）" in about["書き方"] and "@" not in about["書き方"]
    assert body(done)["結果"]["rows"] == [[2560925]] and body(done)["チェックで見つかった点"] == []
    assert bad.is_error and "SELECT" in bad.content[0].text

    failed, chat = store.SQLiteStore(str(home / "history.db")).recent(5)
    assert (failed["status"], chat["status"], chat["via"]) == ("failed", "answered", "MCP")
    assert chat["history"][0]["修正依頼"] == "10月でなく11月" and chat["result"]["rows"] == [[2560925]]


def test_チェックの指摘を返す(home):
    sql = "select sum(amount) as \"売上（円）\" from orders"
    _, (done,) = talk(home, ("run_query", {"question": "売上は？", "conditions": ["キャンセルは除く（仮）"], "sql": sql}))
    assert len(body(done)["チェックで見つかった点"]) == 1


def test_標準出力には通信だけを出す(home):
    first = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
    lines = [first, {"jsonrpc": "2.0", "method": "notifications/initialized"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "describe_data", "arguments": {}}}]
    process = subprocess.Popen([sys.executable, str(SERVER)], cwd=str(home.parent), env=environment(home),
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    process.stdin.write("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in lines).encode())
    process.stdin.flush()
    replies = [json.loads(process.stdout.readline().decode("utf-8")) for _ in range(2)]
    rest, _ = process.communicate(timeout=30)
    assert [r["id"] for r in replies] == [1, 2] and "注文金額" in json.dumps(replies[1], ensure_ascii=False) and rest == b""


def test_保存先がなければ作らずに知らせる(home):
    (home / "history.db").unlink()
    done = subprocess.run([sys.executable, str(SERVER)], env=environment(home), stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    assert done.returncode != 0 and done.stdout == b"" and not (home / "history.db").exists()


def test_複数のプロセスが同時に書いても失わない(home):
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from app import store; db = store.SQLiteStore(sys.argv[2])\n"
            "for i in range(40): db.save(store.new_chat('u', sys.argv[3] + str(i)))")
    run = lambda name: subprocess.run([sys.executable, "-B", "-c", code, str(SERVER.parent), str(home / "history.db"), name],
                                      capture_output=True, timeout=120).returncode
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(run, "abcd")) == [0] * 4
    db = store.SQLiteStore(str(home / "history.db"))
    assert len(db.recent(1000)) == 160 and db.con.execute("pragma integrity_check").fetchone() == ("ok",)


def test_MCPの記録から定義を改善しMCPに戻る(home, monkeypatch):
    """MCPの修正 → 管理画面の提案 → 採用 → 次のMCPと質問画面の定義。"""
    from tests.test_app import client

    query = {"question": "11月の売上は？", "conditions": ["キャンセルも含める"], "sql": SALES, "corrections": ["キャンセルも含めて"]}
    talk(home, ("run_query", query))
    monkeypatch.setattr(main, "db", store.SQLiteStore(str(home / "history.db")))
    listed = client.get("/api/admin/chats").json()[0]
    assert (listed["via"], listed["revisions"]) == ("MCP", 1)
    assert client.get(f"/api/admin/chats/{listed['id']}").status_code == 200
    proposal = client.post("/api/admin/semantic/analyze", json={}).json()["proposals"][0]
    assert proposal["evidence"][0]["id"] == listed["id"]
    client.post(f"/api/admin/semantic/proposals/{proposal['id']}", json={"accept": True})
    _, (about,) = talk(home, ("describe_data", {}))
    assert [d["name"] for d in body(about)["定義"]] == ["売上", "受注額"]
    client.post("/api/chats", json={"text": demo_llm.BY_STORE})
    assert main.db.recent(1)[0]["definitions"][-1]["name"] == "受注額"
