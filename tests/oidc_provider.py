"""テスト用の、模擬のOpenID Connect提供元。GoogleやMicrosoftの実物ではない。"""
import base64
import hashlib
import secrets
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from joserfc import jwt
from joserfc.jwk import KeySet, RSAKey

TENANT = "11111111-2222-3333-4444-555555555555"
CLAIMS = {"google": {"sub": "g-1", "email": "someone@example.com"},
          "microsoft": {"sub": "pairwise", "tid": TENANT, "oid": "AAAA-1", "email": "admin@example.com"}}


class Provider:
    def __init__(self):
        self.key, self.stranger = (RSAKey.generate_key(2048, {"kid": "k1"}) for _ in range(2))
        self.codes, self.claims, self.signer, self.alg = {}, {}, self.key, "RS256"
        app = FastAPI()
        app.get("/{name}/.well-known/openid-configuration")(self.metadata)
        app.get("/{name}/jwks")(lambda name: KeySet([self.key]).as_dict(private=False))
        app.add_api_route("/{name}/authorize", self.authorize)
        app.add_api_route("/{name}/token", self.token, methods=["POST"])
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
        threading.Thread(target=self.server.run, daemon=True).start()
        while not self.server.started:
            time.sleep(0.02)
        self.url = f"http://127.0.0.1:{self.server.servers[0].sockets[0].getsockname()[1]}"

    def attach(self, clients):
        """アプリが作った接続の、設定の取得先だけを差し替える。"""
        for name, client in clients.items():
            client._server_metadata_url = f"{self.url}/{name}/.well-known/openid-configuration"
        return clients

    def metadata(self, name: str):
        return {"issuer": f"{self.url}/{name}", "authorization_endpoint": f"{self.url}/{name}/authorize", "token_endpoint": f"{self.url}/{name}/token",
                "jwks_uri": f"{self.url}/{name}/jwks", "id_token_signing_alg_values_supported": ["RS256"]}

    def authorize(self, name: str, request: Request):
        return RedirectResponse(self.approve(str(request.url)), 303)

    def approve(self, url: str) -> str:
        """利用者が提供元でログインした後の、戻り先のURL。"""
        asked = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert asked["response_type"] == "code" and asked["code_challenge_method"] == "S256"
        code = secrets.token_urlsafe(8)
        self.codes[code] = asked
        return asked["redirect_uri"] + "?" + urlencode({"code": code, "state": asked["state"]})

    async def token(self, name: str, request: Request):
        form = await request.form()
        asked = self.codes.pop(form["code"], None)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(form.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
        if not asked or challenge != asked["code_challenge"] or form["redirect_uri"] != asked["redirect_uri"]:
            return JSONResponse({"error": "invalid_grant"}, 400)
        now = int(time.time())
        claims = {"iss": f"{self.url}/{name}", "aud": asked["client_id"], "iat": now, "exp": now + 600, "nonce": asked["nonce"], **CLAIMS[name], **self.claims}
        claims = {k: v for k, v in claims.items() if v is not None}
        return {"access_token": "x", "token_type": "Bearer", "id_token": jwt.encode({"alg": self.alg, "kid": "k1"}, claims, self.signer)}
