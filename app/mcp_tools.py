"""MCPの道具。手元用（mcp_server.py）とログイン付きの入口（mcp_http.py）で同じものを使う。
条件を考えて結果を説明するのは、つないだ側のAI。ここではAIを呼ばず、定義を渡し、SQLを安全に実行し、記録する。"""
from collections.abc import Callable
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import checks, groups, semantic, store, warehouse

INSTRUCTIONS = """社内データの集計。次の順で使う。
1. describe_data で、言葉の定義、テーブル、条件とSQLの書き方を読む
2. 集計条件を箇条書きで利用者に見せ、「この条件でよいか」を聞いて返事を待つ。質問になく仮に決めた条件には「（仮）」を付ける
3. 利用者が了承してから run_query を呼ぶ。了承を得ずに呼ばない
4. 数字は返ってきた表の値をそのまま使い、集計条件と、チェックで見つかった点を添えて答える"""
Line = Annotated[str, Field(min_length=1, max_length=500)]


def create(caller: Callable[[], tuple], count: Callable | None = None, **settings) -> MCPServer:
    """caller は、呼び出しのたびに (保存先, その人のいまの権限) を返す。使わせないときは ToolError。
    count(保存先, 権限) は、集計の回数を数え、上限なら ToolError。手元用では数えない。"""
    server = MCPServer("ai-analytics", instructions=INSTRUCTIONS, **settings)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def describe_data() -> dict:
        """言葉と指標の定義（セマンティックレイヤー）、使えるテーブルと列、集計条件とSQLの書き方を返す。
        データについて聞かれたら、最初に必ず読む。定義は途中で変わるので、質問ごとに読み直す。"""
        db, who = caller()
        data = who.describe()
        marts = [{k: m[k] for k in ("name", "description", "grain", "sql")} for m in who.marts(who.known)]
        return {"定義": who.definitions(semantic.load(db)["definitions"]), "データ": data, "書き方": semantic.fill(semantic.RULES, data)} | (
            {"集計済みの共通の表（マート。名前だけで読める）": marts} if marts else {})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def run_query(
        question: Annotated[Line, Field(description="利用者の質問。言い換えずにそのまま")],
        conditions: Annotated[list[Line], Field(min_length=1, max_length=8, description="利用者に見せて了承された集計条件。仮に決めたものには（仮）を付けたまま")],
        sql: Annotated[str, Field(min_length=1, max_length=10000, description="条件と完全に一致するSELECT文1つ")],
        corrections: Annotated[list[Line], Field(max_length=10, description="条件を見せた後に、利用者が直すよう求めた内容。言葉どおりに、古い順。なければ空")] = [],
    ) -> dict:
        """了承された条件で集計し、結果の表とプログラムのチェック結果を返す。
        呼ぶ前に、集計条件を利用者に見せて了承を得ること。条件を直すよう言われたら、直した条件をもう一度見せ、直した内容を corrections に入れる。
        質問、条件、修正、SQL、結果は記録され、管理者が定義の改善に使う。"""
        db, who = caller()
        if count:
            count(db, who)
        definitions = who.definitions(semantic.load(db)["definitions"])
        chat = store.new_chat(who.id, question, who=who.email, via="MCP", saw=who.saw(), definitions=definitions, conditions=conditions, sql=sql,
                              history=[{"条件": [], "修正依頼": text} for text in corrections])
        for text in corrections:
            store.event(chat, "条件の修正依頼", message=text)
        store.event(chat, "条件とSQLを受け取り", conditions=conditions, sql=sql)
        try:
            result, chat["tables"] = who.read(sql, [])  # 画面からの質問と同じ道を通し、読んだ表も記録する
        except warehouse.QueryError as e:
            store.event(chat, "失敗", detail=str(e)[:300])
            chat.update(status="failed", message="集計に失敗しました。")
            db.save(chat)
            raise ToolError(str(e)[:500]) from e
        issues = checks.run(conditions, sql, result, "", marts=who.known)
        store.event(chat, "集計", rows=len(result["rows"]))
        store.event(chat, "プログラムのチェック", issues=issues)
        chat.update(status="answered", result=result, issues=issues)
        db.save(chat)
        return {"結果": result, "チェックで見つかった点": issues, "注意": "見つかった点がなくても、正しさを保証するものではない"}

    return server


def nothing(who: groups.Access) -> None:
    if not who.tables():
        raise ToolError(groups.NOTHING)
