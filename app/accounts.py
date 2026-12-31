"""利用者、招待・再設定リンク、ログイン状態（AUTH_MODE=login のとき）。
リンクとセッションの値は、ハッシュだけを保存する。ログイン方法は1人に1つ（パスワードか、Google・Microsoft）。"""
import hashlib
import hmac
import os
import re
import secrets
import threading
from datetime import datetime, timedelta, timezone

ADMINS = {e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()}
SETUP_CODE = os.getenv("SETUP_CODE", "")
SESSION = timedelta(hours=12)
LINK = {"invite": timedelta(days=3), "reset": timedelta(days=1)}
MAX_FAILURES, MAX_UNKNOWN, LOCK = 5, 20, timedelta(minutes=15)  # 前にログインできた端末で間違えられる回数と、それ以外の全部を合わせた回数
DEVICE = timedelta(days=90)  # 端末を覚えておく期間
BAD_LINK = "このリンクは使えません。期限切れか、すでに使われています"


class Refused(Exception):
    """利用者にそのまま見せてよい理由。"""


class Ask(Exception):
    """進める前に、確かめてもらうこと。確かめたと答えたら、同じ操作をもう一度受け付ける。"""

    def __init__(self, *texts: str):
        super().__init__("。".join(texts))
        self.texts = texts


def at(ahead: timedelta = timedelta()) -> str:
    return (datetime.now(timezone.utc) + ahead).isoformat()


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def normal(email: str) -> str:
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise Refused("メールアドレスを確かめてください")
    return email


hashing = threading.Semaphore(4)  # 1回に16MB使う。同時に大量に来てもメモリを使い切らない


def hash_password(password: str, salt: str = "") -> str:
    salt = salt or secrets.token_hex(16)
    with hashing:
        key = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=5, maxmem=2**26)
    return f"{salt}:{key.hex()}"


NOBODY = hash_password(secrets.token_hex(16))  # 登録のないメールでも、同じだけ計算して時間差を出さない


def open_link(get, key: str) -> dict | None:
    """key はリンクの値のハッシュ。SETUP_CODE も、1回だけ使えるリンクとして扱う。"""
    link = get("link", key)
    if link:
        return link if link["expires_at"] > at() else None
    if SETUP_CODE and hmac.compare_digest(key, digest(SETUP_CODE)) and not get("setup", key):
        return {"kind": "setup", "email": "", "role": "admin"}
    return None


def note(tx, by: str, what: str, who: str = "", group: str = "", name: str = "") -> None:
    """誰が誰を招待・追加・外したか。group はグループのID、name はそのときの名前。"""
    tx.put("audit", f"{at()}:{secrets.token_hex(4)}", {"at": at(), "by": by, "what": what, "who": who, "group": group, "name": name})


def doubt(user: dict | None) -> str:
    """責任者の招待で登録し、管理者がまだ本人と確かめていない人。責任者が他人の名前で登録していても、気づけるようにする。"""
    by = (user or {}).get("unchecked", "")
    return f"この人は{by}さんの招待で登録しました。本人か確かめましたか" if by else ""


def check_domain(group: dict, email: str) -> None:
    """責任者が招待できるメールのドメイン。管理者が決める。空なら制限しない。"""
    if group["domains"] and email.rsplit("@", 1)[1] not in group["domains"]:
        raise Refused(f"このグループに招待できるのは、{'、'.join(group['domains'])} のメールだけです")


def issue(db, by: str, kind: str, email: str, role: str = "", group: str = "") -> dict:
    """招待か再設定のリンク。同じ人への前のリンクは無効にする。グループの責任者は、自分のグループへの利用者の招待だけができる。"""
    email, token, expires = normal(email), secrets.token_urlsafe(32), at(LINK[kind])

    def change(tx):
        user, maker = tx.get("user", email), tx.get("user", by)
        admin, team = bool(maker) and maker["role"] == "admin", tx.get("group", group) if group else None
        if not admin and not (maker and kind == "invite" and role == "member" and team and team["members"].get(by) == "lead"):
            raise Refused("管理者だけが使えます")
        if group and not team:
            raise Refused("このグループは、もうありません")
        if not admin:
            check_domain(team, email)
        if (kind == "invite") == bool(user):
            raise Refused("すでに登録されています" if user else "この利用者は見つかりません")
        old = [(key, link) for key, link in tx.find("link") if link["email"] == email]
        if not admin and any(link["by"] != by and link["expires_at"] > at() for _, link in old):
            raise Refused("この人には、ほかの人が出した招待があります。登録が済んでから追加するか、管理者に相談してください")
        for key, _ in old:
            tx.delete("link", key)
        note(tx, by, "招待" if kind == "invite" else "再設定リンクを作成", email, group, team["name"] if team else "")
        tx.put("link", digest(token), {"kind": kind, "email": email, "role": user["role"] if user else role, "by": by, "group": group,
                                       "stamp": user["stamp"] if user else "", "expires_at": expires})

    db.atomic(change)
    return {"token": token, "expires_at": expires}


def register(db, key: str, email: str, password: str = "", method: str = "password", identity: str = "") -> dict:
    """リンクを使って登録・再設定する。前のログイン方法とセッションは無効になる。identity は提供元の変わらないIDのハッシュ。"""
    hashed = hash_password(password) if password else ""

    def change(tx):
        link = open_link(tx.get, key)
        if not link:
            raise Refused(BAD_LINK)
        mail = link["email"] or normal(email)
        old = tx.get("user", mail)
        if link["kind"] == "setup" and mail not in ADMINS:
            raise Refused("初期設定で使えるのは、ADMIN_EMAILS に書いたメールだけです")
        if link["kind"] == "invite" and old or link["kind"] == "reset" and (not old or old["stamp"] != link["stamp"]):
            raise Refused(BAD_LINK)
        group = link.get("group", "")
        team, maker = (tx.get("group", group), tx.get("user", link["by"])) if group else (None, None)
        if group and not (team and maker and (maker["role"] == "admin" or link["role"] == "member" and team["members"].get(link["by"]) == "lead")):
            raise Refused(BAD_LINK)  # 招待した後に、責任者でなくなったか、グループがなくなった
        owner = tx.get("identity", identity) if identity else None
        if owner and owner["email"] != mail:
            raise Refused("このアカウントは、別の利用者が使っています")
        if old and old["identity"]:
            tx.delete("identity", old["identity"])
        if identity:
            tx.put("identity", identity, {"email": mail})
        if team and maker["role"] != "admin":
            check_domain(team, mail)  # 招待した後に、招待できるドメインが変わっているかもしれない
        by_lead = link["kind"] == "invite" and not (tx.get("user", link["by"]) or {"role": ""})["role"] == "admin"
        origin = {k: old.get(k, "") for k in ("invited_by", "unchecked")} if old else {"invited_by": link.get("by", ""), "unchecked": link["by"] if by_lead else ""}
        user = origin | {"id": key_of(old) if old else secrets.token_hex(16), "email": mail, "role": link["role"], "method": method, "password": hashed, "identity": identity,
                "stamp": secrets.token_hex(16), "created_at": old["created_at"] if old else at()}
        tx.put("user", mail, user)
        tx.put("setup", key, {"used_at": at()}) if link["kind"] == "setup" else tx.delete("link", key)
        tx.delete("failure", digest(mail))
        if team:
            tx.put("group", group, {**team, "members": {**team["members"], mail: "member"}})
        if not old:
            note(tx, link.get("by") or mail, "招待した人が登録" if link["kind"] == "invite" else "最初の管理者として登録", mail, group, team["name"] if team else "")
        return user

    return db.atomic(change)


def check_password(db, email: str, password: str, device: str = "") -> dict | None:
    """続けて失敗したら止める。登録の有無で、返事も手間も変えない。
    前にログインできた端末は別に数える。ほかの人がわざと失敗し続けても、本人がいつもの端末から締め出されない。
    接続元のIPアドレスでは数えない。Cloud Runでどの値を信じてよいか、公式文書に書かれていないため。"""
    email = email.strip().lower()
    known = db.get_auth("device", digest(device)) if device else None
    owner = db.get_auth("user", email) if known else None
    trusted = bool(owner) and known["email"] == email and known["stamp"] == owner["stamp"] and known["expires_at"] > at()
    key, most = (digest(f"{email}|{device}"), MAX_FAILURES) if trusted else (digest(email), MAX_UNKNOWN)

    def attempt(tx):  # 先に数えてから照合する。同時に大量に試されても、上限を超えない
        failure = tx.get("failure", key)
        count = failure["count"] if failure and failure["expires_at"] > at() else 0
        if count >= most:
            return False
        tx.put("failure", key, {"count": count + 1, "expires_at": at(LOCK)})
        return True

    if not db.atomic(attempt):
        raise Refused("続けて失敗したため、止めています。15分ほど待ってから、もう一度お試しください")
    user = db.get_auth("user", email)
    saved = user["password"] if user and user["password"] else NOBODY
    if not hmac.compare_digest(hash_password(password, saved.split(":")[0]), saved) or saved == NOBODY:
        return None
    db.atomic(lambda tx: tx.delete("failure", key))
    return user


def remember(db, user: dict) -> str:
    """パスワードでログインできた端末に渡す値。これだけではログインできない。"""
    device = secrets.token_urlsafe(32)
    db.atomic(lambda tx: tx.put("device", digest(device), {"email": user["email"], "stamp": user["stamp"], "expires_at": at(DEVICE)}))
    return device


def confirm(db, email: str, by: str) -> None:
    def change(tx):
        user = tx.get("user", email)
        if not user:
            raise Refused("この利用者は見つかりません")
        tx.put("user", email, {**user, "unchecked": ""})
        note(tx, by, "本人と確認", email)
    db.atomic(change)


def by_identity(db, identity: str) -> dict | None:
    owner = db.get_auth("identity", identity)
    user = db.get_auth("user", owner["email"]) if owner else None
    return user if user and user["identity"] == identity else None


def start(db, user: dict) -> str:
    token = secrets.token_urlsafe(32)
    db.purge_auth(at())
    db.atomic(lambda tx: tx.put("session", digest(token), {"email": user["email"], "stamp": user["stamp"], "expires_at": at(SESSION)}))
    return token


def current(db, token: str) -> dict | None:
    """毎回、利用者がまだいるかを確かめる。stamp は再設定や再登録で変わり、前のセッションを無効にする。"""
    session = db.get_auth("session", digest(token)) if token else None
    if not session or session["expires_at"] <= at():
        return None
    user = db.get_auth("user", session["email"])
    return user if user and user["stamp"] == session["stamp"] else None


def end(db, token: str) -> None:
    if token:
        db.atomic(lambda tx: tx.delete("session", digest(token)))


def is_admin(db, email: str) -> bool:
    user = db.get_auth("user", email)
    return bool(user) and user["role"] == "admin"


def key_of(user: dict) -> str:
    """IDを付ける前に登録した人は、メールのまま。前のデータを移さなくても、本人にはそのまま見える。"""
    return user.get("id") or user["email"]


def ids(db) -> dict[str, str]:
    """{ID: メール}"""
    return {key_of(u): u["email"] for _, u in db.atomic(lambda tx: tx.find("user"))}


def called(names: dict[str, str], key: str, name: str) -> str:
    """画面に出す、作った人などの名前。names は ids() の結果で、空なら登録の一覧がない設定。
    いなくなった人は、同じメールで登録し直した別の人と見分けられるようにする。"""
    return names.get(key) or (f"{name}（もういない人）" if names else name)


def everyone(db) -> list[dict]:
    users = [u for _, u in db.atomic(lambda tx: tx.find("user"))]
    return [{k: u[k] for k in ("email", "role", "method", "created_at")} | {k: u.get(k, "") for k in ("invited_by", "unchecked")} for u in sorted(users, key=lambda u: u["created_at"])]


def remove(db, email: str, by: str = "") -> str:
    """返り値は、消した人のID。"""
    def change(tx):
        user = tx.get("user", email)
        if not user:
            raise Refused("この利用者は見つかりません")
        if user["role"] == "admin" and sum(u["role"] == "admin" for _, u in tx.find("user")) == 1:
            raise Refused("最後の管理者は削除できません")
        for key, link in tx.find("link"):
            if email in (link["email"], link["by"]):  # この人が作ったリンクも残さない
                tx.delete("link", key)
        for key, group in tx.find("group"):
            if email in group["members"]:
                tx.put("group", key, {**group, "members": {e: r for e, r in group["members"].items() if e != email}})
        if user["identity"]:
            tx.delete("identity", user["identity"])
        tx.delete("user", email)
        note(tx, by, "利用者を削除", email)
        return key_of(user)

    return db.atomic(change)
