"""足してはいけない数字の印。人が付けるのは元の表の列だけで、列の説明に［足さない］［日をまたいで足さない］と書く。
マートやSQLの途中の列には、SQLをたどって自動で引き継ぐ。印がなければ、足してよい。"""
import logging

import sqlglot
from sqlglot import exp

from . import warehouse

log = logging.getLogger(__name__)
NEVER, DAILY = "足さない", "日をまたいで足さない"
DATE, ONE_DAY = "日付", "ある1日"  # たどるためだけに使い、画面には出さない
STRENGTH = {NEVER: 2, DAILY: 1}
RATIOS = (exp.Avg, exp.Median, exp.Quantile, exp.PercentileCont, exp.PercentileDisc, exp.ApproxDistinct, exp.Stddev, exp.StddevPop, exp.StddevSamp, exp.SafeDivide)
COMPARE = (exp.Predicate, exp.Connector, exp.Not)


def of_column(source, column: dict) -> str:
    return next((m for m in (NEVER, DAILY) if f"［{m}］" in (column["description"] or "")), DATE if source.is_date(column) else "")


def _strongest(marks) -> str:
    return max((m for m in marks if m in STRENGTH), key=STRENGTH.get, default="")


class _Walk:
    def __init__(self, tables: dict[str, dict[str, str]]):
        self.tables, self.found = tables, {}  # found: 式 -> 印。足してはいけないのに足していたもの

    def query(self, node, tables) -> dict[str, str]:
        """SELECTの結果の、列名 -> 印。"""
        tables = dict(tables)
        for c in node.ctes:
            names = [a.name.lower() for a in (c.args["alias"].args.get("columns") or [])]
            inside = self.query(c.this, tables)
            tables[c.alias_or_name.lower()] = dict(zip(names, inside.values())) if names else inside
        if isinstance(node, exp.Subquery):
            return self.query(node.this, tables)
        if isinstance(node, exp.SetOperation):
            left, right = self.query(node.left, tables), list(self.query(node.right, tables).values())
            return {k: _strongest([m, *right[i:i + 1]]) or m for i, (k, m) in enumerate(left.items())}
        if not isinstance(node, exp.Select):
            return {}
        sources, joins = {}, node.args.get("joins") or []
        first = node.args.get("from_") or node.args.get("from")
        for s in [*([first.this] if first else []), *(j.this for j in joins)]:
            name = ".".join(p.name for p in s.parts) if isinstance(s, exp.Table) else ""
            sources[s.alias_or_name.lower()] = tables.get(name.lower(), {}) if name else self.query(s, tables) if isinstance(s, exp.Subquery) else {}
        out = {}
        mark = lambda e: self.mark(e, sources, out, tables, days)
        group = node.args.get("group")
        # 同じ1日の中だけの合計か。日付ごとに分けているか、1日に絞っている
        days = False
        keys = [node.expressions[int(k.name) - 1].unalias() if k.is_int and 0 < int(k.name) <= len(node.expressions) else
                next((p.this for p in node.expressions if isinstance(p, exp.Alias) and isinstance(k, exp.Column) and not k.table and p.alias == k.name), k)
                for k in (group.expressions if group else [])]
        if group and group.args.get("all"):
            keys = [p.unalias() for p in node.expressions if not p.find(exp.AggFunc)]
        where = [e for e in (node.args.get("where"),) if e]
        days = any(mark(k) in (DATE, ONE_DAY) for k in keys) or any(self.one_day(w, mark) for w in where) or any(
            ONE_DAY in (mark(e.left), mark(e.right)) for j in joins if j.args.get("on") for e in j.args["on"].find_all(exp.EQ))
        for p in node.expressions:
            if p.is_star:
                left_out = {c.name.lower() for c in (p.find(exp.Star).args.get("except_") or p.find(exp.Star).args.get("except") or [])}
                for alias, columns in sources.items():
                    if not isinstance(p, exp.Column) or p.table.lower() == alias:
                        out |= {k: m for k, m in columns.items() if k not in left_out}
                continue
            found = mark(p.unalias())
            if found == DATE and not group and p.find(exp.Max, exp.Min):
                found = ONE_DAY  # 全体の最新日など、1つに決まる日
            out[(p.alias_or_name or p.sql()).lower()] = found
        for name in ("having", "qualify"):
            if node.args.get(name):
                mark(node.args[name].this)
        return out

    @staticmethod
    def one_day(node, mark) -> bool:
        return any(isinstance(side, exp.Column) and mark(side) in (DATE, ONE_DAY) for e in node.find_all(exp.EQ) for side in (e.left, e.right))

    def mark(self, e, sources, out, tables, days) -> str:
        go = lambda x: self.mark(x, sources, out, tables, days)
        if isinstance(e, exp.Column):
            name = e.name.lower()
            places = [sources.get(e.table.lower(), {})] if e.table else [*sources.values(), out]
            return next((p[name] for p in places if name in p), "")
        if isinstance(e, (exp.Paren, exp.Alias)):
            return go(e.this)
        if isinstance(e, exp.Cast):
            found = go(e.this)
            return found if found not in (DATE, ONE_DAY) or e.to.this in (exp.DataType.Type.DATE, exp.DataType.Type.DATE32) else ""
        if isinstance(e, (exp.Subquery, exp.Select)):
            return next(iter(self.query(e, tables).values()), "")
        if isinstance(e, (exp.Filter, exp.Window)):
            if isinstance(e, exp.Filter):
                return self.mark(e.this, sources, out, tables, days or self.one_day(e.expression, go))
            return self.mark(e.this, sources, out, tables, any(go(p) in (DATE, ONE_DAY) for p in e.args.get("partition_by") or []))
        if isinstance(e, exp.Sum):
            found = go(e.this)
            if found == NEVER or found == DAILY and not (days or self.one_day(e, go)):
                self.found[next((c.name for c in e.find_all(exp.Column) if go(c) == found), e.this.sql())[:40]] = found
            return found if found in STRENGTH else ""
        if isinstance(e, exp.Count):
            return NEVER if isinstance(e.this, exp.Distinct) else ""
        if isinstance(e, RATIOS):
            if go(e.this) == NEVER and isinstance(e, exp.Avg):  # 平均の平均
                self.found[next((c.name for c in e.find_all(exp.Column) if go(c) == NEVER), e.this.sql())[:40]] = NEVER
            return NEVER
        if isinstance(e, exp.Div):
            top = go(e.this)
            go(e.expression)
            return _strongest([top]) if e.expression.is_number else NEVER  # 決まった数で割るだけなら、足せるかどうかは変わらない
        if isinstance(e, exp.Mul):
            left, right = go(e.left), go(e.right)
            if NEVER in (left, right) and not (e.left.is_number or e.right.is_number):
                return ""  # 平均 × 日数、単価 × 個数のように、合計に戻した
            return _strongest([left, right])
        if isinstance(e, exp.Case):
            for i in e.args["ifs"]:
                go(i.this)
            return _strongest([*(go(i.args["true"]) for i in e.args["ifs"]), *([go(e.args["default"])] if e.args.get("default") else [])])
        if isinstance(e, exp.If):
            go(e.this)
            return _strongest([go(e.args["true"]), *([go(e.args["false"])] if e.args.get("false") else [])])
        inside = [go(x) for x in e.iter_expressions()]
        if isinstance(e, COMPARE):
            return ""
        if isinstance(e, (exp.Max, exp.Min)) and inside[:1] in ([DATE], [ONE_DAY]):
            return DATE
        return _strongest(inside)


def _read(sql: str, marts: list[dict]) -> tuple[dict[str, str], dict[str, str]]:
    source = warehouse.source
    tables = {t["name"].lower(): {c["name"].lower(): of_column(source, c) for c in t["columns"]} for t in source.tables()}
    for m in marts:
        if m["name"] in sql:
            tables[m["name"].lower()] = _read(m["sql"], [])[0]
    walk = _Walk(tables)
    try:
        return walk.query(sqlglot.parse_one(sql, read=source.dialect), tables), walk.found
    except Exception:  # 印は補助なので、読み解けないSQLでも集計は止めない
        log.warning("印をたどれないSQL", exc_info=True)
        return {}, {}


def columns(sql: str, marts: list[dict] = ()) -> dict[str, str]:
    """結果の列のうち、足してはいけないもの。列名 -> 印。"""
    return {k: m for k, m in _read(sql, marts)[0].items() if m in STRENGTH}


def problems(sql: str, marts: list[dict] = ()) -> list[str]:
    found = _read(sql, marts)[1]
    say = {NEVER: "平均・割合・重複を除いた数を、足すか平均している可能性があります: ", DAILY: "在庫のように日をまたいで足せない数字を、足している可能性があります: "}
    return [say[kind] + "、".join(names) for kind in (NEVER, DAILY) if (names := [n for n, m in found.items() if m == kind])]
