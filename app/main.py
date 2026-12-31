import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import accounts, auth, boards, budget, charts, checks, groups, llm, login, mcp_http, memory, metrics, semantic, store, trash, warehouse
from .boards import Question, Text
from .store import event, now

log = logging.getLogger("app")
STATIC = Path(__file__).parent / "static"
EXPLORE_ROUNDS = 2
LLM_ERRORS = llm.ERRORS


@asynccontextmanager
async def lifespan(app):
    async with boards.timer(app), mcp_http.running(app):
        yield


app = FastAPI(title="AI分析", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
ai = llm.create()
db = app.state.db = store.create()
groups.alone(db)
app.state.ai = ai
ai.db = db


@app.middleware("http")
async def safer(request: Request, call_next):
    """ほかのサイトの枠の中に出させない（見えない枠に重ねて、押させる攻撃を防ぐ）。種類を推測させず、データをブラウザに残させない。"""
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.include_router(login.router)
app.include_router(groups.router)
app.include_router(boards.router)
app.include_router(memory.router)
app.include_router(trash.router)

User = Annotated[str, Depends(auth.user)]
Admin = Annotated[str, Depends(auth.admin)]


def asker(chat: dict) -> groups.Access:
    """質問した人の、いまの権限。chat["user"] は利用者のID、chat["who"] はそのときのメール。
    処理の途中で削除されたり、同じメールの別人に替わったりしていたら、何も見せない。"""
    who = groups.access(db, chat.get("who") or chat["user"])
    return who if who.id == chat["user"] else groups.Access(who.email, set(), key="")


def ai_for(chat: dict, who: groups.Access):
    """その質問で選ばれたモデルと、質問した人のメモリで呼ぶ。データの説明は、その人が見られる表だけ。"""
    return ai.using(chat.get("model"), memory.for_ai(db, who), who.describe())


def visible(chat: dict, who: groups.Access) -> bool:
    """過去の質問も、いまの権限で見せる。文章には、SQLで読んでいない表の話も出るので、AIに教えた表を全部見られるときだけ出す。"""
    if not who.limited or chat["status"] in ("planning", "failed") and not chat.get("sql"):
        return True
    if chat.get("sql") and not who.covers(chat.get("tables")):  # SQLを読み直さず、動かす前に確かめた記録で決める
        return False
    return who.covers(chat.get("saw")) and all(who.covers(e.get("tables")) for e in chat.get("extras") or [])


def fail(chat: dict, error: Exception, message: str) -> dict:
    log.exception("処理に失敗 chat=%s", chat["id"], exc_info=error)
    chat.update(status="failed", message=message)
    event(chat, "失敗", detail=f"{type(error).__name__}: {str(error)[:300]}")
    db.save(chat)
    return chat


BROKEN = "この質問に答える集計を作れませんでした。聞き方を変えて、もう一度お試しください。"
NOT_ENOUGH = "あなたが見られるデータだけでは答えられません。必要なデータがあれば、管理者に相談してください。"


def plan(chat: dict) -> dict:
    who = asker(chat)
    chat["definitions"] = who.definitions(semantic.load(db)["definitions"])  # どの定義で答えたかを残す
    chat["saw"] = sorted({*chat.get("saw", []), *who.saw()})  # 条件を直す前のやり取りも、AIに渡している
    planner, tables = ai_for(chat, who), None
    try:
        result = planner.plan(chat["question"], chat["history"], chat["definitions"])
        if result.can_answer:
            try:
                tables = who.test(result.sql)
            except warehouse.QueryError as e:  # 利用者に条件を見せる前に、動かないSQLを1回だけ直させる
                event(chat, "SQLの誤りを直す", detail=str(e)[:300], sql=result.sql)
                wrong = {"条件": result.conditions, "修正依頼": f"条件は変えず、SQLの誤りだけを直す。前のSQL: {result.sql}\n誤り: {str(e)[:500]}"}
                result = planner.plan(chat["question"], [*chat["history"], wrong], chat["definitions"])
                try:
                    tables = who.test(result.sql) if result.can_answer else None
                except warehouse.QueryError as again:  # 読む表を確かめられないSQLは、見せも動かしもしない
                    event(chat, "SQLの誤りが直らない", detail=str(again)[:300], sql=result.sql)
                    result = result.model_copy(update={"can_answer": False, "conditions": [], "sql": "", "message": BROKEN if who.can(result.sql) else NOT_ENOUGH})
    except LLM_ERRORS as e:
        return fail(chat, e, budget.sorry(e))
    chat.update(status="waiting" if result.can_answer else "declined",
                message=result.message, conditions=result.conditions, sql=result.sql, tables=tables, chart=result.chart)
    memory.learn(db, who, result.remember, chat["id"])
    event(chat, "条件を提示" if result.can_answer else "回答できないと返答",
          message=result.message, conditions=result.conditions, sql=result.sql)
    db.save(chat)
    return chat


def with_chart(shown: dict, chat: dict) -> dict:
    """グラフは保存せず、表示のたびに結果の表から作る。前の記録もそのまま見られる。"""
    return {**shown, "chart": charts.build(chat.get("result"), chat.get("chart")),
            "extras": [{**e, "chart": charts.build(charts.only(e["result"], e["columns"]))} for e in chat.get("extras") or []]}


def view(chat: dict) -> dict:
    """利用者に返す項目。内部のエラーや記録は管理画面だけに出す。"""
    who = asker(chat)
    if not visible(chat, who):
        return {k: chat[k] for k in ("id", "question", "created_at")} | {"status": "hidden", "message": f"{groups.NO_LONGER}。"}
    keys = ("id", "question", "status", "message", "conditions", "sql", "result", "answer", "issues", "rating", "created_at")
    # 待っている間に、どこまで進んだかを見せる
    steps = [e.get("message") or e["kind"] for e in chat["events"] if e["kind"] in ("集計", "追加の集計", "回答")] if chat["status"] == "running" else []
    return with_chart({k: chat.get(k) for k in keys} | {"model": chat.get("model") and llm.label(chat["model"]), "report": chat.get("report"),
                       "learned": memory.learned(db, who, chat["id"]), "steps": ["回答の文章" if len(s) > 60 else s for s in steps]}, chat)


def own_chat(chat_id: str, email: str) -> dict:
    chat = db.get(chat_id)
    if not chat or chat["user"] != auth.identity(db, email):
        raise HTTPException(404, "見つかりません")
    return chat


def readable_chat(chat_id: str, email: str) -> dict:
    chat = own_chat(chat_id, email)
    if not visible(chat, groups.access(db, email)):
        raise HTTPException(403, groups.NO_LONGER)
    return chat


def waiting_chat(chat_id: str, email: str) -> dict:
    chat = readable_chat(chat_id, email)
    if chat["status"] != "waiting":
        raise HTTPException(409, "この質問はすでに処理されています")
    return chat


@app.get("/api/me")
def me(request: Request, email: User):
    who = groups.access(db, email)
    seen = who.tables()
    return {"user": email, "admin": auth.is_admin(request, email), "lead": who.limited and "lead" in who.groups.values(),
            "login": auth.MODE == "login", "mcp": bool(getattr(app.state, "mcp", None)), "handed": sum((m.get("handed") or {}).get("to") == who.id for m in who.known), "examples": getattr(ai, "examples", []) if seen else [],
            "models": [{"id": m, "name": llm.label(m)} for m in ai.models],
            "note": warehouse.source.note, "starters": [text for text, needs in warehouse.source.starters.items() if who.covers(needs)],
            "tables": [(t["description"] or t["name"]).split("。")[0] for t in seen], "nothing": "" if seen else groups.NOTHING}


@app.get("/api/chats")
def own_chats(email: User):
    """自分の質問の履歴。新しい300件まで。"""
    keys = ("id", "question", "status", "created_at")
    mine = auth.identity(db, email)
    return [{k: c[k] for k in keys} for c in db.asked(mine, 300)]


@app.get("/api/chats/{chat_id}")
def own_detail(chat_id: str, email: User):
    return view(own_chat(chat_id, email))


@app.post("/api/chats", dependencies=[Depends(auth.from_app)])
def ask(body: Question, email: User):
    """モデルは管理者が許した中からだけ選べる。直しも集計も、最初に選んだモデルで続ける。"""
    who = groups.access(db, email)
    groups.need_data(who)
    model = boards.chosen(ai, body.model)
    return view(plan(store.new_chat(who.id, body.text.strip(), who=email, **({"model": model} if model else {}))))


@app.post("/api/chats/{chat_id}/revise", dependencies=[Depends(auth.from_app)])
def revise(chat_id: str, body: Text, email: User):
    chat = waiting_chat(chat_id, email)
    if not db.claim(chat, "planning"):
        raise HTTPException(409, "この質問はすでに処理されています")
    chat["history"].append({"条件": chat["conditions"], "修正依頼": body.text.strip()})
    event(chat, "条件の修正依頼", message=body.text.strip())
    return view(plan(chat))


def explore(chat: dict, requests: list[str], result: dict) -> tuple[list[dict], list[str]]:
    """了承された条件のまま、内訳などを追加で調べる。1回目の結果を見て、もう1回だけ掘れる。
    ここで失敗しても、了承された集計の答えは返す。"""
    extras = []
    for _ in range(EXPLORE_ROUNDS):
        who = asker(chat)  # 集計には数分かかる。その間に外されていたら、続きは読ませない
        if not visible({**chat, "extras": extras}, who):
            return [], []
        chat["saw"] = sorted({*chat["saw"], *who.saw()})
        try:
            queries = ai_for(chat, who).explore(chat["question"], requests, chat["conditions"], chat["sql"], result, extras, chat["definitions"])[:3]
        except LLM_ERRORS as e:
            log.exception("追加の集計を決められない chat=%s", chat["id"])
            event(chat, "追加の集計に失敗", detail=f"{type(e).__name__}: {str(e)[:300]}")
            return extras, ["内訳の追加の集計を、最後まで実行できませんでした。"]
        done = len(extras)
        for q in queries:
            try:
                found, tables = who.read(q.sql)
                extras.append({"title": q.title, "sql": q.sql, "columns": q.columns, "result": found, "tables": tables})
                event(chat, "追加の集計", message=q.title, rows=len(extras[-1]["result"]["rows"]), sql=q.sql)
                db.save(chat)  # 画面が進み具合を読む
            except warehouse.QueryError as e:
                event(chat, "追加の集計に失敗", message=q.title, detail=str(e)[:300], sql=q.sql)
        if len(extras) == done:
            break
    return extras, []


@app.post("/api/chats/{chat_id}/confirm", dependencies=[Depends(auth.from_app)])
def confirm(chat_id: str, email: User):
    """実行するのは保存済みのSQLだけ。画面からSQLは受け取らない。"""
    chat = waiting_chat(chat_id, email)
    if not db.claim(chat, "running"):
        raise HTTPException(409, "この質問はすでに処理されています")
    chat["status"] = "running"
    event(chat, "条件を了承")
    question, conditions, sql = chat["question"], chat["conditions"], chat["sql"]
    requests = [h["修正依頼"] for h in chat["history"]]
    who = asker(chat)
    chat["saw"] = sorted({*chat.get("saw", []), *who.saw()})
    try:
        result, chat["tables"] = who.read(sql)
    except warehouse.QueryError as e:
        return view(fail(chat, e, "集計に失敗しました。聞き方を変えて、もう一度お試しください。"))
    event(chat, "集計", rows=len(result["rows"]))
    db.save(chat)
    extras, problems = explore(chat, requests, result) if result["rows"] else ([], [])
    try:
        report = ai_for(chat, who).answer(question, requests, conditions, result, extras)
    except LLM_ERRORS as e:
        return view(fail(chat, e, budget.sorry(e)))
    answer = "\n\n".join(part for part in (report.text, "\n".join(f"・{p.title}。{p.text}" for p in report.points), report.next) if part)
    event(chat, "回答", message=answer)
    db.save(chat)

    issues = problems + checks.run(conditions, sql, result, answer, extras)
    event(chat, "プログラムのチェック", issues=issues)
    try:
        review = ai.using(chat.get("model"), data=who.describe()).review(question, requests, conditions, sql, result, extras, answer,
                           chat["definitions"])
        found = review.issues or (["AIのチェックが、内容の確認を勧めています。"] if review.suspicious else [])
        event(chat, "AIのチェック", issues=found)
    except LLM_ERRORS as e:  # チェックできなかったことを、問題なしと見せない
        log.exception("チェックに失敗 chat=%s", chat_id)
        found = ["AIのチェックを実行できませんでした。"]
        event(chat, "AIのチェックに失敗", detail=f"{type(e).__name__}: {str(e)[:300]}")
    chat.update(status="answered", result=result, extras=extras, answer=answer, report=report.model_dump(), issues=issues + found)
    db.save(chat)
    return view(chat)


class Rating(BaseModel):
    rating: Literal["良い", "普通", "悪い"]
    comment: str = Field(default="", max_length=500)


@app.post("/api/chats/{chat_id}/rating", dependencies=[Depends(auth.from_app)])
def rate(chat_id: str, body: Rating, email: User):
    """本人が、答え終わった質問に付ける。付け直せば新しいほうが残り、前の評価は経過で分かる。"""
    chat = readable_chat(chat_id, email)
    if chat["status"] not in semantic.FINISHED:
        raise HTTPException(409, "回答が出てから評価できます")
    chat["rating"] = {"評価": body.rating, "コメント": body.comment.strip()}
    event(chat, "利用者の評価", message=body.rating + (f"\n{body.comment.strip()}" if body.comment.strip() else ""))
    db.save(chat)
    return view(chat)


@app.get("/api/admin/chats")
def admin_list(email: Admin):
    keys = ("id", "created_at", "user", "question", "status")
    names = accounts.ids(db) if auth.MODE == "login" else {}
    return [{**{k: c[k] for k in keys}, "user": accounts.called(names, c["user"], c.get("who") or c["user"]), "via": c.get("via", ""), "model": llm.label(c.get("model") or ""), "revisions": len(c["history"]), "issues": len(c.get("issues") or []),
             "rating": c.get("rating")}
            for c in db.recent(300)]


@app.get("/api/admin/chats/{chat_id}")
def admin_detail(chat_id: str, email: Admin):
    chat = db.get(chat_id)
    if not chat:
        raise HTTPException(404, "見つかりません")
    return with_chart({**chat, "user": accounts.called(accounts.ids(db) if auth.MODE == "login" else {}, chat["user"], chat.get("who") or chat["user"]), "model": llm.label(chat.get("model") or "")}, chat)


@app.get("/api/admin/budget")
def ai_budget(email: Admin):
    return {"limit": budget.limit(), "spent": round(budget.spent(db), 2)}


def semantic_view(state: dict) -> dict:
    new = semantic.new_count(state, db.recent(semantic.MAX_CHATS))
    return {**state, "new": new, "due": new >= semantic.AUTO_AFTER,
            "tables": [{"name": t["name"], "title": (t["description"] or t["name"]).split("。")[0]} for t in warehouse.source.tables()]}


@app.get("/api/admin/semantic")
def semantic_state(email: Admin):
    return semantic_view(semantic.load(db))


analyzing = threading.Lock()


@app.post("/api/admin/semantic/analyze", dependencies=[Depends(auth.from_app)])
def semantic_analyze(email: Admin):
    if not analyzing.acquire(blocking=False):
        raise HTTPException(409, "いま分析しています。少し待ってから開き直してください")
    try:
        return semantic_view(semantic.analyze(db, ai, now()))
    except LLM_ERRORS as e:
        log.exception("改善提案の作成に失敗")
        raise HTTPException(502, budget.sorry(e)) from e
    finally:
        analyzing.release()


class Decision(BaseModel):
    accept: bool
    description: str = Field(default="", max_length=1000)
    expression: str | None = Field(default=None, max_length=metrics.MAX_LENGTH)
    unit: Literal[metrics.UNITS] | None = None
    tables: list[Annotated[str, Field(max_length=300)]] | None = Field(default=None, max_length=2000)


@app.post("/api/admin/semantic/proposals/{proposal_id}", dependencies=[Depends(auth.from_app)])
def semantic_decide(proposal_id: str, body: Decision, email: Admin):
    try:
        state = semantic.decide(db, proposal_id, body.accept, body.description, body.expression, body.unit, email, now(), body.tables)
    except warehouse.ExpressionError as e:
        raise HTTPException(400, f"採用していません。{e}。式を直すか、空にすると文だけの定義として採用できます") from e
    if not state:
        raise HTTPException(404, "この提案はすでに処理されています")
    return semantic_view(state)


class About(BaseModel):
    name: str = Field(max_length=200)
    tables: list[Annotated[str, Field(max_length=300)]] = Field(max_length=2000)


@app.post("/api/admin/semantic/tables", dependencies=[Depends(auth.from_app)])
def semantic_tables(body: About, email: Admin):
    """定義がどの表の話か。その表を全部見られる人にだけ、定義を見せる。"""
    if not semantic.relate(db, body.name, body.tables):
        raise HTTPException(404, "この定義は、もうありません")
    return semantic_view(semantic.load(db))


@app.get("/")
def page(email: User):
    return FileResponse(STATIC / "index.html", headers=FRESH)


@app.get("/api/data")
def data(email: User):
    """AIに渡しているのと同じ、表と列の説明。行の中身は出さない。"""
    s, who = warehouse.source, groups.access(db, email)
    return {"name": s.name, "note": s.note, "main": s.main_table, "tables": who.tables(), "definitions": who.definitions(semantic.load(db)["definitions"]),
            "nothing": "" if who.tables() else groups.NOTHING}


@app.get("/board")
@app.get("/board/{board_id}")
def board_page(email: User, board_id: str = ""):
    return FileResponse(STATIC / "board.html", headers=FRESH)


@app.get("/memory")
def memory_page(email: User):
    return FileResponse(STATIC / "memory.html", headers=FRESH)


@app.get("/trash")
def trash_page(email: User):
    return FileResponse(STATIC / "trash.html", headers=FRESH)


@app.get("/data")
def data_page(email: User):
    return FileResponse(STATIC / "data.html", headers=FRESH)


@app.get("/group")
def group_page(email: User):
    """グループの責任者用。中身は /api/groups が、役割を確かめてから返す。"""
    return FileResponse(STATIC / "group.html", headers=FRESH)


@app.get("/admin")
def admin_page(email: Admin):
    return FileResponse(STATIC / "admin.html", headers=FRESH)


FRESH = {"Cache-Control": "no-cache"}  # 更新後に、古い画面と新しい部品が混ざらないようにする
VENDOR = {"echarts-6.1.0.common.min.js", "LICENSE-echarts.txt", "NOTICE-echarts.txt", "LICENSE-zrender.txt", "LICENSE-d3.txt"}


@app.get("/assets/vendor/{name}")
def vendor(name: str):
    if name not in VENDOR:
        raise HTTPException(404)
    return FileResponse(STATIC / "vendor" / name, headers={"Cache-Control": "public, max-age=31536000"})


@app.get("/assets/{name}")
def asset(name: str):
    if name not in {"style.css", "lang.js", "common.js", "chart.js", "groups.js"}:
        raise HTTPException(404)
    return FileResponse(STATIC / name, headers=FRESH)


if url := mcp_http.choose(os.environ, auth.MODE):  # ほかのどの画面とも重ならないよう、最後に足す
    mcp_http.install(app, url)
