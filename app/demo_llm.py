"""Claudeを呼ばずに画面と流れを試すための、決まった返答。AIの精度を示すものではない。"""
from . import llm
from .llm import Improvement, Proposal, Review


def Plan(**values):
    return llm.Plan(chart="おまかせ", **values)


NOV = "ordered_at between date '2026-11-01' and date '2026-11-30'"
TAX = "amountが税込みか税抜きかは記録がないため、区別しない"

BY_STORE = "11月の売上を店舗別に見せて"
WHY = "11月の売上が10月より下がったのはなぜ？"
WRONG = "11月のカテゴリ別の売上は？（チェックが働く例）"
MART = "mart_monthly_sales"
FUTURE = "来月の売上はいくらになる？"


def _by_store(cancelled: bool) -> llm.Plan:
    where = NOV if cancelled else f"status = 'completed' and {NOV}"
    return Plan(
        can_answer=True,
        message="2026年11月の売上を店舗別に集計します。",
        conditions=[
            "売上 = 注文金額の合計。" + ("キャンセルも含める" if cancelled else "キャンセルは除く（仮）"),
            "期間は注文日で2026年11月1日〜30日", "店舗ごとに集計（オンラインを含む）", TAX],
        sql=f"select s.store_name as 店舗, sum(o.amount) as \"売上（円）\" from orders o join stores s using (store_id) "
            f"where {where} group by 1 order by 2 desc")


PLANS = {
    WHY: Plan(
        can_answer=True, message="手がかりとして、10月と11月の売上をカテゴリ別に比べます。",
        conditions=["売上 = 注文金額の合計。キャンセルは除く（仮）", "期間は注文日で2026年10月と11月",
                    "カテゴリごとに集計（仮）", TAX, "この集計だけでは原因は特定できない"],
        sql="select category as カテゴリ, sum(amount) filter (month(ordered_at) = 10) as \"10月の売上（円）\", "
            "sum(amount) filter (month(ordered_at) = 11) as \"11月の売上（円）\" from orders where status = 'completed' "
            "and ordered_at between date '2026-10-01' and date '2026-11-30' group by 1 order by 2 desc"),
    # 条件では「キャンセルを除く」と示しながら、SQLで除いていない。わざと入れた誤り。
    WRONG: Plan(
        can_answer=True, message="2026年11月の売上をカテゴリ別に集計します。",
        conditions=["売上 = 注文金額の合計。キャンセルは除く（仮）", "期間は注文日で2026年11月1日〜30日", "カテゴリごとに集計", TAX],
        sql=f"select category as カテゴリ, sum(amount) as \"売上（円）\" from orders where {NOV} group by 1 order by 2 desc"),
    FUTURE: Plan(can_answer=False, conditions=[], sql="",
                 message="このデータにあるのは2026年11月までの実績だけで、将来の売上は答えられません。「月ごとの売上の推移は？」なら集計できます。"),
}


class DemoLLM(llm.BaseLLM):
    models = []  # 決まった返答なので、選ぶ意味がない
    examples = [BY_STORE, WHY, WRONG, FUTURE]

    def plan(self, question, history, definitions):
        if question == BY_STORE:
            return _by_store(any("キャンセルも含" in h["修正依頼"] for h in history))
        if question in PLANS:
            return PLANS[question]
        return Plan(can_answer=False, conditions=[], sql="", message="サンプル表示では、用意した質問だけに答えられます。")

    def explore(self, question, requests, conditions, sql, result, extras, definitions):
        if question != WHY or extras:
            return []
        return [llm.Query(title="10月と11月の注文数と1件あたりの金額", sql="select strftime(ordered_at, '%Y-%m') as 月, count(*) as \"注文数（件）\", "
                          "round(avg(amount)) as \"1件あたり（円）\" from orders where status = 'completed' "
                          "and ordered_at between date '2026-10-01' and date '2026-11-30' group by 1 order by 1", columns=["注文数（件）"])]

    def answer(self, question, requests, conditions, result, extras):
        name, value = result["rows"][0][0], result["rows"][0][-1]
        text = f"最も大きいのは{name}で、{value:,.0f}円でした。"
        if question == WHY:
            text = f"11月の売上は、{name}では{value:,.0f}円でした。原因はこのデータだけでは分かりません。"
            return llm.Answer(text=text, points=[llm.Point(title="注文数も減っている", text=f"11月の注文数は{extras[0]['result']['rows'][1][1]}件でした。")], next="")
        return llm.Answer(text=text, points=[], next="")

    def review(self, question, requests, conditions, sql, result, extras, answer, definitions):
        if question == WRONG:
            return Review(suspicious=True, issues=["条件では「キャンセルは除く」となっていますが、SQLにキャンセルを除く処理がありません。"])
        return Review(suspicious=False, issues=[])

    def outline(self, payload):
        text = payload["依頼"]
        remember = [llm.Remember(text=text.removeprefix("覚えて:").strip(), replaces="")] if text.startswith("覚えて:") else []
        make = lambda **v: llm.Outline(**{"ready": True, "look_only": False, "title": payload["ダッシュボードの名前"] or "売上の状況", "message": "", "items": [],
                                          "conditions": ["売上 = 完了した注文の金額の合計。キャンセルは除く"], "checked": [], "marts": [], "remember": remember, **v})
        if remember or "？" in text:
            return make(ready=False, message="見て、何を決めたいですか？", choices=["売上が落ちた店舗を見つけたい", "仕入れの量を決めたい"])
        if "外して" in text:
            return make(look_only=True, message="最後の部品を外します。", items=[llm.OutlineItem(action="削除", title="", form="棒", shows="")])
        items = [("売上", "数字", "最新の月の売上と前月"), ("売上の推移", "折れ線", "月ごとの売上"), ("店舗別の売上", "棒", "期間全体の店舗ごとの売上")]
        if payload["今の部品"]:
            items = [("カテゴリ別の売上", "棒", "期間全体のカテゴリごとの売上")]
        later = [] if payload["今の部品"] else [llm.OutlineItem(action="追加", title="カテゴリ別の売上", form="棒", shows="期間全体のカテゴリごとの売上", later=True)]
        have = [m["name"] for m in payload["今のマート"]]
        return make(message="毎月の売上の動きをつかむための構成です。", items=[llm.OutlineItem(action="追加", title=t, form=f, shows=s) for t, f, s in items] + later,
                    checked=[llm.MartCheck(name=n, enough=True, reason="月と店舗とカテゴリがある") for n in have],
                    marts=[] if have else [llm.OutlineMart(name=MART, description="1行は月・店舗・カテゴリごとの売上と注文数", reason="今のマートがないため")])

    def board(self, payload):
        now, agreed = payload["今の部品"], payload["了承された構成"]
        total = 'sum("売上（円）")'
        sql = {"売上": f"select {total} filter (where 月 = '2026-11') as \"売上（円）\", {total} filter (where 月 = '2026-10') as \"前月の売上（円）\" from {MART}",
               "売上の推移": f"select 月, {total} as \"売上（円）\" from {MART} group by 1 order by 1",
               "店舗別の売上": f"select store_name as 店舗, {total} as \"売上（円）\" from {MART} join stores using (store_id) group by 1 order by 2 desc",
               "カテゴリ別の売上": f"select カテゴリ, {total} as \"売上（円）\" from {MART} group by 1 order by 2 desc"}
        blank = dict(conditions=[], sql="", columns=[], chart="おまかせ", wide=False)
        changes = [llm.Change(**{**blank, "action": "削除", "id": now[-1]["id"], "title": ""}) if i.action == "削除" else
                   llm.Change(**{**blank, "action": "追加", "id": f"new{n}", "title": i.title, "conditions": agreed["conditions"], "sql": sql[i.title]})
                   for n, i in enumerate(map(llm.OutlineItem.model_validate, agreed["items"]), 1)]
        marts = [llm.NewMart(name=MART, description="1行は月・店舗・カテゴリごとの売上と注文数。キャンセルは除く", grain=["月", "store_id", "カテゴリ"],
                             sql="select strftime(ordered_at, '%Y-%m') as 月, store_id, category as カテゴリ, sum(amount) as \"売上（円）\", count(*) as \"注文数（件）\" "
                                 "from orders where status = 'completed' group by 1, 2, 3")] if agreed["marts"] else []
        return llm.BoardPlan(message="構成のとおりに変えました。", title=agreed["title"], marts=marts, changes=changes,
                             order=[p["id"] for p in now] + [c.id for c in changes if c.action == "追加"])

    def improve(self, definitions, chats, decisions):
        fixed = [c["番号"] for c in chats if any("キャンセルも含" in r for r in c["条件の修正依頼"])]
        name = "受注額"
        if not fixed or any(d["name"] == name for d in [*definitions, *decisions]):
            return Improvement(summary="新しく定義したほうがよいものは見つかりませんでした。", proposals=[])
        return Improvement(summary="キャンセルを含む金額を見たい人がいます。売上とは別の名前を付けると、確認が一度で済みます。",
                           proposals=[Proposal(kind="定義を追加", name=name, evidence=fixed,
                                               description="キャンセルを含む、すべての注文の注文金額 amount の合計",
                                               expression="sum(amount)", unit="円",
                                               reason=f"「キャンセルも含めて」という修正が{len(fixed)}件ありました。")])
