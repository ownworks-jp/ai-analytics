"""グループと、見られるデータ。グループごとに見られる表を決め、その人が入っているグループの表を合わせたものだけを見せる。
データを渡す場所は、必ずここの Access を通す。守りは2つ重ねる。
1. SQLを調べ、読む表を見つける（needs）
2. DuckDBは、1で見つけた表だけがある場所で動かす。BigQueryは、読む表をBigQuery自身に答えさせ、1と食い違えば止める（run_only）
確かめた表は結果と一緒に残し、あとで見せてよいかは、SQLを読み直さずにその記録で決める（covers）。
行ごとの制限を足すときは、run_only を変えればよい。"""
import re
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import accounts, auth, marts, warehouse
from .accounts import Refused
from .store import now

DENIED = "使える表の一覧にないものを読んでいるか、読む表を確かめられないSQLです"
NOTHING = "見られるデータがまだありません。管理者に、グループへの追加を頼んでください"
RENAME = "。途中の結果（with）の名前が、表やマートと重なっていることもある。step_1 のような別の名前にする"
NO_LONGER = "いまの権限では見られないデータを使っています"
MAX_LOG = 100


def needs(sql: str, known: list[dict], trial: list[dict] = (), depth: int = 0) -> tuple[frozenset[str], frozenset[str]]:
    """SQLが読む元の表と、使うマート。マートは、その元の表までたどる。読み取れなければ QueryError。"""
    full, short, inside = warehouse.source.refs(sql)
    every, made = {t["name"] for t in warehouse.source.tables()}, {m["name"]: m for m in [*trial, *known]}
    if not full <= every:
        raise denied(sql)
    tables, used = set(full), set()
    for name in short:
        if name in every:  # 途中の結果に同じ名前を付けていても、元の表を読むものとして扱う
            tables.add(name)
        elif name in made and depth < 3:
            try:
                more, below = needs(made[name]["sql"], known, trial, depth + 1)
            except warehouse.QueryError as e:  # マートの中の誤りを返すと、その名前のマートがあると分かる
                raise denied(sql) from e
            tables |= more | set(made[name].get("tables") or ())  # 作ったときに確かめた表も足す
            used |= {name} | below
        elif name not in inside:
            raise denied(sql)
    return frozenset(tables), frozenset(used)


def run_only(sql: str, tables: frozenset[str], used: frozenset[str], known: list[dict], trial: list[dict] = (), names: set[str] | None = None,
             check: bool = False) -> tuple[dict | None, list[str]]:
    """確かめた表だけを読んで集計する。返り値: (結果, 確かめた表)。names があれば、その外の表を読むSQLを止める。check なら集計はしない。"""
    mine = lambda found: [m for m in found if m["name"] in used]
    if warehouse.source.proves and any(m.get("tables") is None for m in mine(known)):
        raise warehouse.QueryError("元の表を確かめていないマートを使っています") if names is None else denied(sql)
    place, written = warehouse.source.scope(tables, used), sql
    sql = marts.expand(sql, mine(known), mine(trial), place)
    tables = tables | place.prove(sql)
    if names is not None and not tables <= names:
        raise denied(written)
    return place.check(sql) if check else place.run(sql), sorted(tables)


def compute(sql: str, known: list[dict], check: bool = False) -> tuple[dict | None, list[str] | None]:
    """誰が見るかに関係なく行う集計（管理者と、ダッシュボードの保存用）。返り値: (結果, 確かめた表)。
    DuckDBでは、読む表を確かめられないSQLも全部の表で動かし、None を返す。それは管理者にしか見せない。"""
    try:
        tables, used = needs(sql, known)
    except warehouse.QueryError:
        if warehouse.source.proves:
            raise
        sql = marts.expand(sql, known)
        return warehouse.source.check(sql) if check else warehouse.run(sql), None
    return run_only(sql, tables, used, known, check=check)


def denied(sql: str) -> warehouse.QueryError:
    """断る理由。見られない表なのか、ない表なのかは区別せず、AIが直せるだけのことを書く。"""
    try:
        named = bool(warehouse.source.refs(sql)[2])
    except warehouse.QueryError:
        named = False
    return warehouse.QueryError(DENIED + (RENAME if named else ""))


class Access:
    """その人が見られるもの。names が None なら全部（管理者と、このPCだけで使う設定）。"""

    def __init__(self, email: str, names: set[str] | None = None, groups: dict[str, str] | None = None, known: list[dict] = (),
                 key: str | None = None):
        self.email, self.names, self.groups, self.known = email, names, groups or {}, list(known)  # groups は {id: member か lead}
        self.id = email if key is None else key  # 質問やダッシュボードの持ち主を表す。メールと違い、別の人に使い回されない

    @property
    def limited(self) -> bool:
        return self.names is not None

    @property
    def admin(self) -> bool:
        """ほかの人のものも消せる、移せる人。このPCだけで使う設定には、ほかの人がいない。"""
        return not self.limited and auth.MODE != "local"

    def tables(self) -> list[dict]:
        return [t for t in warehouse.source.tables() if not self.limited or t["name"] in self.names]

    def saw(self) -> list[str]:
        """いまAIに教える表。会話などの文章に添えておき、あとで見せてよいかを決める。"""
        return [t["name"] for t in self.tables()]

    def covers(self, names: list[str] | None) -> bool:
        """names の表を全部見られるか。何を元にしたか分からない（None）なら、見せない。"""
        return not self.limited or names is not None and set(names) <= self.names

    def describe(self) -> str:
        return warehouse.source.describe(self.names)

    def needs(self, sql: str, trial: list[dict] = ()) -> frozenset[str]:
        return needs(sql, self.known, trial)[0]

    def check(self, sql: str, trial: list[dict] = ()) -> None:
        if self.limited and not self.needs(sql, trial) <= self.names:
            raise warehouse.QueryError(DENIED)

    def can(self, sql: str) -> bool:
        try:
            self.check(sql)
        except warehouse.QueryError:
            return False
        return True

    def read(self, sql: str, trial: list[dict] | None = None, check: bool = False) -> tuple[dict | None, list[str] | None]:
        """返り値: (結果, 確かめた表)。ダッシュボードの部品では trial（まだ表がないマートの案。なければ空）を渡し、マートも読めるようにする。"""
        known = self.known if trial is not None else []
        if not self.limited and not trial:
            return compute(sql, known, check)
        try:
            tables, used = needs(sql, known, trial or ())
        except warehouse.QueryError:
            if self.limited or warehouse.source.proves:
                raise
            sql = marts.expand(sql, known, trial)  # 管理者は全部見られるので、読む表を確かめられなくても動かす
            return warehouse.source.check(sql) if check else warehouse.run(sql), None
        if self.limited and not tables <= self.names:
            raise denied(sql)
        return run_only(sql, tables, used, known, trial or (), self.names, check)

    def run(self, sql: str, trial: list[dict] | None = None, check: bool = False) -> dict | None:
        return self.read(sql, trial, check)[0]

    def test(self, sql: str) -> list[str] | None:
        """集計はせずに、この人の権限で動くSQLかだけを確かめる。返り値は、確かめた表。"""
        return self.read(sql, check=True)[1]

    def marts(self, found: list[dict]) -> list[dict]:
        return [m for m in found if self.covers(m.get("tables"))]

    def definitions(self, found: list[dict]) -> list[dict]:
        """関係する表を全部見られる定義だけ。どの表の話か分からないものは、管理者にだけ見せる。"""
        return [{k: v for k, v in d.items() if k != "tables"} for d in found if self.covers(d.get("tables"))]


def everything(db) -> list[tuple[str, dict]]:
    return db.atomic(lambda tx: tx.find("group"))


def access(db, email: str) -> Access:
    """毎回、いまの所属から決める。外した人には、次の操作から見せない。"""
    if auth.MODE == "local":
        return Access(email, known=marts.load(db))
    key = auth.identity(db, email)
    if not key:  # 処理の途中で、利用者が削除された
        return Access(email, set(), key="")
    mine = [(key, g) for key, g in everything(db) if email in g["members"]]
    names = None if auth.admin_email(db, email) else set().union(*(g["tables"] for _, g in mine))
    return Access(email, names, {team: g["members"][email] for team, g in mine}, marts.load(db), key)


def need_data(who: Access) -> None:
    if not who.tables():
        raise HTTPException(403, NOTHING)


def choices(db, who: Access) -> list[dict]:
    """ダッシュボードを共有できるグループ。管理者は全部、ほかの人は自分が入っているもの。"""
    if auth.MODE == "local":
        return []
    return [{"id": key, "name": g["name"]} for key, g in sorted(everything(db), key=lambda x: x[1]["name"]) if not who.limited or key in who.groups]


# --- 変更。役割は、書き換える直前の最新の中身で確かめる
def _admin(tx, email: str) -> bool:
    if auth.MODE == "login":
        user = tx.get("user", email)
        return bool(user) and user["role"] == "admin"
    return email in accounts.ADMINS


def _group(tx, key: str, by: str, lead: bool = False) -> tuple[dict, bool]:
    """返り値: (グループ, 管理者か)。lead なら、そのグループの責任者にも許す。"""
    group, admin = tx.get("group", key), _admin(tx, by)
    if not admin and not (lead and group and group["members"].get(by) == "lead"):
        raise Refused("このグループの責任者か、管理者だけができます" if lead else "管理者だけが使えます")
    if not group:
        raise Refused("このグループは、もうありません")
    return group, admin


def _named(tx, name: str, but: str = "") -> str:
    name = name.strip()
    if not name:
        raise Refused("グループの名前を書いてください")
    if any(g["name"] == name and key != but for key, g in tx.find("group")):
        raise Refused("同じ名前のグループがあります")
    return name


def create(db, by: str, name: str) -> str:
    key = uuid.uuid4().hex

    def change(tx):
        if not _admin(tx, by):
            raise Refused("管理者だけが使えます")
        title = _named(tx, name)
        tx.put("group", key, {"name": title, "tables": [], "members": {}, "domains": [], "created_at": now()})
        accounts.note(tx, by, "グループを作成", "", key, title)
    db.atomic(change)
    return key


def update(db, by: str, key: str, name: str, tables: list[str], domains: list[str]) -> None:
    every = {t["name"] for t in warehouse.source.tables()}
    domains = sorted({d.strip().lower().lstrip("@") for d in domains if d.strip()})
    if not set(tables) <= every:
        raise Refused("この表は、もうありません。画面を開き直してください")
    if any(not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", d) for d in domains):
        raise Refused("ドメインは example.co.jp の形で書いてください")

    def change(tx):
        group, _ = _group(tx, key, by)
        title, before = _named(tx, name, key), set(group["tables"])
        added, gone = sorted(set(tables) - before), sorted(before - set(tables))
        parts = [f"「{group['name']}」から改名"] * (title != group["name"]) + [f"表を追加: {'、'.join(added)}"] * bool(added) + [
            f"表を外した: {'、'.join(gone)}"] * bool(gone) + [f"招待できるドメイン: {'、'.join(domains) or '制限なし'}"] * (domains != group["domains"])
        tx.put("group", key, {**group, "name": title, "tables": sorted(tables), "domains": domains})
        if parts:
            accounts.note(tx, by, "設定を変更", "。".join(parts), key, title)
    db.atomic(change)


def delete(db, by: str, key: str) -> None:
    def change(tx):
        group, _ = _group(tx, key, by)
        links = [k for k, link in tx.find("link") if link.get("group") == key]
        tx.delete("group", key)
        for k in links:  # このグループへの招待も残さない
            tx.delete("link", k)
        accounts.note(tx, by, "グループを削除", "", key, group["name"])
    db.atomic(change)


def add(db, by: str, key: str, email: str, sure: bool = False) -> dict:
    """登録済みの人はすぐに入れる。まだの人には招待リンクを作り、登録したときに入れる。"""
    email = accounts.normal(email)

    def change(tx):
        group, admin = _group(tx, key, by, lead=True)
        if email in group["members"]:
            raise Refused("すでにこのグループに入っています")
        if not admin:
            accounts.check_domain(group, email)
        user = tx.get("user", email) if auth.MODE == "login" else None
        if auth.MODE == "login" and not user:
            return False
        if (text := accounts.doubt(user)) and not sure:
            raise accounts.Ask(text)
        tx.put("group", key, {**group, "members": {**group["members"], email: "member"}})
        accounts.note(tx, by, "追加", email, key, group["name"])
        return True
    return {} if db.atomic(change) else accounts.issue(db, by, "invite", email, "member", key)


def drop(db, by: str, key: str, email: str) -> None:
    def change(tx):
        group, admin = _group(tx, key, by, lead=True)
        if email not in group["members"]:
            raise Refused("このグループに入っていません")
        if not admin and group["members"][email] == "lead":
            raise Refused("責任者を外せるのは、管理者だけです")
        tx.put("group", key, {**group, "members": {e: r for e, r in group["members"].items() if e != email}})
        accounts.note(tx, by, "外した", email, key, group["name"])
    db.atomic(change)


def set_lead(db, by: str, key: str, email: str, lead: bool) -> None:
    def change(tx):
        group, _ = _group(tx, key, by)
        if email not in group["members"]:
            raise Refused("このグループに入っていません")
        tx.put("group", key, {**group, "members": {**group["members"], email: "lead" if lead else "member"}})
        accounts.note(tx, by, "責任者にした" if lead else "責任者から外した", email, key, group["name"])
    db.atomic(change)


def overview(db, who: Access) -> dict:
    """管理者には全部、責任者には自分のグループだけ。"""
    admin = not who.limited
    mine = {key: g for key, g in everything(db) if admin or who.groups.get(key) == "lead"}
    log = [e for _, e in db.atomic(lambda tx: tx.find("audit")) if admin or e["group"] in mine]
    doubts = {u["email"]: u.get("unchecked", "") for _, u in db.atomic(lambda tx: tx.find("user"))}
    title = lambda t: (t["description"] or t["name"]).split("。")[0]
    allowed = {t["name"]: title(t) for t in warehouse.source.tables()}
    return {"admin": admin, "tables": [{"name": n, "title": t} for n, t in allowed.items()] if admin else [],
            "groups": [{"id": key, "name": g["name"], "tables": [{"name": n, "title": allowed[n]} for n in g["tables"] if n in allowed], "domains": g["domains"],
                        "members": [{"email": e, "lead": r == "lead", "unchecked": doubts.get(e, "")} for e, r in sorted(g["members"].items(), key=lambda x: (x[1] != "lead", x[0]))]}
                       for key, g in sorted(mine.items(), key=lambda x: x[1]["name"])],
            "log": sorted(log, key=lambda e: e["at"], reverse=True)[:MAX_LOG]}


# --- 入口
def alone(db) -> None:
    """ログインなしでは全部見えるので、グループで分けている保存先は開かない。"""
    if auth.MODE == "local" and everything(db):
        raise RuntimeError("この保存先はグループで見られるデータを分けているため、AUTH_MODE=local では開けません。AUTH_MODE=login で起動してください")


def only_shared() -> None:
    if auth.MODE == "local":  # 使う人が1人だけなので、分けるものがない
        raise HTTPException(404)


router = APIRouter(dependencies=[Depends(only_shared)])
FROM_APP = [Depends(auth.from_app)]
User = Annotated[str, Depends(auth.user)]
Email = Annotated[str, Field(max_length=254)]


def done(request: Request, email: str, action, *args) -> dict:
    db = request.app.state.db
    try:
        link = action(db, email, *args)
    except Refused as e:
        raise HTTPException(400, str(e)) from e
    except accounts.Ask as e:
        raise HTTPException(409, {"ask": e.texts}) from e
    return overview(db, access(db, email)) | ({"link": link} if isinstance(link, dict) and link else {})


@router.get("/api/groups")
def read(request: Request, email: User):
    who = access(request.app.state.db, email)
    if who.limited and "lead" not in who.groups.values():
        raise HTTPException(403, "グループの責任者か、管理者だけが見られます")
    return overview(request.app.state.db, who)


class Name(BaseModel):
    name: str = Field(min_length=1, max_length=40)


class Settings(Name):
    tables: list[Annotated[str, Field(max_length=300)]] = Field(max_length=2000)
    domains: list[Annotated[str, Field(max_length=100)]] = Field(max_length=20)


class Member(BaseModel):
    email: Email


class Add(Member):
    sure: bool = False


class Lead(Member):
    lead: bool


@router.post("/api/groups", dependencies=FROM_APP)
def make(body: Name, request: Request, email: User):
    return done(request, email, create, body.name)


@router.post("/api/groups/{key}", dependencies=FROM_APP)
def change(key: str, body: Settings, request: Request, email: User):
    return done(request, email, update, key, body.name, body.tables, body.domains)


@router.post("/api/groups/{key}/delete", dependencies=FROM_APP)
def remove(key: str, request: Request, email: User):
    return done(request, email, delete, key)


@router.post("/api/groups/{key}/add", dependencies=FROM_APP)
def join(key: str, body: Add, request: Request, email: User):
    return done(request, email, add, key, body.email, body.sure)


@router.post("/api/groups/{key}/drop", dependencies=FROM_APP)
def leave(key: str, body: Member, request: Request, email: User):
    return done(request, email, drop, key, body.email.strip().lower())


@router.post("/api/groups/{key}/lead", dependencies=FROM_APP)
def appoint(key: str, body: Lead, request: Request, email: User):
    return done(request, email, set_lead, key, body.email.strip().lower(), body.lead)
