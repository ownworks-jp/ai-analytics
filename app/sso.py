"""Google・Microsoftでのログイン（OpenID Connect）。state・nonce・PKCE・署名・発行元・宛先・期限の確認はAuthlibに任せる。
設定がそろった提供元だけを使う。"""
import os
import re

from authlib.integrations.starlette_client import OAuth

from .accounts import digest

NAMES = {"google": "Google", "microsoft": "Microsoft"}
PERSONAL = "9188040d-6c67-4c5b-b112-36a304b66dad"  # Microsoftの個人アカウント全体を指すテナント


def load(env) -> dict:
    """提供元ごとの接続。設定が途中なら、黙って外さずに起動を止める。"""
    needed = {"google": ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"),
              "microsoft": ("MICROSOFT_CLIENT_ID", "MICROSOFT_CLIENT_SECRET", "MICROSOFT_TENANT_ID")}
    found = OAuth()
    clients = {}
    for name, keys in needed.items():
        missing = [k for k in (*keys, "PUBLIC_URL") if not env.get(k)]
        if not any(env.get(k) for k in keys):
            continue
        if missing:
            raise RuntimeError(f"{NAMES[name]}でのログインには {'、'.join(missing)} も必要です")
        if not re.match(r"https://[^/]+$|http://localhost(:\d+)?$", env["PUBLIC_URL"]):
            raise RuntimeError("PUBLIC_URL は https://example.com の形で、最後の / を付けずに書いてください")
        tenant = env.get("MICROSOFT_TENANT_ID", "").lower()
        if name == "microsoft" and (not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", tenant) or tenant == PERSONAL):
            raise RuntimeError("MICROSOFT_TENANT_ID には、自社のテナントID（GUID）を書いてください。common などは使えません")
        base = "https://accounts.google.com" if name == "google" else f"https://login.microsoftonline.com/{tenant}/v2.0"
        clients[name] = found.register(
            name, client_id=env[keys[0]], client_secret=env[keys[1]], server_metadata_url=f"{base}/.well-known/openid-configuration",
            client_kwargs={"scope": "openid profile", "code_challenge_method": "S256"})
    return clients


clients = load(os.environ)
TENANT = os.getenv("MICROSOFT_TENANT_ID", "").lower()
PUBLIC_URL = os.getenv("PUBLIC_URL", "")


def identity(provider: str, claims: dict) -> str:
    """提供元の中で変わらないID。メールは変わりうるので使わない。"""
    if provider == "microsoft":
        if claims["tid"].lower() != TENANT:
            raise ValueError("テナントが違います")
        return digest(f"microsoft|{claims['tid'].lower()}|{claims['oid'].lower()}")
    return digest(f"google|{claims['iss']}|{claims['sub']}")
