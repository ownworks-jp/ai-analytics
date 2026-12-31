"""ログイン。SQLiteと、模擬のFirestoreの両方で同じことを確かめる。実際のFirestore・Google・Microsoftにはつながない。"""
import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

os.environ.update(LLM_MODE="demo", SQLITE_PATH=":memory:", AUTH_MODE="local")

import pytest
from fastapi.testclient import TestClient
from oidc_provider import TENANT, Provider

from app import accounts, auth, demo_llm, main, sso, store

CODE, PASSWORD = "setup-code-for-tests-0001", "correct horse battery"
ADMIN, MEMBER = "admin@example.com", "member@example.com"
HEADERS = {"X-Requested-With": "ai-analytics-demo"}


class FakeFirestore:
    """FirestoreStore が使う操作だけの模擬。割り込みは再現しない。"""

    def __init__(self):
        self.docs = {}
        self._client = self

    FieldFilter = staticmethod(lambda field, op, value: (field, op, value))

    @staticmethod
    def transactional(run):
        return run

    def transaction(self):
        return SimpleNamespace(set=lambda ref, data: ref.set(data), delete=lambda ref: ref.delete())

    def document(self, name):
        assert "/" not in name
        snapshot = lambda: SimpleNamespace(exists=name in self.docs, get=lambda k, d=self.docs.get(name): d[k], reference=ref)
        ref = SimpleNamespace(get=lambda transaction=None: snapshot(), set=lambda data: self.docs.__setitem__(name, data),
                              delete=lambda: self.docs.pop(name, None))
        return ref

    def where(self, filter):
        field, op, value = filter
        match = lambda d: d[field] == value if op == "==" else d[field] is not None and d[field] < value
        def query(names, by=None, most=None):
            chosen = lambda: sorted(names(), key=lambda n: self.docs[n][by], reverse=True)[:most] if by else names()[:most]
            return SimpleNamespace(stream=lambda transaction=None: [self.document(n).get() for n in chosen()], limit=lambda n: query(names, by, n),
                                   order_by=lambda field, direction: query(names, field, most))
        return query(lambda: [n for n, d in self.docs.items() if match(d)])


@pytest.fixture(params=["sqlite", "firestore"])
def db(request, monkeypatch):
    if request.param == "sqlite":
        found = store.SQLiteStore(":memory:")
    else:
        found = store.FirestoreStore.__new__(store.FirestoreStore)
        found.auth = found.fs = FakeFirestore()
        found.settings, found.chats, found.board_docs = (FakeFirestore() for _ in range(3))
        found.board_docs.stream = lambda: [found.board_docs.document(n).get() for n in found.board_docs.docs]
        found.fs.Query = SimpleNamespace(DESCENDING="d")
        newest = lambda n: [found.chats.document(k).get() for k, _ in sorted(found.chats.docs.items(), key=lambda x: x[1]["created_at"], reverse=True)[:n]]
        found.chats.order_by = lambda *_, **__: SimpleNamespace(limit=lambda n: SimpleNamespace(stream=lambda: newest(n)))
    monkeypatch.setitem(main.app.state._state, "db", found)
    monkeypatch.setattr(main, "db", found)
    monkeypatch.setattr(auth, "MODE", "login")
    monkeypatch.setattr(accounts, "SETUP_CODE", CODE)
    monkeypatch.setattr(accounts, "ADMINS", {ADMIN})
    monkeypatch.setattr(sso, "clients", {})
    return found


def browser(**more):
    return TestClient(main.app, base_url="https://app.example.com", headers=HEADERS, follow_redirects=False, **more)


def register(client, token, email="", password=PASSWORD):
    return client.post("/api/auth/register", json={"token": token, "email": email, "password": password})


def login(client, email, password=PASSWORD, **more):
    return client.post("/api/auth/login", json={"email": email, "password": password, **more})


@pytest.fixture
def admin(db):
    client = browser()
    assert register(client, CODE, ADMIN).status_code == 200
    return client


def make(admin, kind, email=MEMBER, **more):
    return admin.post(f"/api/admin/users/{kind}", json={"email": email, **more})


@pytest.fixture
def member(admin):
    client = browser()
    assert register(client, make(admin, "invite").json()["token"]).status_code == 200
    return client


def later(monkeypatch, ahead):
    real = accounts.at
    monkeypatch.setattr(accounts, "at", lambda more=timedelta(): real(ahead + more))


# --- 起動の条件

@pytest.mark.parametrize("env, reason", [
    ({}, "AUTH_MODE"), ({"AUTH_MODE": "on"}, "AUTH_MODE"), ({"IAP_AUDIENCE": "x"}, "AUTH_MODE"), ({"AUTH_MODE": "iap"}, "IAP_AUDIENCE"),
    ({"AUTH_MODE": "login", "SETUP_CODE": "short"}, "SETUP_CODE"),
    *(({"AUTH_MODE": "local", name: "x"}, "クラウド") for name in auth.CLOUD)])
def test_危ない設定では起動しない(env, reason):
    with pytest.raises(RuntimeError, match=reason):
        auth.choose(env)


def test_手元用は外からの接続を拒む():
    ok = {"base_url": "http://localhost", "client": ("127.0.0.1", 1)}
    assert TestClient(main.app, **ok).get("/api/me").json()["login"] is False
    for bad in ({**ok, "client": ("203.0.113.5", 1)}, {**ok, "base_url": "http://evil.example.com"}):
        assert TestClient(main.app, **bad).get("/api/me").status_code == 403
    assert TestClient(main.app, **ok).get("/login").status_code == 404


# --- 入口

def routes(found):
    for route in found:
        if hasattr(route, "methods"):
            yield from ((method, route.path) for method in route.methods - {"HEAD"})
        else:  # include_router で足した分
            yield from routes(getattr(route, "routes", None) or route.original_router.routes)


def test_ログインなしで開ける入口は決めたものだけ(db):
    every = set(routes(main.app.routes))
    assert ("POST", "/api/chats") in every and ("GET", "/api/admin/users") in every
    opened = set()
    for method, path in every:
        url = path.replace("{provider}", "google").replace("{name}", "common.js").replace("{chat_id}", "x").replace("{proposal_id}", "x")
        answer = browser().request(method, url, json={} if method == "POST" else None)
        if answer.status_code not in (401, 303):
            opened.add((method, path))
        if method == "POST":  # 書き込みは、画面からの印がなければすべて拒む
            assert TestClient(main.app).post(url, json={}).status_code == 403, path
    assert opened == {
        ("GET", "/login"), ("GET", "/join"), ("GET", "/api/auth/providers"), ("POST", "/api/auth/login"), ("POST", "/api/auth/logout"),
        ("POST", "/api/auth/link"), ("POST", "/api/auth/register"), ("POST", "/api/auth/sso/{provider}"), ("GET", "/auth/callback/{provider}"),
        ("GET", "/assets/{name}"), ("GET", "/assets/vendor/{name}")}
    assert browser().get("/admin").headers["location"] == "/login?next=/admin"


def test_利用者は管理用の入口を使えない(member):
    for method, path in set(routes(main.app.routes)):
        if path == "/admin" or path.startswith("/api/admin/"):
            url = path.replace("{chat_id}", "x").replace("{proposal_id}", "x")
            assert member.request(method, url, json={"email": ADMIN, "accept": True} if method == "POST" else None).status_code == 403, path
    assert member.get("/").status_code == 200 and member.get("/api/me").json()["admin"] is False


def test_他人のやり取りを進められない(admin, member):
    chat = admin.post("/api/chats", json={"text": demo_llm.BY_STORE}).json()
    assert member.post(f"/api/chats/{chat['id']}/confirm", json={}).status_code == 404
    assert member.post(f"/api/chats/{chat['id']}/revise", json={"text": "x"}).status_code == 404
    assert admin.post(f"/api/chats/{chat['id']}/confirm", json={}).json()["status"] == "answered"


# --- 登録

def test_最初の管理者にはコードと決めたメールの両方が要る(db):
    assert register(browser(), "wrong-code-wrong-code", ADMIN).status_code == 400
    assert register(browser(), CODE, "other@example.com").status_code == 400
    assert register(browser(), CODE, "").status_code == 400
    first = browser()
    assert register(first, CODE, " Admin@Example.com ").status_code == 200
    assert first.get("/admin").status_code == 200
    assert register(browser(), CODE, ADMIN).status_code == 400  # 1回だけ


def test_コードを新しくすれば締め出された管理者が戻れる(admin, monkeypatch):
    monkeypatch.setattr(accounts, "SETUP_CODE", "another-setup-code-0002")
    client = browser()
    assert register(client, "another-setup-code-0002", ADMIN, "a brand new password").status_code == 200
    assert client.get("/admin").status_code == 200 and admin.get("/").status_code == 303


def test_招待は1回だけで期限があり招待したメールにしか使えない(admin, monkeypatch):
    token = make(admin, "invite").json()["token"]
    assert admin.post("/api/auth/link", json={"token": token}).json() == {"kind": "invite", "email": MEMBER}
    assert register(browser(), token, password="short").status_code == 422
    client = browser()
    assert register(client, token, "other@example.com").status_code == 200
    assert client.get("/api/me").json()["user"] == MEMBER
    assert register(browser(), token).status_code == 400
    assert make(admin, "invite").status_code == 400  # 登録済み
    assert make(admin, "invite", "not-mail").status_code == 400
    old = make(admin, "invite", "new@example.com").json()["token"]
    new = make(admin, "invite", "new@example.com").json()["token"]
    assert register(browser(), old).status_code == 400  # 作り直すと前のものは無効
    later(monkeypatch, timedelta(days=4))
    assert register(browser(), new).status_code == 400


def test_同じリンクを同時に使っても1人だけ(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "SETUP_CODE", CODE)
    monkeypatch.setattr(accounts, "ADMINS", {ADMIN})
    stores = [store.SQLiteStore(str(tmp_path / "x.db")) for _ in range(4)]  # 別々の接続

    def use(db):
        try:
            return bool(accounts.register(db, accounts.digest(CODE), ADMIN, PASSWORD))
        except accounts.Refused:
            return False
    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(use, stores)) == [False, False, False, True]


def test_再設定すると前のパスワードとセッションが使えない(admin, member, monkeypatch):
    token = make(admin, "reset").json()["token"]
    assert member.get("/").status_code == 200  # 作っただけでは変わらない
    client = browser()
    assert register(client, token, password="a brand new password").status_code == 200
    assert member.get("/api/me").status_code == 401
    assert login(browser(), MEMBER).status_code == 401 and login(browser(), MEMBER, "a brand new password").status_code == 200
    assert client.get("/api/me").json()["admin"] is False
    assert register(browser(), token).status_code == 400
    assert make(admin, "reset", "none@example.com").status_code == 400
    token = make(admin, "reset").json()["token"]
    later(monkeypatch, timedelta(days=2))
    assert register(browser(), token).status_code == 400


# --- 削除

def test_削除した人は次の操作から使えない(admin, member):
    old = make(admin, "reset").json()["token"]
    assert [u["email"] for u in make(admin, "delete").json()] == [ADMIN]
    assert member.get("/").status_code == 303 and member.post("/api/chats", json={"text": "x"}).status_code == 401
    assert login(browser(), MEMBER).status_code == 401 and register(browser(), old).status_code == 400
    assert register(browser(), make(admin, "invite").json()["token"]).status_code == 200
    assert member.get("/api/me").status_code == 401  # 同じメールで登録し直しても、前のセッションは戻らない


def test_最後の管理者は消せず消した管理者の招待も残らない(admin):
    assert make(admin, "delete", ADMIN).status_code == 400
    second = browser()
    register(second, make(admin, "invite", "second@example.com", role="admin").json()["token"])
    left = make(second, "invite", "third@example.com", role="admin").json()["token"]
    assert make(admin, "delete", "second@example.com").status_code == 200
    assert register(browser(), left).status_code == 400 and second.get("/admin").status_code == 303


# --- ログイン

def test_ログインのたびにセッションを作り直しログアウトで消す(admin, monkeypatch):
    client = browser()
    answer = login(client, ADMIN, next="/admin")
    cookie = answer.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" in cookie and "max-age=43200" in cookie
    first = client.cookies[auth.COOKIE]
    login(client, ADMIN)
    second = client.cookies[auth.COOKIE]
    assert first != second
    assert browser(cookies={auth.COOKIE: first}).get("/").status_code == 303
    client.post("/api/auth/logout", json={})
    assert browser(cookies={auth.COOKIE: second}).get("/").status_code == 303
    login(client, ADMIN)
    later(monkeypatch, timedelta(hours=13))
    assert client.get("/api/me").status_code == 401


def test_手元のhttpではSecureを付けない(admin):
    client = TestClient(main.app, base_url="http://localhost:8096", headers=HEADERS)
    assert "secure" not in login(client, ADMIN).headers["set-cookie"].lower()


@pytest.mark.parametrize("path, going", [("/admin", "/admin"), ("https://evil.example.com", "/"), ("//evil.example.com", "/"),
                                         ("/\\evil.example.com", "/"), ("javascript:alert(1)", "/")])
def test_行き先は自分の画面だけ(admin, path, going):
    assert login(browser(), ADMIN, next=path).json()["next"] == going


def test_続けて失敗すると止まり登録の有無は分からない(admin, monkeypatch):
    seen = {}
    for email in (ADMIN, "nobody@example.com"):
        answers = [login(browser(), email, "wrong password") for _ in range(21)]
        seen[email] = [(a.status_code, a.text) for a in answers]
        assert [a.status_code for a in answers] == [401] * 20 + [429]
    assert seen[ADMIN] == seen["nobody@example.com"]
    assert login(browser(), ADMIN).status_code == 429  # 止まっている間は正しくても入れない
    assert admin.get("/").status_code == 200  # ログイン中の人は止めない
    later(monkeypatch, timedelta(minutes=16))
    assert login(browser(), ADMIN).status_code == 200


def test_ほかの人がわざと失敗しても前に入れた端末からは入れる(admin):
    for _ in range(21):
        login(browser(), ADMIN, "wrong password")
    assert login(browser(), ADMIN).status_code == 429 and login(admin, ADMIN).status_code == 200
    assert [login(admin, ADMIN, "wrong password").status_code for _ in range(6)] == [401] * 5 + [429]  # その端末でも、間違え続ければ止まる


def test_端末の値は別の人と再設定のあとには効かない(db, admin, member):
    device = admin.cookies["ai_analytics_device"]
    tries = lambda email, value: [login(browser(cookies={"ai_analytics_device": value}), email, "wrong password").status_code for _ in range(6)]
    assert tries(MEMBER, device) == tries(MEMBER, "x") == [401] * 6  # 端末ごとの5回ではなく、全体の数え方になる
    mine = member.cookies["ai_analytics_device"]
    assert tries(MEMBER, mine)[-1] == 429 and browser(cookies={"ai_analytics_device": mine}).get("/api/me").status_code == 401
    make(admin, "reset")
    register(browser(), make(admin, "reset").json()["token"], password="another long password")
    assert tries(MEMBER, mine)[-1] == 401


def test_登録がなくても同じだけ計算する(admin, monkeypatch):
    calls, real = [], accounts.hash_password
    monkeypatch.setattr(accounts, "hash_password", lambda *a: calls.append(a) or real(*a))
    login(browser(), ADMIN, "wrong password")
    login(browser(), "nobody@example.com", "wrong password")
    assert len(calls) == 2


def test_秘密の値をそのまま保存しない(db, admin, member):
    token = make(admin, "invite", "new@example.com").json()["token"]
    saved = str(db.auth.docs) if hasattr(db, "auth") else str(db.con.execute("select * from auth").fetchall())
    for secret in (PASSWORD, CODE, token, admin.cookies[auth.COOKIE], member.cookies[auth.COOKIE]):
        assert secret not in saved


def test_前からある記録をそのまま使える(tmp_path):
    path = str(tmp_path / "history.db")
    con = sqlite3.connect(path)
    con.execute("create table chats (id text primary key, created_at text, status text, body text)")
    con.execute("create table settings (key text primary key, body text)")
    chat = store.new_chat("local-user", "前の質問")
    con.execute("insert into chats values (?, ?, ?, ?)", (chat["id"], chat["created_at"], chat["status"], json.dumps(chat)))
    con.commit()
    con.close()
    db = store.SQLiteStore(path)
    assert db.get(chat["id"]) == chat
    tables = lambda: {n for n, in db.con.execute("select name from sqlite_master where type = 'table'")}
    assert tables() == {"chats", "settings", "boards"}  # ログインを使わなければ、表も増えない
    assert accounts.everyone(db) == [] and "auth" in tables() and db.recent(9) == [chat]


# --- Google・Microsoft（模擬の提供元）

ENV = {"PUBLIC_URL": "https://app.example.com", "GOOGLE_CLIENT_ID": "gid", "GOOGLE_CLIENT_SECRET": "x",
       "MICROSOFT_CLIENT_ID": "mid", "MICROSOFT_CLIENT_SECRET": "x", "MICROSOFT_TENANT_ID": TENANT}


@pytest.fixture(scope="module")
def running():
    provider = Provider()
    yield provider
    provider.server.should_exit = True


@pytest.fixture
def idp(db, running, monkeypatch):
    running.claims, running.signer, running.alg = {}, running.key, "RS256"
    monkeypatch.setattr(sso, "clients", running.attach(sso.load(ENV)))
    monkeypatch.setattr(sso, "PUBLIC_URL", ENV["PUBLIC_URL"])
    monkeypatch.setattr(sso, "TENANT", TENANT)
    return running


def begin(client, name, **more):
    answer = client.post(f"/api/auth/sso/{name}", json=more)
    assert answer.status_code == 200, answer.text
    return answer.json()["url"]


def through(client, idp, name, **more):
    return client.get(idp.approve(begin(client, name, **more))).headers["location"]


@pytest.mark.parametrize("change, reason", [
    ({"GOOGLE_CLIENT_SECRET": ""}, "GOOGLE_CLIENT_SECRET"), ({"PUBLIC_URL": ""}, "PUBLIC_URL"), ({"PUBLIC_URL": "http://app.example.com"}, "PUBLIC_URL"),
    *(({"MICROSOFT_TENANT_ID": t}, "MICROSOFT_TENANT_ID") for t in ("", "common", "organizations", "consumers", sso.PERSONAL))])
def test_提供元の設定が足りなければ起動しない(change, reason):
    with pytest.raises(RuntimeError, match=reason):
        sso.load({**ENV, **change})


def test_提供元の決まった設定を読む():
    assert [c._server_metadata_url for c in sso.load(ENV).values()] == [
        "https://accounts.google.com/.well-known/openid-configuration",
        f"https://login.microsoftonline.com/{TENANT}/v2.0/.well-known/openid-configuration"]


def test_設定がなければボタンを出さない(db):
    assert sso.load({}) == {} and browser().get("/api/auth/providers").json() == []
    assert browser().post("/api/auth/sso/google", json={}).status_code == 404


@pytest.mark.parametrize("name", ["google", "microsoft"])
def test_招待から結び付けて次からログインできる(admin, idp, name):
    assert {p["id"] for p in browser().get("/api/auth/providers").json()} == {"google", "microsoft"}
    token = make(admin, "invite").json()["token"]
    client = browser()
    assert through(client, idp, name, token=token) == "/"
    assert client.get("/api/me").json()["user"] == MEMBER
    assert register(browser(), token).status_code == 400
    again = browser()
    assert through(again, idp, name, next="/admin") == "/admin" and again.get("/api/me").json()["user"] == MEMBER
    assert login(browser(), MEMBER, "").status_code == 401  # パスワードでは入れない
    make(admin, "delete")
    assert again.get("/api/me").status_code == 401
    assert through(browser(), idp, name) == "/login?error=unknown"


def test_初期設定から結び付ける(db, idp):
    assert through(browser(), idp, "google", token=CODE, email="other@example.com") == "/login?error=refused"
    client = browser()
    assert through(client, idp, "google", token=CODE, email=ADMIN) == "/" and client.get("/admin").status_code == 200


def test_招待されていない人と同じメールの人は入れない(admin, idp):
    idp.claims = {"email": ADMIN, "email_verified": True}  # 管理者と同じメールを名乗っても、結び付けない
    for name in ("google", "microsoft"):
        client = browser()
        assert through(client, idp, name) == "/login?error=unknown" and client.get("/").status_code == 303


def test_1つのアカウントを2人に結び付けない(admin, idp):
    through(browser(), idp, "google", token=make(admin, "invite").json()["token"])
    token = make(admin, "invite", "new@example.com").json()["token"]
    assert through(browser(), idp, "google", token=token) == "/login?error=refused"


def test_再設定でログイン方法が入れ替わる(admin, idp):
    client = browser()
    through(client, idp, "google", token=make(admin, "invite").json()["token"])
    assert register(browser(), make(admin, "reset").json()["token"]).status_code == 200
    assert client.get("/").status_code == 303 and through(browser(), idp, "google") == "/login?error=unknown"
    assert login(browser(), MEMBER).status_code == 200


@pytest.mark.parametrize("name, claims", [
    ("google", {"iss": "https://evil.example.com"}), ("google", {"aud": "other"}), ("google", {"exp": 1}), ("google", {"nonce": "other"}),
    ("google", {"nonce": None}), ("google", {"sub": None}), ("microsoft", {"tid": "99999999-2222-3333-4444-555555555555"}),
    ("microsoft", {"iss": "https://login.microsoftonline.com/99999999-2222-3333-4444-555555555555/v2.0"}),
    ("microsoft", {"tid": None}), ("microsoft", {"oid": None})])
def test_おかしなトークンを拒みリンクは残す(admin, idp, name, claims):
    token = make(admin, "invite").json()["token"]
    idp.claims = claims
    client = browser()
    assert through(client, idp, name, token=token) == "/login?error=failed" and client.get("/").status_code == 303
    idp.claims = {}
    assert through(client, idp, name, token=token) == "/"


def test_署名とstateと使い回しを確かめる(admin, idp):
    through(browser(), idp, "google", token=make(admin, "invite").json()["token"])
    failed = "/login?error=failed"
    idp.signer = idp.stranger
    assert through(browser(), idp, "google") == failed
    idp.signer = idp.key
    client = browser()
    back = idp.approve(begin(client, "google"))
    assert browser().get(back).headers["location"] == failed  # 始めたのと別のブラウザ
    state = parse_qs(urlsplit(back).query)["state"][0]
    assert client.get(back.replace(state, "other")).headers["location"] == failed
    assert client.get(back).headers["location"] == failed  # 失敗した流れは、やり直しになる
    back = idp.approve(begin(client, "google"))
    assert client.get(back.replace("/google", "/microsoft")).headers["location"] == failed
    back = idp.approve(begin(client, "google"))
    assert client.get(back).headers["location"] == "/" and client.get(back).headers["location"] == failed
    assert client.get("/auth/callback/google?error=access_denied").headers["location"] == failed
