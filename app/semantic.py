"""セマンティックレイヤー（言葉と指標の定義）と、その改善提案。
定義は少なく始め、やり取り（質問画面とMCP）の記録から必要になったものだけを、人の判断で足していく。"""
import re
import threading
import uuid

from . import metrics, warehouse

# 接続先が違えば列も違うので、定義は分けて持つ
KEY = "semantic" + (f"_{warehouse.source.key}" if warehouse.source.key else "")
MAX_CHATS = 60
PER_PERSON = 20  # 1人の記録は、まずここまで。ほかの人の分を入れて、まだ空いていれば足す
AUTO_AFTER = 5  # 前回の分析のあと、これだけ新しいやり取りがたまったら自動で分析する
COMMON = {"日付", "日次", "記録", "履歴", "対象", "名前", "状態"}  # どの表の話かの手がかりにならない言葉
FINISHED = ("answered", "declined")
START = [{"name": "売上", "description": "完了した注文（status が completed）の注文金額 amount の合計。キャンセルは除く",
          "expression": "sum(amount) filter (where status = 'completed')", "unit": "円", "tables": ["orders"]}] if warehouse.source.sample else []

# 集計条件とSQLの書き方。質問画面のAIと、MCPでつないだAIの両方に渡す
CONDITION_RULES = """- conditions: 利用者が数秒で読んで判断できるよう、3〜5個、各40字以内。SQLを読めない人の言葉で書く
  - 必ず入れるのは、指標の定義と除外するもの（1つにまとめる）、日付の基準と期間、集計の単位
  - ほかは、違えば答えが大きく変わるものだけ。並び順、0件の扱い、データの不備への備え、列の説明は書かない
  - 金額を扱い、税込みか税抜きかが列の説明で分からないなら、区別できないことを1つ入れる
  - 質問に書かれておらず、あなたが仮に決めた条件は、末尾に「（仮）」を1回だけ付ける
"""
SQL_RULES = """- 「定義」にある言葉は、その定義どおりに使う。expression があれば、それは中心の表に対する集計式。計算は書き換えず、この式のまま使う（結合するときに列へ表の別名を付けるのと、最後の丸めだけはよい）。定義で決まっている条件には（仮）を付けない。ただし、利用者の修正依頼があればそちらを優先する
- sql: @SQL@のSELECT文1つ。@RULES@。質問に必要な列だけの、できるだけ単純な形にする。計算した値は、金額なら整数、倍率は小数2桁、割合は小数1桁に丸める。conditions と完全に一致させる。列名は日本語の別名にし、数字の列は末尾に単位を（円）（件）（人）（%）（倍）のように付ける。月は 'YYYY-MM' の文字にする。時間は古い順、曜日のように順番のある区分はその順、ほかは値の大きい順に並べる。"""
RULES = CONDITION_RULES + SQL_RULES

lock = threading.Lock()


def fill(text: str, data: str | None = None) -> str:
    """データの説明とSQLの書き方は、接続先から受け取る。data は、その人が見られる表だけの説明。"""
    s = warehouse.source
    return (text.replace("@SQL@", s.name).replace("@RULES@", s.sql_rules).replace("@EXAMPLE@", s.expression_example)
            .replace("@DATA@", s.describe() if data is None else data))


def spoken() -> dict[str, set[str]]:
    """文に出てくれば、その表の話だと分かる言葉 {言葉: 表}。表と列の説明の、最初の区切りまでから拾う。"""
    homes: dict[str, set[str]] = {}
    for t in warehouse.source.tables():
        for text in (t["description"], *(c["description"] for c in t["columns"])):
            for word in re.findall(r"[一-龥々]{2,}|[ァ-ヶー]{2,}", re.split(r"[。、・（(:：=［\[]", text)[0]):
                if word not in COMMON:
                    homes.setdefault(word, set()).add(t["name"])
    return homes


def about(definition: dict) -> list[str] | None:
    """定義がどの表の話か。文に出てくる表と列の名前から決める。式は中心の表のもの。決められなければ None で、人が選ぶまで管理者にだけ見せる。
    日本語だけの手がかりは、広めに拾う。拾いすぎても、見せる相手が減るだけで済む。"""
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", f"{definition['description']} {definition.get('expression') or ''}"))
    main, found = warehouse.source.main_table, set()
    if definition.get("expression"):
        found.add(main)
    homes: dict[str, set[str]] = {}
    for t in warehouse.source.tables():
        if t["name"].rsplit(".", 1)[-1] in words:
            found.add(t["name"])
        for c in t["columns"]:
            homes.setdefault(c["name"], set()).add(t["name"])
    seen = [homes[w] for w in words & homes.keys()]
    if found or seen:
        seen += [home for word, home in spoken().items() if word in definition["description"]]
    found |= {name for home in seen if len(home) == 1 for name in home}
    if any(not home & found for home in seen):  # いくつもの表にある列の名前だけでは、どれの話か分からない
        return None
    return sorted(found) or None


def load(db) -> dict:
    state = db.get_setting(KEY) or {"definitions": START, "proposals": [], "decisions": [], "summary": "",
                                   "analyzed_at": "", "analyzed": 0}
    # 式を持たせる前に保存した「売上」に、式を補う。文が変えられていれば、式と食い違うので補わない
    state["definitions"] = [
        START[0] if START and "expression" not in d and d["description"] == START[0]["description"] and d["name"] == START[0]["name"]
        else d for d in state["definitions"]]
    state["definitions"] = [d if "tables" in d else {**d, "tables": about(d)} for d in state["definitions"]]
    return state


def plain(definitions: list[dict]) -> list[dict]:
    """AIに渡す形。"""
    return [{k: v for k, v in d.items() if k != "tables"} for d in definitions]


def checked(tables: list[str] | None) -> list[str] | None:
    """人が選んだ、関係する表。1つも選んでいなければ、まだ分からないものとして扱う。"""
    return sorted(set(tables) & {t["name"] for t in warehouse.source.tables()}) or None if tables else None


def relate(db, name: str, tables: list[str]) -> bool:
    with lock:
        state = load(db)
        if not any(d["name"] == name for d in state["definitions"]):
            return False
        state["definitions"] = [{**d, "tables": checked(tables)} if d["name"] == name else d for d in state["definitions"]]
        db.put_setting(KEY, state)
    return True


def expression_error(expression: str) -> str:
    if not expression:
        return ""
    try:
        metrics.check(expression)
    except warehouse.ExpressionError as e:
        return str(e)
    return ""


def new_count(state: dict, chats: list[dict]) -> int:
    return sum(c["status"] in FINISHED and c["created_at"] > state["analyzed_at"] for c in chats)


def pick(chats: list[dict]) -> list[dict]:
    """分析に使うやり取り。1人がたくさん使っても、ほかの人の分が押し出されないようにする。"""
    count, first, rest = {}, [], []
    for c in chats:
        count[c["user"]] = count.get(c["user"], 0) + 1
        (first if count[c["user"]] <= PER_PERSON else rest).append(c)
    return sorted([*first, *rest][:MAX_CHATS], key=lambda c: c["created_at"], reverse=True)


def analyze(db, ai, now: str) -> dict:
    """結果の数字や利用者名は渡さない。定義の改善には要らないため。"""
    chats = pick([c for c in db.recent(MAX_CHATS * 10) if c["status"] in FINISHED])
    if not chats:
        return load(db)
    records = [{"番号": i, "質問": c["question"], "答えられたか": c["status"] == "answered",
                "条件の修正依頼": [h["修正依頼"] for h in c["history"]], "最後の条件": c.get("conditions") or [],
                "答えられない理由": c["message"] if c["status"] == "declined" else "",
                "チェックの指摘": c.get("issues") or [], "利用者の評価": c.get("rating")} for i, c in enumerate(chats, 1)]
    state = load(db)
    found = ai.improve(plain(state["definitions"]), records, state["decisions"])
    with lock:
        state = load(db)  # 分析中に定義が変わっていても、消さない
        names = {d["name"] for d in state["definitions"]}
        proposals = []
        for p in found.proposals[:5]:
            evidence = [{"id": chats[n - 1]["id"], "question": chats[n - 1]["question"]}
                        for n in dict.fromkeys(p.evidence) if 1 <= n <= len(chats)]
            exists = p.name in names
            if not evidence or (p.kind == "定義を削除" and not exists):
                continue
            kind = p.kind
            if kind in ("定義を追加", "定義を変更"):
                kind = "定義を変更" if exists else "定義を追加"
            proposals.append({"id": uuid.uuid4().hex, "kind": kind, "name": p.name, "description": p.description,
                              "expression": p.expression.strip(), "unit": p.unit,
                              "expression_error": expression_error(p.expression.strip()),
                              "reason": p.reason, "evidence": evidence,
                              "tables": about({"description": p.description, "expression": p.expression.strip()})})
        state.update(proposals=proposals, summary=found.summary, analyzed_at=now, analyzed=len(chats))
        db.put_setting(KEY, state)
    return state


def decide(db, proposal_id: str, accept: bool, description: str, expression: str | None, unit: str | None,
           email: str, now: str, tables: list[str] | None = None) -> dict | None:
    """expression が空なら、文だけの定義として採用する。使えない式は warehouse.ExpressionError で知らせ、採用しない。"""
    with lock:
        state = load(db)
        proposal = next((p for p in state["proposals"] if p["id"] == proposal_id), None)
        if not proposal:
            return None
        text = description.strip() or proposal["description"]
        expression = (proposal.get("expression", "") if expression is None else expression).strip()
        unit = proposal.get("unit", "") if unit is None else unit
        definition = {"name": proposal["name"], "description": text, "expression": expression,
                      "unit": unit if expression else ""}
        definition["tables"] = about(definition) if tables is None else checked(tables)
        if accept and proposal["kind"] != "データの追加を検討":
            if expression and proposal["kind"] != "定義を削除":
                metrics.check(expression)
            rest = [d for d in state["definitions"] if d["name"] != proposal["name"]]
            if proposal["kind"] == "定義を削除":
                state["definitions"] = rest
            elif any(d["name"] == proposal["name"] for d in state["definitions"]):
                state["definitions"] = [definition if d["name"] == proposal["name"] else d
                                        for d in state["definitions"]]
            else:
                state["definitions"] = [*rest, definition]
        state["proposals"] = [p for p in state["proposals"] if p["id"] != proposal_id]
        state["decisions"] = [{"at": now, "by": email, "判断": "採用" if accept else "見送り", "種類": proposal["kind"],
                               "name": proposal["name"], "description": text, "expression": expression},
                              *state["decisions"]][:50]
        db.put_setting(KEY, state)
    return state
