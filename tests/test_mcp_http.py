"""ログイン付きのMCP。公式SDKのクライアントと、認可を破ろうとする操作の両方で試す。"""
import asyncio
import base64
import hashlib
import json
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.auth import AuthorizationCodeResult, OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import OAuthClientMetadata
from test_groups import (ADMIN, LEAD, MEMBER, ORDERS, OTHER, PASSWORD, STOCK, admin, ai, answered, browser, built, clean, db, group, join, later, lead,  # noqa: F401
                         login, make, member, post, register, sales, tables)

from app import accounts, groups, main, marts, mcp_http, warehouse

BASE, BACK, VERIFIER = "https://app.example.com", "http://localhost:53211/callback", "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
JSON = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def installed(db):
    """入口を足した状態。呼ぶと作り直す。終わったら外す。"""
    routes = list(main.app.router.routes)

    def again():
        main.app.router.routes[:] = routes
        mcp_http.install(main.app, BASE)
    again()
    yield again
    main.app.router.routes[:] = routes
    main.app.state._state.pop("mcp")


@pytest.fixture
def server(installed):
    with TestClient(main.app, base_url=BASE, follow_redirects=False) as client:
        yield client


def enroll(server, *uris, **more):
    r = server.post("/register", json={"client_name": "Claude Code", "redirect_uris": list(uris or [BACK]), "token_endpoint_auth_method": "none", **more})
    return r.json()["client_id"] if r.status_code == 201 else r


def authorize(server, known, **more):
    asked = {"client_id": known, "redirect_uri": BACK, "response_type": "code", "code_challenge": CHALLENGE, "code_challenge_method": "S256", "state": "s1",
             "resource": f"{BASE}/mcp", **more}
    return server.get("/authorize", params={k: v for k, v in asked.items() if v is not None})


def approve(server, person, client_id, allow=True, **more):
    """許可の画面を通し、戻り先に付いた値を返す。"""
    token = authorize(server, client_id, **more).headers["location"].rsplit("/", 1)[1]
    return {k: v[0] for k, v in parse_qs(urlsplit(post(person, "/api/connect/answer", {"token": token, "allow": allow})["url"]).query).items()}


def exchange(server, client_id, code, **more):
    return server.post("/token", data={"grant_type": "authorization_code", "client_id": client_id, "code": code, "redirect_uri": BACK, "code_verifier": VERIFIER,
                                       "resource": f"{BASE}/mcp", **more})


def renew(server, client_id, token):
    return server.post("/token", data={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": token})


def connect(server, person):
    client_id = enroll(server)
    return client_id, exchange(server, client_id, approve(server, person, client_id)["code"]).json()


def raw(server, token="", name="describe_data", arguments=None, **headers):
    sent = {**JSON, **({"Authorization": f"Bearer {token}"} if token else {}), "MCP-Protocol-Version": "2025-06-18", **headers}
    return server.post("/mcp", headers=sent, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}})


def call(server, token, name="describe_data", **arguments):
    r = raw(server, token, name, arguments)
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    text = result["content"][0]["text"]
    return text if result.get("isError") else json.loads(text)


def query(server, token, sql):
    return call(server, token, "run_query", question="教えて", conditions=["キャンセルを除く"], sql=sql)


# --- 起動の条件

@pytest.mark.parametrize("env, mode, reason", [
    ({"MCP_HTTP": "on"}, "local", "AUTH_MODE"), ({"MCP_HTTP": "on"}, "iap", "AUTH_MODE"), ({"MCP_HTTP": "yes"}, "login", "on か off"), ({"MCP_HTTP": "on"}, "login", "PUBLIC_URL"),
    *(({"MCP_HTTP": "on", "PUBLIC_URL": u}, "login", "PUBLIC_URL") for u in ("http://example.com", "https://example.com/", "https://a@example.com", "http://127.0.0.1:1"))])
def test_危ない設定では入口を開かない(env, mode, reason):
    with pytest.raises(RuntimeError, match=reason):
        mcp_http.choose(env, mode)


def test_設定しなければ入口はない(db, admin):
    assert mcp_http.choose({}, "login") == mcp_http.choose({"MCP_HTTP": "off"}, "local") == ""
    for path in ("/mcp", "/authorize", "/.well-known/oauth-authorization-server", "/connect", "/api/connect"):
        assert admin.get(path).status_code == 404
    assert admin.get("/api/me").json()["mcp"] is False


# --- 公式のクライアントで、つなぐところから

class Memory:
    tokens = client = None

    async def get_tokens(self):
        return self.tokens

    async def set_tokens(self, tokens):
        self.tokens = tokens

    async def get_client_info(self):
        return self.client

    async def set_client_info(self, client):
        self.client = client


def official(person, *calls):
    """公式SDKのクライアントが、見つける・登録する・許可を得る・呼ぶ、を自分で行う。"""
    async def go():
        back = {}

        async def visit(url):
            found = await web.get(url, follow_redirects=False)
            token = found.headers["location"].rsplit("/", 1)[1]
            back.update({k: v[0] for k, v in parse_qs(urlsplit(post(person, "/api/connect/answer", {"token": token, "allow": True})["url"]).query).items()})

        async def returned():
            return AuthorizationCodeResult(code=back["code"], state=back["state"], iss=back["iss"])
        way = httpx2.ASGITransport(app=main.app)
        oauth = OAuthClientProvider(f"{BASE}/mcp", OAuthClientMetadata(client_name="Claude Code", redirect_uris=[BACK]), Memory(), visit, returned)
        async with httpx2.AsyncClient(transport=way) as web, httpx2.AsyncClient(transport=way, auth=oauth) as http:
            async with Client(streamable_http_client(f"{BASE}/mcp", http_client=http)) as client:
                names = [t.name for t in (await client.list_tools()).tools]
                return names, [(await client.call_tool(n, a)) for n, a in calls]

    async def whole():
        async with mcp_http.running(main.app):
            return await go()
    return asyncio.run(whole())


def test_権限の違う2人が公式のクライアントからつなぐと見える範囲が違う(admin, member, installed):
    other = join(admin, group(admin, "物流", "inventory", "stores"), OTHER)
    ask = {"question": "多いのは？", "conditions": ["全部"], "sql": ORDERS}
    names, (about, sold, stock) = official(member, ("describe_data", {}), ("run_query", ask), ("run_query", {**ask, "sql": STOCK}))
    assert names == ["describe_data", "run_query"] and "ordered_at" in about.content[0].text and clean(about.content[0].text)
    assert not sold.is_error and stock.is_error and clean(stock.content[0].text)
    installed()
    _, (about, sold, stock) = official(other, ("describe_data", {}), ("run_query", ask), ("run_query", {**ask, "sql": STOCK}))
    assert "stock_qty" in about.content[0].text and "ordered_at" not in about.content[0].text and sold.is_error and not stock.is_error


# --- 見つけ方と画面

def test_入口の説明を公開しトークンがなければ場所を教える(server):
    r = raw(server)
    assert r.status_code == 401 and f'resource_metadata="{BASE}/.well-known/oauth-protected-resource/mcp"' in r.headers["www-authenticate"]
    about = server.get("/.well-known/oauth-protected-resource/mcp").json()
    assert about["resource"] == f"{BASE}/mcp" and about["authorization_servers"] == [BASE]
    found = server.get("/.well-known/oauth-authorization-server").json()
    assert found["issuer"] == BASE and found["code_challenge_methods_supported"] == ["S256"] and found["authorization_response_iss_parameter_supported"] is True
    assert found["token_endpoint_auth_methods_supported"] == ["none"]


def test_許可の画面に接続元と戻り先を出しログインしていなければ先にログインさせる(server, member):
    where = authorize(server, enroll(server, client_name="Claude\u202e Code\n\x00" + "x" * 200)).headers["location"]
    path = urlsplit(where).path
    r = browser().get(path)
    assert r.status_code == 303 and r.headers["location"] == f"/login?next={path}"
    assert login(browser(), MEMBER, next=path).json()["next"] == path
    assert member.get(path).status_code == 200 and member.get(path).headers["x-frame-options"] == "DENY"
    shown = post(member, "/api/connect/ask", {"token": path.rsplit("/", 1)[1]})
    assert shown["to"] == "localhost:53211" and shown["user"] == MEMBER and shown["name"].startswith("Claude Code x") and len(shown["name"]) == 60
    post(browser(), "/api/connect/answer", {"token": path.rsplit("/", 1)[1], "allow": True}, 401)
    assert member.post("/api/connect/answer", json={"token": "x", "allow": True}, headers={"X-Requested-With": ""}).status_code == 403


def test_断れば戻り先に伝え同じ画面では答え直せない(server, member):
    client_id = enroll(server)
    assert approve(server, member, client_id, allow=False) == {"error": "access_denied", "state": "s1", "iss": BASE}
    token = authorize(server, client_id).headers["location"].rsplit("/", 1)[1]
    post(member, "/api/connect/answer", {"token": token, "allow": True}), post(member, "/api/connect/answer", {"token": token, "allow": True}, 409)


# --- 登録と許可の求めを破る

@pytest.mark.parametrize("uri", ["https://evil.example.com/callback", "http://evil.example.com/callback", "https://claude.ai/api/mcp/auth_callback", "myapp://callback",
                                 "javascript:alert(1)", "http://localhost@evil.example.com/", "http://user@localhost/callback", "http://localhost.evil.example.com/", "http://localhost/#x"])
def test_自分のPCに戻らない接続元は登録できない(server, uri):
    assert enroll(server, uri).status_code == 400 and enroll(server, BACK, uri).status_code == 400


def test_登録は数を絞り秘密の値を持たせない(server, db, monkeypatch):
    r = server.post("/register", json={"redirect_uris": [BACK], "client_uri": "https://evil.example.com", "logo_uri": "https://evil.example.com/x.png"}).json()
    assert "client_secret" not in r and r["token_endpoint_auth_method"] == "none" and "logo_uri" not in r
    monkeypatch.setattr(mcp_http, "MAX_REGISTER", 3)
    assert isinstance(enroll(server), str) and isinstance(enroll(server), str) and enroll(server).status_code == 400


@pytest.mark.parametrize("change", [{"redirect_uri": "https://evil.example.com/callback"}, {"redirect_uri": "http://localhost:53211/other"}, {"redirect_uri": "http://127.0.0.1:53211/callback"},
                                    {"redirect_uri": None}, {"client_id": "no-such-client"}])
def test_登録と違う戻り先へは移さない(server, change):
    r = authorize(server, enroll(server), **change)
    assert r.status_code == 400 and "location" not in r.headers


def test_戻り先のポートだけは変わってよい(server, member):
    client_id, other = enroll(server), "http://localhost:60000/callback"
    code = approve(server, member, client_id, redirect_uri=other)["code"]
    assert exchange(server, client_id, code).status_code == 400  # 許可のときと違う
    assert exchange(server, client_id, code, redirect_uri=other).status_code == 200


@pytest.mark.parametrize("change, error", [({"resource": "https://other.example.com/mcp"}, "invalid_target"), ({"code_challenge_method": "plain"}, "invalid_request"),
                                           ({"code_challenge": "short"}, "invalid_request"), ({"code_challenge": None}, "invalid_request"), ({"response_type": "token"}, "unsupported_response_type")])
def test_別の宛先やPKCEのない求めは断る(server, change, error):
    where = authorize(server, enroll(server), **change).headers["location"]
    assert where.startswith(BACK) and parse_qs(urlsplit(where).query)["error"] == [error]


# --- コードとトークン

def test_PKCEや接続元が合わなければトークンを出さない(server, member):
    client_id = enroll(server)
    code = approve(server, member, client_id)["code"]
    for change in ({"code_verifier": "w" * 64}, {"code_verifier": ""}, {"client_id": enroll(server)}, {"redirect_uri": "http://localhost:1/callback"}):
        assert exchange(server, **{"client_id": client_id, "code": code} | change).status_code == 400, change
    assert exchange(server, client_id, code).status_code == 200


def test_認可コードを使い回すとできた接続ごと止まる(server, member):
    client_id = enroll(server)
    code = approve(server, member, client_id)["code"]
    token = exchange(server, client_id, code).json()["access_token"]
    assert raw(server, token).status_code == 200
    assert exchange(server, client_id, code).json()["error"] == "invalid_grant" and raw(server, token).status_code == 401


def test_期限が切れたコードとトークンは使えない(server, member, monkeypatch):
    client_id = enroll(server)
    code = approve(server, member, client_id)["code"]
    _, tokens = connect(server, member)
    with monkeypatch.context() as m:
        later(m, timedelta(minutes=3))
        assert exchange(server, client_id, code).status_code == 400
    with monkeypatch.context() as m:
        later(m, timedelta(minutes=59))
        assert raw(server, tokens["access_token"]).status_code == 200
    with monkeypatch.context() as m:
        later(m, timedelta(minutes=61))
        assert raw(server, tokens["access_token"]).status_code == 401
        assert renew(server, _, tokens["refresh_token"]).status_code == 200
    with monkeypatch.context() as m:
        later(m, timedelta(days=32))
        assert server.get("/connect").status_code == 303 and renew(server, _, tokens["refresh_token"]).status_code in (400, 401)


def test_更新用トークンは毎回替わり古いものが来たら接続を止める(server, member):
    client_id, first = connect(server, member)
    second = renew(server, client_id, first["refresh_token"]).json()
    assert raw(server, first["access_token"]).status_code == 401 and raw(server, second["access_token"]).status_code == 200
    assert renew(server, enroll(server), second["refresh_token"]).status_code == 400  # 別の接続元
    assert raw(server, second["access_token"]).status_code == 200
    assert renew(server, client_id, first["refresh_token"]).status_code == 400
    assert raw(server, second["access_token"]).status_code == 401 and renew(server, client_id, second["refresh_token"]).status_code == 400


def test_でたらめなトークンと更新用トークンと画面のCookieでは呼べない(server, db, member):
    _, tokens = connect(server, member)
    grant = tokens["access_token"].split(".")[0]
    for bad in ("x", ".", grant, grant + ".", grant + ".x", tokens["refresh_token"], tokens["access_token"][:-1], member.cookies["ai_analytics_session"]):
        assert raw(server, bad).status_code == 401, bad
    assert raw(member).status_code == 401 and raw(server, "", Cookie=f"ai_analytics_session={member.cookies['ai_analytics_session']}").status_code == 401
    assert server.post(f"/mcp?access_token={tokens['access_token']}", headers=JSON, json={}).status_code == 401
    # 逆に、MCPのトークンでは画面を使えない
    for headers in ({"Authorization": f"Bearer {tokens['access_token']}"}, {"Cookie": f"ai_analytics_session={tokens['access_token']}"}):
        assert server.get("/api/me", headers=headers).status_code == 401


def test_別の宛先向けのトークンは受け付けない(server, db, member):
    _, tokens = connect(server, member)
    key = tokens["access_token"].split(".")[0]
    db.atomic(lambda tx: tx.put("mcp_grant", key, {**tx.get("mcp_grant", key), "resource": "https://other.example.com/mcp"}))
    assert raw(server, tokens["access_token"]).status_code == 401


def test_値はハッシュだけを保存する(server, db, member):
    client_id = enroll(server)
    code = approve(server, member, client_id)["code"]
    tokens = exchange(server, client_id, code).json()
    kept = json.dumps([db.atomic(lambda tx: tx.find(k)) for k in ("mcp_client", "mcp_ask", "mcp_code", "mcp_grant")])
    assert not any(secret in kept for secret in (code, tokens["access_token"], tokens["refresh_token"], tokens["access_token"].split(".")[1]))


@pytest.mark.parametrize("headers, code", [({"Origin": "https://evil.example.com"}, 403), ({"Origin": "null"}, 403), ({"Host": "evil.example.com"}, 421), ({"Origin": BASE}, 200)])
def test_OriginとHostを確かめる(server, member, headers, code):
    _, tokens = connect(server, member)
    assert raw(server, tokens["access_token"], **headers).status_code == code


# --- 権限

def test_見られない表のSQLは断り本人の記録に残す(server, db, member, ai):
    _, tokens = connect(server, member)
    token = tokens["access_token"]
    assert query(server, token, ORDERS)["結果"]["rows"]
    for sql in (STOCK, "drop table orders", "select * from duckdb_tables()", 'with "demo.main.inventory" as (select 1) select * from demo.main.inventory'):
        found = query(server, token, sql)
        assert isinstance(found, str) and clean(found)
    kept = db.recent(10)
    me = db.get_auth("user", MEMBER)["id"]
    assert {(c["user"], c["who"], c["via"]) for c in kept} == {(me, MEMBER, "MCP")} and [c["status"] for c in kept].count("answered") == 1
    assert next(c for c in kept if c["status"] == "answered")["tables"] == ["orders"] and member.get("/api/chats").json() == []


def test_マートは元の表を全部見られる人にだけ教え読ませる(server, db, member, ai):
    known = [{"name": n, "description": "説明", "grain": ["category"], "sql": s, "tables": t} for n, s, t in (("mart_a", ORDERS, ["orders"]), ("mart_b", STOCK, ["inventory"]))]
    db.put_setting(marts.KEY, {"marts": known})
    _, tokens = connect(server, member)
    about = json.dumps(call(server, tokens["access_token"]), ensure_ascii=False)
    assert "mart_a" in about and "mart_b" not in about
    assert query(server, tokens["access_token"], "select * from mart_a")["結果"]["rows"]
    assert isinstance(query(server, tokens["access_token"], "select * from mart_b"), str)


def test_権限の変更とグループから外したことが次の呼び出しから効く(server, admin, sales, member):
    _, tokens = connect(server, member)
    token = tokens["access_token"]
    tables(admin, sales, "営業", "orders", "inventory")
    assert query(server, token, STOCK)["結果"]["rows"]
    tables(admin, sales, "営業", "orders")
    assert isinstance(query(server, token, STOCK), str) and clean(call(server, token))
    post(admin, f"/api/groups/{sales}/drop", {"email": MEMBER})
    for found in (call(server, token), query(server, token, ORDERS), query(server, token, "select 1 as x")):
        assert found.endswith(groups.NOTHING)


@pytest.mark.parametrize("how", ["delete", "reset"])
def test_削除と再設定で次の呼び出しから止まり登録し直しても戻らない(server, admin, sales, member, how):
    client_id, tokens = connect(server, member)
    waiting = enroll(server)
    code = approve(server, member, waiting)["code"]
    link = make(admin, how).json()
    if how == "reset":
        assert raw(server, tokens["access_token"]).status_code == 200  # リンクを作っただけでは変わらない
        again = browser()
        register(again, link["token"])
    else:
        assert raw(server, tokens["access_token"]).status_code == 401
        again = join(admin, sales, MEMBER)
    assert raw(server, tokens["access_token"]).status_code == 401
    assert renew(server, client_id, tokens["refresh_token"]).status_code == 400 and exchange(server, waiting, code).status_code == 400
    assert again.get("/api/connect").json()["items"] == []


# --- 一覧と解除

def test_自分の接続だけを見て解除できる(server, member, lead):
    (_, mine), (_, keep), (_, hers) = connect(server, member), connect(server, member), connect(server, lead)
    found = member.get("/api/connect").json()
    assert found["url"] == f"{BASE}/mcp" and [i["name"] for i in found["items"]] == ["Claude Code"] * 2
    assert mine["access_token"].split(".")[0] not in json.dumps(found)
    other = lead.get("/api/connect").json()["items"][0]["id"]
    assert len(post(member, "/api/connect/cut", {"id": other})["items"]) == 2 and raw(server, hers["access_token"]).status_code == 200
    first = accounts.digest(mine["access_token"].split(".")[0])
    assert len(post(member, "/api/connect/cut", {"id": first})["items"]) == 1
    assert raw(server, mine["access_token"]).status_code == 401 and raw(server, keep["access_token"]).status_code == 200


def test_Claude_Codeの側からも解除できる(server, member):
    client_id, tokens = connect(server, member)
    assert server.post("/revoke", data={"client_id": enroll(server), "token": tokens["access_token"]}).status_code == 200
    assert raw(server, tokens["access_token"]).status_code == 200  # 別の接続元からは止められない
    assert server.post("/revoke", data={"client_id": client_id, "token": tokens["refresh_token"]}).status_code == 200
    assert raw(server, tokens["access_token"]).status_code == 401
