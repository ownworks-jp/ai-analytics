"""利用者の確認。どう確かめるかは AUTH_MODE で必ず選ぶ。選んでいなければ起動しない。"""
import os
import re
from typing import Annotated

from fastapi import Header, HTTPException, Request

from . import accounts

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
# クラウドが自動で入れる環境変数。素のVMは見分けられないので、user() で接続元も確かめる
CLOUD = ("K_SERVICE", "CLOUD_RUN_JOB", "GAE_ENV", "AWS_EXECUTION_ENV", "ECS_CONTAINER_METADATA_URI_V4", "AWS_LAMBDA_FUNCTION_NAME",
         "WEBSITE_SITE_NAME", "CONTAINER_APP_NAME", "KUBERNETES_SERVICE_HOST")


def choose(env) -> str:
    mode = env.get("AUTH_MODE", "")
    if mode not in ("login", "iap", "local"):
        raise RuntimeError("AUTH_MODE を設定してください。login: ログイン画面を使う / iap: Google CloudのIAPを使う / "
                           "local: ログインなし。自分のPCだけで使う（run-local.ps1 が設定します）")
    if mode == "local" and any(env.get(name) for name in CLOUD):
        raise RuntimeError("AUTH_MODE=local はログインなしになるため、クラウドでは使えません。login か iap にしてください")
    if mode == "iap" and not env.get("IAP_AUDIENCE"):
        raise RuntimeError("AUTH_MODE=iap では IAP_AUDIENCE の設定が必要です")
    if mode == "login" and 0 < len(env.get("SETUP_CODE", "")) < 20:
        raise RuntimeError("SETUP_CODE は、推測されない20文字以上にしてください")
    return mode


MODE = choose(os.environ)
AUDIENCE = os.getenv("IAP_AUDIENCE", "")
COOKIE = "ai_analytics_session"
BOARD_PATH = r"/board(/[0-9a-f]{32})?"  # 共有されたリンクは、ログインのあとに開く
CONNECT_PATH = r"/connect(/[A-Za-z0-9_-]{43})?"  # MCPの接続の許可


def is_page(path: str) -> bool:
    """ログインのあとに戻ってよい画面。"""
    return path in ("/", "/data", "/memory", "/group", "/admin", "/trash") or bool(re.fullmatch(rf"{BOARD_PATH}|{CONNECT_PATH}", path))


def on_cloud_run() -> bool:
    return bool(os.getenv("K_SERVICE") or os.getenv("CLOUD_RUN_JOB"))


def from_app(x_requested_with: Annotated[str, Header()] = "") -> None:
    """別サイトからの操作を防ぐ。独自ヘッダーは自分の画面からしか付けられない。"""
    if x_requested_with != "ai-analytics-demo":
        raise HTTPException(403, "画面から操作してください")


def user(request: Request) -> str:
    if MODE == "local":
        # 誤って外に公開しても使わせない。Hostも見て、別サイトがこのPCの名前を騙る攻撃を防ぐ
        if request.client is None or request.client.host not in LOCAL_HOSTS or request.url.hostname not in LOCAL_HOSTS:
            raise HTTPException(403, "ログインなしの設定では、このPCからだけ使えます")
        return "local-user"
    if MODE == "login":
        found = accounts.current(request.app.state.db, request.cookies.get(COOKIE, ""))
        if found:
            return found["email"]
        if is_page(request.url.path):
            raise HTTPException(303, headers={"Location": f"/login?next={request.url.path}"})
        raise HTTPException(401, "ログインが必要です。画面を開き直してください")
    from google.auth.transport import requests
    from google.oauth2 import id_token

    try:
        claims = id_token.verify_token(
            request.headers.get("x-goog-iap-jwt-assertion", ""), requests.Request(),
            audience=AUDIENCE, certs_url="https://www.gstatic.com/iap/verify/public_key")
        if claims["iss"] != "https://cloud.google.com/iap":
            raise ValueError("発行元が違います")
        return claims["email"].lower()
    except Exception as e:
        raise HTTPException(401, "ログインを確認できません") from e


def admin_email(db, email: str) -> bool:
    if MODE == "login":
        return accounts.is_admin(db, email)
    return MODE == "local" or email in accounts.ADMINS


def identity(db, email: str) -> str:
    """質問やダッシュボードの持ち主を表すID。loginでは登録のたびに変わるので、同じメールで入り直した別人には引き継がない。
    iap と local では、メールのほかに確かなものがないのでメールを使う。登録がなければ空。"""
    if MODE != "login":
        return email
    user = db.get_auth("user", email)
    return accounts.key_of(user) if user else ""


def is_admin(request: Request, email: str) -> bool:
    return admin_email(request.app.state.db, email)


def admin(request: Request) -> str:
    email = user(request)
    if not is_admin(request, email):
        raise HTTPException(403, "管理者だけが見られます")
    return email
