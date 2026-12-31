"""ログイン、招待・再設定、利用者の管理の入口（AUTH_MODE=login のときだけ開く）。
リンクの値は URL の # の後ろに置く。# の後ろはサーバーに送られないので、アクセスログやRefererに残らない。"""
import logging
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from . import accounts, auth, memory, sso
from .accounts import Refused, digest

log = logging.getLogger("app")
STATIC = Path(__file__).parent / "static"
FLOW_COOKIE, FLOW, DEVICE_COOKIE = "ai_analytics_sso", timedelta(minutes=10), "ai_analytics_device"


def only_login() -> None:
    if auth.MODE != "login":
        raise HTTPException(404)


router = APIRouter(dependencies=[Depends(only_login)])
FROM_APP = [Depends(auth.from_app)]
Admin = Annotated[str, Depends(auth.admin)]
Email = Annotated[str, Field(max_length=254)]
Secret = Annotated[str, Field(max_length=200)]


def set_cookie(request: Request, response: Response, name: str, value: str, age) -> None:
    """手元のhttp以外では、必ずSecureを付ける。httpsを手前で受けるクラウドでは、アプリからhttpに見えるため。"""
    local = request.url.scheme == "http" and request.url.hostname in auth.LOCAL_HOSTS
    response.set_cookie(name, value, max_age=int(age.total_seconds()), httponly=True, samesite="lax", secure=not local)


def enter(request: Request, response: Response, user: dict) -> None:
    db = request.app.state.db
    accounts.end(db, request.cookies.get(auth.COOKIE, ""))
    set_cookie(request, response, auth.COOKIE, accounts.start(db, user), accounts.SESSION)
    if user["method"] == "password":
        set_cookie(request, response, DEVICE_COOKIE, accounts.remember(db, user), accounts.DEVICE)


def inside(path: str) -> str:
    return path if auth.is_page(path) else "/"


@router.get("/login")
def login_page():
    return FileResponse(STATIC / "login.html", headers={"Cache-Control": "no-cache"})


@router.get("/join")
def join_page():
    return FileResponse(STATIC / "join.html", headers={"Cache-Control": "no-cache"})


@router.get("/api/auth/providers")
def providers():
    return [{"id": name, "name": sso.NAMES[name]} for name in sso.clients]


class Login(BaseModel):
    email: Email
    password: Secret
    next: str = Field(default="/", max_length=200)


@router.post("/api/auth/login", dependencies=FROM_APP)
def login(body: Login, request: Request, response: Response):
    try:
        user = accounts.check_password(request.app.state.db, body.email, body.password, request.cookies.get(DEVICE_COOKIE, ""))
    except Refused as e:
        raise HTTPException(429, str(e)) from e
    if not user:
        raise HTTPException(401, "メールかパスワードが違います")
    enter(request, response, user)
    return {"next": inside(body.next)}


@router.post("/api/auth/logout", dependencies=FROM_APP)
def logout(request: Request, response: Response):
    accounts.end(request.app.state.db, request.cookies.get(auth.COOKIE, ""))
    response.delete_cookie(auth.COOKIE)
    return {}


class Token(BaseModel):
    token: Secret


@router.post("/api/auth/link", dependencies=FROM_APP)
def link(body: Token, request: Request):
    found = accounts.open_link(request.app.state.db.get_auth, digest(body.token))
    if not found:
        raise HTTPException(400, accounts.BAD_LINK)
    return {"kind": found["kind"], "email": found["email"]}


class Register(Token):
    email: Email = ""
    password: str = Field(min_length=12, max_length=200)


@router.post("/api/auth/register", dependencies=FROM_APP)
def register(body: Register, request: Request, response: Response):
    db, key = request.app.state.db, digest(body.token)
    if not accounts.open_link(db.get_auth, key):  # 使えないリンクで、重いハッシュの計算をさせない
        raise HTTPException(400, accounts.BAD_LINK)
    try:
        user = accounts.register(db, key, body.email, body.password)
    except Refused as e:
        raise HTTPException(400, str(e)) from e
    enter(request, response, user)
    return {"next": "/"}


class Start(BaseModel):
    token: Secret = ""
    email: Email = ""
    next: str = Field(default="/", max_length=200)


@router.post("/api/auth/sso/{provider}", dependencies=FROM_APP)
async def sso_start(provider: str, body: Start, request: Request, response: Response):
    """提供元へ移る前に、stateなどを保存する。リンクから来たときは、どのリンクかも覚えておく。"""
    client, db = sso.clients.get(provider), request.app.state.db
    if not client:
        raise HTTPException(404)
    key = digest(body.token) if body.token else ""
    if key and not await run_in_threadpool(accounts.open_link, db.get_auth, key):
        raise HTTPException(400, accounts.BAD_LINK)
    request.scope["session"] = session = {}  # Authlibの置き場。Cookieには入れず、下で保存する
    back = f"{sso.PUBLIC_URL}/auth/callback/{provider}"
    try:
        made = await client.create_authorization_url(back, prompt="select_account")
    except Exception as e:
        log.warning("%s に接続できません: %r", provider, e)
        raise HTTPException(502, f"{sso.NAMES[provider]}に接続できません。少し待ってから、もう一度お試しください") from e
    await client.save_authorize_data(request, redirect_uri=back, **made)
    flow = {"session": session, "provider": provider, "link": key, "email": body.email, "next": inside(body.next),
            "expires_at": accounts.at(FLOW)}
    cookie = secrets.token_urlsafe(32)
    await run_in_threadpool(db.purge_auth, accounts.at())
    await run_in_threadpool(db.atomic, lambda tx: tx.put("flow", digest(cookie), flow))
    set_cookie(request, response, FLOW_COOKIE, cookie, FLOW)
    return {"url": made["url"]}


@router.get("/auth/callback/{provider}")
async def sso_callback(provider: str, request: Request):
    client, db = sso.clients.get(provider), request.app.state.db
    if not client:
        raise HTTPException(404)
    key = digest(request.cookies.get(FLOW_COOKIE, ""))

    def take(tx):  # 1回しか使わせない
        flow = tx.get("flow", key)
        tx.delete("flow", key)
        return flow

    def finish(flow, identity):
        if flow["link"]:
            return accounts.register(db, flow["link"], flow["email"], method=provider, identity=identity)
        return accounts.by_identity(db, identity)

    error = "failed"
    try:
        flow = await run_in_threadpool(db.atomic, take)
        if not flow or flow["provider"] != provider or flow["expires_at"] <= accounts.at():
            raise ValueError("始めたときの記録がありません")
        request.scope["session"] = flow["session"]
        claims = (await client.authorize_access_token(request))["userinfo"]
        user = await run_in_threadpool(finish, flow, sso.identity(provider, claims))
        error = "" if user else "unknown"
    except Refused as e:
        log.warning("%s での登録を断りました: %s", provider, e)
        error = "refused"
    except Exception as e:
        log.warning("%s でのログインに失敗: %r", provider, e)
    response = RedirectResponse(f"/login?error={error}" if error else flow["next"], 303)
    if not error:
        await run_in_threadpool(enter, request, response, user)
    response.delete_cookie(FLOW_COOKIE)
    return response


class Who(BaseModel):
    email: Email


class Invite(Who):
    role: Literal["admin", "member"] = "member"


def managed(action, *args):
    try:
        return action(*args)
    except Refused as e:
        raise HTTPException(400, str(e)) from e


@router.get("/api/admin/users")
def users(request: Request, email: Admin):
    return accounts.everyone(request.app.state.db)


@router.post("/api/admin/users/invite", dependencies=FROM_APP)
def invite(body: Invite, request: Request, email: Admin):
    return managed(accounts.issue, request.app.state.db, email, "invite", body.email, body.role)


@router.post("/api/admin/users/reset", dependencies=FROM_APP)
def reset(body: Who, request: Request, email: Admin):
    return managed(accounts.issue, request.app.state.db, email, "reset", body.email)


@router.post("/api/admin/users/confirm", dependencies=FROM_APP)
def confirm(body: Who, request: Request, email: Admin):
    managed(accounts.confirm, request.app.state.db, body.email.strip().lower(), email)
    return accounts.everyone(request.app.state.db)


@router.post("/api/admin/users/delete", dependencies=FROM_APP)
def delete(body: Who, request: Request, email: Admin):
    gone = managed(accounts.remove, request.app.state.db, body.email.strip().lower(), email)
    memory.save(request.app.state.db, gone, [])
    return accounts.everyone(request.app.state.db)
