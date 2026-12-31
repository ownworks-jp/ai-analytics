"""BigQuery。許可したテーブルだけを、読む量の上限つきで読む。
架空データを入れた本物のBigQueryで、集計とマートの作成まで確かめた。実データの量ではまだ試していない。"""
import copy
import os
import re

import sqlglot
from sqlglot import exp

from . import base
from .base import ExpressionError, QueryError, Source

TIMEZONE = os.getenv("BIGQUERY_TIMEZONE", "Asia/Tokyo")


def _number(name: str, default: float) -> float:
    return float(os.getenv(name, "") or default)


# sqlglot が中身を知らない関数のうち、使ってよいもの。ここにないものは止める
FUNCTIONS = frozenset("""approx_top_count approx_top_sum array_first array_last array_reverse bit_count bool_or bool_and cbrt countif
date_from_unix_date days_between div error_if_null format generate_date_array generate_timestamp_array ieee_divide instr is_inf is_nan last_day net_host normalize
normalize_and_casefold parse_numeric parse_bignumeric range_bucket safe_add safe_multiply safe_negate safe_subtract string to_code_points unix_date unix_seconds""".split())
SAFE_ERROR = "この関数は使えません"
UNSURE = "読む表をBigQueryに確かめられないSQLです"


def _full(table: exp.Table) -> str:
    return ".".join(p for p in (table.catalog, table.db, table.name) if p)


class BigQuerySource(Source):
    name = "BigQuery（GoogleSQL）"
    key = "bigquery"
    proves = True
    dialect = "bigquery"
    note = "BigQueryのデータです。"
    sql_rules = ("テーブル名は一覧のとおり `プロジェクト.データセット.テーブル` と全部書き、バッククォートで囲む。条件つきの集計は countif(…) や "
                 "sum(if(…, 列, 0))、月は format_date('%Y-%m', 日付)、TIMESTAMPの列は "
                 f"date(列, '{TIMEZONE}') で日付にする。"
                 "ml. や ai. のような点つきの関数、external_query、テーブル関数は使えない")
    expression_example = "sum(if(status = 'completed', amount, 0))"

    def __init__(self, client=None):
        super().__init__()
        from google.cloud import bigquery

        self.bq = bigquery
        self.allowed = [t.strip().strip("`") for t in os.getenv("BIGQUERY_TABLES", "").split(",") if t.strip()]
        if not self.allowed or any(len(t.split(".")) != 3 for t in self.allowed):
            raise RuntimeError("BIGQUERY_TABLES に、見せてよいテーブルを「プロジェクト.データセット.テーブル」で並べてください。"
                               "データセット全部なら最後を * にします")
        # マートの置き場所。元の表とは別の、このツール専用のデータセットにする
        self.mart_dataset = os.getenv("BIGQUERY_MART_DATASET", "").strip("`")
        self.can_build = bool(self.mart_dataset)
        if self.can_build and (len(self.mart_dataset.split(".")) != 2 or any(t.rsplit(".", 1)[0] == self.mart_dataset for t in self.allowed)):
            raise RuntimeError("BIGQUERY_MART_DATASET は「プロジェクト.データセット」の形で、BIGQUERY_TABLES とは別のデータセットにしてください")
        self.max_bytes = int(_number("BIGQUERY_MAX_GB", 1) * 1024 ** 3)
        self.timeout = _number("BIGQUERY_TIMEOUT_SEC", 30)
        self.client = client or self.bq.Client(project=os.getenv("BIGQUERY_PROJECT") or os.getenv("GOOGLE_CLOUD_PROJECT"),
                                               location=os.getenv("BIGQUERY_LOCATION") or None)

    only: frozenset[str] | None = None  # scope() で作った写しが、読んでよい表とマートの名前
    proved = ""  # scope() で作った写しが、読む表を確かめたSQL。実行するのは、これと同じ文字列だけ
    views: frozenset[str] = frozenset()

    def scope(self, tables, marts=frozenset()):
        """検査で見つけた表のほかは断る写し。1回の集計だけに使う。"""
        other = copy.copy(self)
        other.only = frozenset(tables) | frozenset(f"{self.mart_dataset}.{m}" for m in marts)
        return other

    def _dry(self, sql: str):
        """課金されない試し実行。返り値: (試し実行、BigQueryが読むと答えた表とビュー)。
        ビューは referencedLogicalViews、その元の表は referencedTables に出る。関数やグラフが挙がれば、中を確かめられないので止める。"""
        trial = self.client.query(sql, job_config=self.bq.QueryJobConfig(use_legacy_sql=False, dry_run=True, use_query_cache=False), timeout=self.timeout)
        if trial.statement_type != "SELECT":
            raise QueryError("実行できるのはSELECT文1つだけです")
        found = (getattr(trial, "_properties", None) or {}).get("statistics", {}).get("query", {})
        if found.get("referencedRoutines") or found.get("referencedPropertyGraphs"):
            raise QueryError(SAFE_ERROR)
        tables = list(trial.referenced_tables or [])
        if len(tables) >= 50:  # 50個を超えると、全部は教えてもらえない
            raise QueryError("読む表が多すぎて、確かめられません")
        names = {f"{t.project}.{t.dataset_id}.{t.table_id}" for t in tables}
        return trial, names | {f"{v['projectId']}.{v['datasetId']}.{v['tableId']}" for v in found.get("referencedLogicalViews") or []}

    def prove(self, sql):
        """実行の前に、読む表をBigQuery自身に答えさせる。SQLの検査で見つけた表と食い違えば止める。"""
        written = self._inspect(sql)
        try:
            trial, names = self._dry(sql)
            behind = set()
            for view in written & self.views:  # ビューは、1つずつ元の表まで確かめる
                below = self._dry(f"select * from {self.quote(view)}")[1] - {view}
                if not below:
                    raise QueryError(UNSURE)
                behind |= below
            if not written <= names:  # 空の一覧も、ここで止まる
                raise QueryError(UNSURE)
            if not names <= written | behind or not all(map(self._is_allowed, names | behind)):
                raise QueryError("許可されていないテーブルを読むSQLです")
            if (trial.total_bytes_processed or 0) > self.max_bytes:
                raise QueryError(f"読む量が上限（{self.max_bytes / 1024 ** 3:g}GB）を超えます。期間や列を絞ってください")
        except QueryError:
            raise
        except Exception as e:
            raise QueryError(f"SQLが正しくありません: {str(e)[:300]}") from e
        if self.only is not None:
            self.proved = sql
        return frozenset(n for n in names | behind if not self._is_mart(n))

    def _is_mart(self, name: str) -> bool:
        place, table = name.rsplit(".", 1)
        return self.can_build and place == self.mart_dataset and table.startswith("mart_")

    def _is_allowed(self, name: str) -> bool:
        """ワイルドカード（orders_*）、INFORMATION_SCHEMA、__TABLES__ などは、試し実行の一覧にどう出るか公式文書に書かれていないので使わせない。"""
        parts = name.split(".")
        if len(parts) != 3 or not re.fullmatch(r"[\w -]+", parts[2]) or parts[2].startswith("__") or "INFORMATION_SCHEMA" in name.upper():
            return False
        return self._is_mart(name) or any(name == t or (t.endswith(".*") and name.rsplit(".", 1)[0] == t[:-2]) for t in self.allowed)

    def _tree(self, sql: str):
        """SELECT1文だけで、中身の分からない関数を使っていないこと。"""
        try:
            statements = [s for s in sqlglot.parse(sql, read="bigquery") if s]
        except sqlglot.errors.SqlglotError as e:
            raise QueryError("SQLを解釈できません") from e
        if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.SetOperation)):
            raise QueryError("実行できるのはSELECT文1つだけです")
        tree = statements[0]
        if any(not isinstance(t.this, exp.Identifier) for t in tree.find_all(exp.Table)):
            raise QueryError("テーブル関数は使えません")
        if any(not re.fullmatch(r"\w+", c.alias_or_name) for c in tree.find_all(exp.CTE)):  # 場所まで書いた名前と見分けがつかなくなる
            raise QueryError("途中の結果に、この名前は使えません")
        # UDF・リモート関数・ml.・ai. は点つきの名前で呼ばれる。外部への送信や追加の課金につながるので止める。
        # 実行した人やジョブの情報が出るもの、許可リストにないもの（external_query など）も止める
        if any(f.name.lower() not in FUNCTIONS for f in tree.find_all(exp.Anonymous, exp.AnonymousAggFunc)) or any(
                isinstance(d.expression, exp.Func) for d in tree.find_all(exp.Dot)) or tree.find(
                exp.SessionParameter, exp.Parameter, exp.CurrentUser, exp.SessionUser):
            raise QueryError(SAFE_ERROR)
        return tree

    def refs(self, sql):
        """マートに置き換える前のSQLを読む。許可した表かどうかは、置き換えた後に prove で確かめる。"""
        tree = self._tree(sql)
        tables, far = list(tree.find_all(exp.Table)), lambda t: t.catalog or t.db or "." in t.name
        return (frozenset(_full(t) for t in tables if far(t)), frozenset(t.name for t in tables if not far(t)),
                frozenset(c.alias_or_name for c in tree.find_all(exp.CTE)))

    def _inspect(self, sql: str) -> frozenset[str]:
        """送る前に、許可したテーブルだけかを確かめる。返り値は、SQLに書いてある表。"""
        full, short, inside = self.refs(sql)
        for name in [*(n for n in full if not self._is_allowed(n) or self.only is not None and n not in self.only), *(short - inside)]:
            raise QueryError(f"許可されていないテーブルです: {name}")
        return full

    def check(self, sql):
        if self.only is None or sql != self.proved:
            self.prove(sql)

    def run(self, sql, limit=None):
        limit = limit or base.MAX_ROWS
        self.check(sql)
        try:
            job = self.client.query(sql, job_config=self.bq.QueryJobConfig(
                use_legacy_sql=False, maximum_bytes_billed=self.max_bytes, job_timeout_ms=int(self.timeout * 1000)), timeout=self.timeout)
            try:
                found = job.result(max_results=limit + 1, timeout=self.timeout)
                rows = [list(r.values()) for r in found]
            except Exception:
                job.cancel()  # 待つのをやめるだけでは、BigQuery側で動き続ける
                raise
        except Exception as e:  # 通信・権限・時間切れなど、種類が多いのでまとめて扱う
            raise QueryError(f"集計に失敗しました: {str(e)[:300]}") from e
        return {"columns": [f.name for f in found.schema], "rows": [[base.plain(v) for v in r] for r in rows[:limit]],
                "truncated": len(rows) > limit}

    def mart_table(self, name, sql=""):
        return self.quote(f"{self.mart_dataset}.{name}")

    def build_mart(self, name, sql, new=False):
        """作成文は使わず、検査したSELECTの結果の書き込み先だけを指定する。"""
        if not self.can_build:
            raise QueryError("マートの置き場所（BIGQUERY_MART_DATASET）が設定されていません")
        tables = self.prove(sql)
        try:
            job = self.client.query(sql, job_config=self.bq.QueryJobConfig(
                use_legacy_sql=False, maximum_bytes_billed=self.max_bytes, job_timeout_ms=int(self.timeout * 1000),
                destination=f"{self.mart_dataset}.{name}", write_disposition="WRITE_EMPTY" if new else "WRITE_TRUNCATE"), timeout=self.timeout)
            job.result(max_results=1, timeout=self.timeout)
        except Exception as e:
            raise QueryError(f"マートを作れません: {str(e)[:300]}") from e
        return sorted(tables)

    def drop_mart(self, name):
        try:
            self.client.delete_table(f"{self.mart_dataset}.{name}", not_found_ok=True)
        except Exception as e:
            raise QueryError(f"マートを消せません: {str(e)[:300]}") from e

    def read_tables(self):
        names = []
        for t in self.allowed:
            names += [f"{i.project}.{i.dataset_id}.{i.table_id}" for i in self.client.list_tables(t[:-2])] if t.endswith(".*") else [t]
        tables, views = [], set()
        for name in dict.fromkeys(names):
            found = self.client.get_table(name)
            views |= {name} if getattr(found, "table_type", "") in ("VIEW", "MATERIALIZED_VIEW") else set()
            tables.append({"name": name, "description": found.description or "", "columns": [
                {"name": f.name, "type": f"ARRAY<{f.field_type}>" if f.mode == "REPEATED" else f.field_type,
                 "description": f.description or ""} for f in found.schema]})
        self.views = frozenset(views)
        return tables

    def quote(self, name):
        if "`" in name or "\\" in name:
            raise QueryError("使えない名前です")
        return f"`{name}`"

    def check_shape(self, expression, table):
        if re.search(r";|--|/\*|#", expression):
            raise ExpressionError("使えない記号（; -- /* #）があります")
        try:
            trees = [sqlglot.parse(f"select ({e}) as value from {self.quote(table)}", read="bigquery") for e in (expression, "count(*)")]
        except sqlglot.errors.SqlglotError as e:
            raise ExpressionError("式を解釈できません") from e
        if any(len(t) != 1 or not isinstance(t[0], exp.Select) for t in trees):
            raise ExpressionError("集計式1つだけにしてください。from や where は書けません")
        tree, plain = trees[0][0], trees[1][0]
        inside = tree.expressions
        rest = lambda t: {k: v for k, v in t.args.items() if k != "expressions" and v}
        if len(inside) != 1 or rest(tree) != rest(plain):
            raise ExpressionError("集計式1つだけにしてください。from や where は書けません")
        if inside[0].find(exp.Select, exp.Window, exp.Table):
            raise ExpressionError("式の中で、別の表の読み込みやウィンドウ関数は使えません")
