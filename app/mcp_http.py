"""ログイン付きのMCPの入口（Streamable HTTP）。MCP_HTTP=on かつ AUTH_MODE=login のときだけ開く。
認可はOAuth 2.1（PKCE）。やり取りの検査は公式のSDKに任せ、ここには保存と、本人の許可を取るところだけを書く。
接続（grant）は1つの記録にまとめる。消せば、アクセストークンも更新用トークンもすぐ使えなくなる。どの値もハッシュだけを保存する。"""
import hmac
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from mcp.server.auth.handlers.metadata import MetadataHandler
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizeError, RefreshToken, RegistrationError, TokenError,
                                      construct_redirect_uri)
from mcp.server.auth.routes import build_metadata, cors_middleware
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import InvalidRedirectUriError, OAuthClientInformationFull, OAuthToken
from pydantic import BaseModel, Field
from starlette.routing import Route

from . import accounts, auth, groups, mcp_tools
from .accounts import digest

ASK, CODE, ACCESS, KEEP = timedelta(minutes=10), timedelta(minutes=2), timedelta(hours=1), timedelta(days=30)  # KEEP は、最後に更新してから
UNUSED, WINDOW, MAX_REGISTER = timedelta(hours=1), timedelta(minutes=15), 100  # 許可されない登録を残す時間と、登録できる数
MAX_ASKS = 10  # 1つの接続元が、同時に持てる許可待ち
LIMITS = ((60, 3600, "1時間に60回"), (200, 86400, "1日に200回"))  # 1人が run_query を呼べる回数
PAGE, AGAIN = (Path(__file__).parent / "static" / name for name in ("connect.html", "reconnect.html"))
GONE = "この許可の画面は使えません。期限切れか、すでに答えています。Claude Codeから、もう一度つないでください"


def choose(env, mode: str) -> str:
    """入口のURL。使わない設定なら空。"""
    wanted = env.get("MCP_HTTP", "")
    if wanted in ("", "off"):
        return ""
    if wanted != "on":
        raise RuntimeError("MCP_HTTP は on か off にしてください")
    if mode != "login":
        raise RuntimeError("MCP_HTTP=on は AUTH_MODE=login のときだけ使えます")
    base = env.get("PUBLIC_URL", "")
    if not re.fullmatch(r"https://[^/?#@\s]+|http://localhost(:\d+)?", base):
        raise RuntimeError("MCP_HTTP=on には PUBLIC_URL が必要です。https://example.com の形で、最後の / を付けずに書いてください")
    return base


def count(db, who: groups.Access) -> None:
    """1人の回数を保存先で数える。つなぎ直しても、サーバーが何台あっても、続きから数える。"""
    def change(tx):
        found = tx.get("mcp_use", who.id) or {}
        used = [u if u and u["until"] > accounts.at() else {"count": 0, "until": accounts.at(timedelta(seconds=length))}
                for u, (_, length, _) in zip(found.get("used") or [None] * len(LIMITS), LIMITS)]
        for u, (most, _, text) in zip(used, LIMITS):
            if u["count"] >= most:
                raise ToolError(f"集計できるのは{text}までです。しばらく待ってから、もう一度お試しください")
        tx.put("mcp_use", who.id, {"used": [{**u, "count": u["count"] + 1} for u in used], "expires_at": max(u["until"] for u in used)})
    db.atomic(change)


def unix(moment: str) -> int:
    return int(datetime.fromisoformat(moment).timestamp())


def loopback(uri) -> tuple | None:
    """自分のPCに戻るURLの、ポート以外。Claude Codeは毎回違うポートで待つので、ポートは比べない（RFC 8252 7.3）。"""
    u = urlsplit(str(uri))
    return (u.hostname, u.path, u.query) if u.scheme == "http" and u.hostname in auth.LOCAL_HOSTS and not u.username and not u.password and not u.fragment else None


class Client(OAuthClientInformationFull):
    def validate_redirect_uri(self, redirect_uri):
        if redirect_uri is None or not loopback(redirect_uri) or loopback(redirect_uri) not in map(loopback, self.redirect_uris or []):
            raise InvalidRedirectUriError("redirect_uri が登録と違います")
        return redirect_uri


class Provider:
    """SDKから呼ばれる、保存と取り出し。"""

    def __init__(self, app, base: str):
        self.app, self.base, self.resource = app, base, base + "/mcp"

    @property
    def db(self):
        return self.app.state.db

    async def atomic(self, change):
        return await run_in_threadpool(self.db.atomic, change)

    # --- 接続元の登録。誰でも呼べるので、数と大きさと残す時間を絞る
    async def get_client(self, client_id):
        found = await run_in_threadpool(self.db.get_auth, "mcp_client", digest(client_id))
        return Client(client_id=client_id, client_name=found["name"], redirect_uris=found["uris"], token_endpoint_auth_method="none") if found and found["expires_at"] > accounts.at() else None

    async def register_client(self, info):
        uris = [str(u) for u in info.redirect_uris or []]
        if not uris or len(uris) > 5 or any(len(u) > 300 or not loopback(u) for u in uris):
            raise RegistrationError("invalid_redirect_uri", "戻り先は http://localhost か http://127.0.0.1 だけです")
        name = " ".join("".join(c if c.isprintable() else " " for c in info.client_name or "").split())[:60]
        for field in OAuthClientInformationFull.model_fields.keys() - {"client_id", "client_id_issued_at", "redirect_uris", "grant_types", "response_types"}:
            setattr(info, field, None)
        info.client_name, info.token_endpoint_auth_method = name or None, "none"  # 秘密の値は渡さない。PKCEで守る
        info.grant_types = ["authorization_code", "refresh_token"]

        def change(tx):
            seen = tx.get("failure", "mcp_register")
            seen = seen if seen and seen["expires_at"] > accounts.at() else {"count": 0, "expires_at": accounts.at(WINDOW)}
            if seen["count"] >= MAX_REGISTER:
                raise RegistrationError("invalid_client_metadata", "登録が続いています。少し待ってから、もう一度お試しください")
            tx.put("failure", "mcp_register", {**seen, "count": seen["count"] + 1})
            tx.put("mcp_client", digest(info.client_id), {"name": name, "uris": uris, "expires_at": accounts.at(UNUSED)})
        await run_in_threadpool(self.db.purge_auth, accounts.at())
        await self.atomic(change)

    # --- 許可
    async def authorize(self, client, params):
        if params.resource and params.resource.rstrip("/") != self.resource:
            raise AuthorizeError("invalid_target", "この入口のためのトークンではありません")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", params.code_challenge):
            raise AuthorizeError("invalid_request", "code_challenge が正しくありません")
        token = secrets.token_urlsafe(32)
        ask = {"client": client.client_id, "name": client.client_name or "", "uri": str(params.redirect_uri), "given": params.redirect_uri_provided_explicitly,
               "challenge": params.code_challenge, "state": params.state, "expires_at": accounts.at(ASK)}
        key = digest(client.client_id)

        def change(tx):
            found = tx.get("mcp_client", key)
            waiting = [until for until in (found or {}).get("asks", []) if until > accounts.at()]
            if not found or len(waiting) >= MAX_ASKS:  # ログインしていない人でも呼べるので、記録が増え続けないようにする
                raise AuthorizeError("temporarily_unavailable", "許可待ちが多すぎます。10分ほど待ってから、もう一度お試しください")
            tx.put("mcp_client", key, {**found, "asks": [*waiting, ask["expires_at"]]})
            tx.put("mcp_ask", digest(token), ask)
        await self.atomic(change)
        return f"{self.base}/connect/{token}"

    def decide(self, token: str, email: str, allow: bool) -> str:
        """本人の答えを受けて、戻り先のURLを作る。1回しか答えられない。"""
        code = secrets.token_urlsafe(32)

        def change(tx):
            ask, user = tx.get("mcp_ask", digest(token)), tx.get("user", email)
            if not ask or ask["expires_at"] <= accounts.at() or not user:
                raise HTTPException(409, GONE)
            tx.delete("mcp_ask", digest(token))
            if allow:
                tx.put("mcp_code", digest(code), {**ask, "user": accounts.key_of(user), "email": email, "stamp": user["stamp"], "grant": "", "expires_at": accounts.at(CODE)})
            return ask
        ask = self.db.atomic(change)
        return construct_redirect_uri(ask["uri"], **({"code": code} if allow else {"error": "access_denied"}), state=ask["state"], iss=self.base)

    # --- トークン。<接続のID>.<秘密の値> の形
    @staticmethod
    def alive(tx, record: dict) -> bool:
        """利用者がまだいて、許可のあとにログイン方法を再設定していないか。"""
        user = tx.get("user", record["email"])
        return bool(user) and user["stamp"] == record["stamp"] and accounts.key_of(user) == record["user"]

    @staticmethod
    def fresh(grant_id: str) -> tuple[dict, OAuthToken]:
        access, refresh = (f"{grant_id}.{secrets.token_urlsafe(32)}" for _ in range(2))
        return ({"access": digest(access), "access_until": accounts.at(ACCESS), "refresh": digest(refresh), "used_at": accounts.at(), "expires_at": accounts.at(KEEP)},
                OAuthToken(access_token=access, refresh_token=refresh, expires_in=int(ACCESS.total_seconds())))

    @staticmethod
    def keep_client(tx, client_id: str, found: dict | None) -> None:
        if found:
            tx.put("mcp_client", digest(client_id), {**found, "expires_at": accounts.at(KEEP)})

    async def load_authorization_code(self, client, authorization_code):
        key = digest(authorization_code)

        def look(tx):
            found = tx.get("mcp_code", key)
            if found and found["grant"]:  # 使い終わったコードがまた来た。盗まれた疑いがあるので、できた接続ごと止める
                tx.delete("mcp_grant", found["grant"])
                return None
            return found
        found = await self.atomic(look)
        return AuthorizationCode(code=authorization_code, scopes=[], expires_at=unix(found["expires_at"]), client_id=found["client"], code_challenge=found["challenge"],
                                 redirect_uri=found["uri"], redirect_uri_provided_explicitly=found["given"], resource=self.resource, subject=found["user"]) if found else None

    async def exchange_authorization_code(self, client, authorization_code):
        key, grant_id = digest(authorization_code.code), secrets.token_hex(16)
        values, tokens = self.fresh(grant_id)

        def change(tx):
            found, saved = tx.get("mcp_code", key), tx.get("mcp_client", digest(client.client_id))
            if not found or found["grant"] or found["expires_at"] <= accounts.at() or found["client"] != client.client_id or not self.alive(tx, found):
                raise TokenError("invalid_grant")
            tx.put("mcp_code", key, {**found, "grant": grant_id, "expires_at": accounts.at(ACCESS)})
            tx.put("mcp_grant", grant_id, {k: found[k] for k in ("client", "name", "uri", "user", "email", "stamp")} | values | {"resource": self.resource, "old": "", "created_at": accounts.at()})
            self.keep_client(tx, client.client_id, saved)
        await self.atomic(change)
        return tokens

    def grant(self, tx, token: str, kind: str) -> dict | None:
        found = tx.get("mcp_grant", token.split(".")[0])
        return found if found and found["expires_at"] > accounts.at() and hmac.compare_digest(found[kind], digest(token)) and self.alive(tx, found) else None

    async def load_refresh_token(self, client, refresh_token):
        key = refresh_token.split(".")[0]

        def look(tx):
            found = tx.get("mcp_grant", key)
            if found and found["client"] == client.client_id and found["old"] == digest(refresh_token):  # 取り替えた後の古い値。盗まれた疑い
                tx.delete("mcp_grant", key)
                return None
            return self.grant(tx, refresh_token, "refresh")
        found = await self.atomic(look)
        return RefreshToken(token=refresh_token, client_id=found["client"], scopes=[], resource=found["resource"], subject=found["user"]) if found else None

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        key = refresh_token.token.split(".")[0]
        values, tokens = self.fresh(key)

        def change(tx):
            found, saved = self.grant(tx, refresh_token.token, "refresh"), tx.get("mcp_client", digest(client.client_id))
            if not found or found["client"] != client.client_id:
                raise TokenError("invalid_grant")
            tx.put("mcp_grant", key, {**found, **values, "old": found["refresh"]})
            self.keep_client(tx, client.client_id, saved)
        await self.atomic(change)
        return tokens

    async def load_access_token(self, token):
        def look(tx):
            found = self.grant(tx, token, "access")
            if not found or found["access_until"] <= accounts.at():
                return None
            if found["used_at"] < accounts.at(-timedelta(hours=1)):
                tx.put("mcp_grant", token.split(".")[0], {**found, "used_at": accounts.at()})
            return found
        found = await self.atomic(look)
        return AccessToken(token=token, client_id=found["client"], scopes=[], expires_at=unix(found["access_until"]), resource=found["resource"],
                           subject=found["user"], claims={"email": found["email"]}) if found else None

    async def revoke_token(self, token):
        await self.atomic(lambda tx: tx.delete("mcp_grant", token.token.split(".")[0]))

    def caller(self) -> tuple:
        """道具を呼んだ人の、いまの権限。"""
        token = get_access_token()
        who = groups.access(self.db, token.claims["email"]) if token else None
        if not who or who.id != token.subject:
            raise ToolError("接続が切れています。もう一度つないでください")
        mcp_tools.nothing(who)
        return self.db, who


# --- 許可の画面と、つないでいる一覧
router = APIRouter()
User = Annotated[str, Depends(auth.user)]
FROM_APP = [Depends(auth.from_app)]


def provider(request: Request) -> Provider:
    found = getattr(request.app.state, "mcp", None)
    if not found or auth.MODE != "login":
        raise HTTPException(404)
    return found


On = Annotated[Provider, Depends(provider)]


@router.get("/connect")
@router.get("/connect/{token}")
def page(on: On, email: User, token: str = ""):
    return FileResponse(PAGE, headers={"Cache-Control": "no-cache", "Referrer-Policy": "no-referrer"})


class Ask(BaseModel):
    token: str = Field(max_length=100)


class Answer(Ask):
    allow: bool


@router.post("/api/connect/ask", dependencies=FROM_APP)
def ask(body: Ask, on: On, email: User):
    found = on.db.get_auth("mcp_ask", digest(body.token))
    if not found or found["expires_at"] <= accounts.at():
        raise HTTPException(409, GONE)
    return {"name": found["name"], "to": urlsplit(found["uri"]).netloc, "user": email}


@router.post("/api/connect/answer", dependencies=FROM_APP)
def answer(body: Answer, on: On, email: User):
    return {"url": on.decide(body.token, email, body.allow)}


@router.get("/api/connect")
def connections(on: On, email: User):
    mine = auth.identity(on.db, email)
    found = on.db.atomic(lambda tx: [(k, g) for k, g in tx.find("mcp_grant") if g["user"] == mine and g["expires_at"] > accounts.at() and on.alive(tx, g)])
    return {"url": on.resource, "items": [{"id": digest(k), "name": g["name"], "to": urlsplit(g["uri"]).netloc} | {f: g[f] for f in ("created_at", "used_at", "expires_at")}
                                          for k, g in sorted(found, key=lambda x: x[1]["created_at"], reverse=True)]}


class Cut(BaseModel):
    id: str = Field(max_length=64)


@router.post("/api/connect/cut", dependencies=FROM_APP)
def cut(body: Cut, on: On, email: User):
    mine = auth.identity(on.db, email)

    def change(tx):
        for k, g in tx.find("mcp_grant"):
            if g["user"] == mine and digest(k) == body.id:
                tx.delete("mcp_grant", k)
    on.db.atomic(change)
    return connections(on, email)


# --- 組み立て
def install(app, base: str) -> None:
    """app の最後に足す。ここより前に決めた画面やAPIが、いつも優先される。"""
    found = app.state.mcp = Provider(app, base)
    registration, revocation = ClientRegistrationOptions(enabled=True), RevocationOptions(enabled=True)
    settings = AuthSettings(issuer_url=base, resource_server_url=found.resource, client_registration_options=registration, revocation_options=revocation,
                            validate_token_resource=True)
    server = mcp_tools.create(found.caller, count, auth_server_provider=found, auth=settings)
    # 画面のCookieは見ない。Originは、ブラウザから来たときだけ付く。自分の画面以外は断る
    found.server = server.streamable_http_app(stateless_http=True, json_response=True, max_request_body_size=256 * 1024, transport_security=TransportSecuritySettings(
        allowed_hosts=[urlsplit(base).netloc], allowed_origins=[base]))
    metadata = build_metadata(settings.issuer_url, None, registration, revocation)
    metadata.authorization_response_iss_parameter_supported = True
    metadata.token_endpoint_auth_methods_supported = metadata.revocation_endpoint_auth_methods_supported = ["none"]
    app.router.routes.append(Route("/.well-known/oauth-authorization-server", cors_middleware(MetadataHandler(metadata).handle, ["GET", "OPTIONS"]), methods=["GET", "OPTIONS"]))
    app.include_router(router)

    async def entrance(scope, receive, send):
        """登録が消えた接続元には、SDKのJSONの代わりに、やり直し方の画面を見せる。戻り先を確かめられないので、送り返しはしない。"""
        if scope["type"] == "http" and scope["path"] == "/authorize" and scope["method"] == "GET":
            known = Request(scope).query_params.get("client_id", "")
            if known and not await found.get_client(known):
                await FileResponse(AGAIN, 400, headers={"Cache-Control": "no-store"})(scope, receive, send)
                return
        await found.server(scope, receive, send)
    app.mount("/", entrance)


@asynccontextmanager
async def running(app):
    found = getattr(app.state, "mcp", None)
    if not found:
        yield
        return
    async with found.server.router.lifespan_context(found.server):
        yield
