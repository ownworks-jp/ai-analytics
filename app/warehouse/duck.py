"""同梱の架空データ。登録なしで試すための見本と、テスト用。"""
import json
import re
import tempfile
import threading
from functools import lru_cache
from pathlib import Path

import duckdb

from . import base
from .base import ExpressionError, MartMissing, QueryError, Source

DATA = Path(__file__).resolve().parent.parent.parent / "data"

# 本番のDBと同じように、表と列の説明はDBの中に持たせる
COMMENTS = {
    "orders": ("注文。1行1注文。重複は除去済み", {
        "ordered_at": "注文日", "category": "カテゴリ", "store_id": "店舗。5がオンライン", "amount": "注文金額・円。セールの値引き後。税込みか税抜きかは記録がない",
        "cost": "原価・円", "status": "注文の状態。completed=完了、cancelled=キャンセル"}),
    "stores": ("店舗", {"store_name": "店舗名", "region": "地域。ECはオンライン"}),
    "customers": ("顧客", {"member_rank": "会員ランク"}),
    "sales": ("セールの履歴。1行は1つのセールの1カテゴリ。全店舗とオンラインで同じ期間に実施", {
        "sale_name": "セール名", "category": "対象のカテゴリ", "start_date": "開始日", "end_date": "終了日（この日を含む）", "discount_percent": "値引き率・%［足さない］"}),
    "inventory": ("在庫の日次の記録。1行は1日・1店舗・1カテゴリ", {
        "stock_date": "日付", "received_qty": "その日の入荷数・点", "sold_qty": "その日の出荷数・点。完了した注文1件を1点と数える",
        "stock_qty": "その日の終わりの在庫数・点。0なら欠品。［日をまたいで足さない］"}),
    "web_visits": ("オンラインの店のページ閲覧。1行は1日・1訪問者・1カテゴリ。実店舗の来店は含まない", {
        "visit_date": "日付", "visitor_id": "訪問者。訪問者数は count(distinct visitor_id) で数える。日やカテゴリごとの人数を足すと重複する",
        "customer_id": "買った顧客。買わなかった訪問は空", "category": "見た売り場", "page_views": "見たページ数（PV）"}),
}


# SQLで使ってよい関数。ここにないものは止める。設定、実行中のSQL、DBの管理情報、別のSQLを読むものは入れない
FUNCTIONS = frozenset("""
+ - * / // % ^ ** || & | ~ ~~ !~~ ~~* !~~* ~~~ << >> not_like_escape like_escape ilike_escape not_ilike_escape
sum count count_star avg mean min max median mode mad product fsum favg kahan_sum any_value arbitrary first last count_if countif bool_and bool_or bit_and bit_or bit_xor
arg_max arg_min argmax argmin max_by min_by array_agg list string_agg group_concat listagg histogram entropy skewness kurtosis geomean geometric_mean
approx_count_distinct approx_quantile quantile quantile_cont quantile_disc stddev stddev_pop stddev_samp variance var_pop var_samp corr covar_pop covar_samp
regr_avgx regr_avgy regr_count regr_intercept regr_r2 regr_slope regr_sxx regr_sxy regr_syy
row_number rank dense_rank rank_dense percent_rank cume_dist ntile lag lead first_value last_value nth_value
abs ceil ceiling floor round round_even trunc sign sqrt cbrt pow power exp ln log log2 log10 mod fmod divide fdiv add subtract multiply greatest least pi random
isnan isinf isfinite nullif ifnull coalesce error_if_null
date_trunc datetrunc date_part datepart date_diff datediff date_add date_sub datesub age year month day hour minute second quarter week weekofyear yearweek
isoyear isodow dayofweek dayofmonth dayofyear weekday dayname monthname last_day days_in_month decade century epoch epoch_ms julian time_bucket make_date make_time make_timestamp
strftime strptime try_strptime to_timestamp to_days to_weeks to_months to_quarters to_years to_hours to_minutes to_seconds today now current_date get_current_timestamp timezone
lower upper lcase ucase length len strlen char_length character_length trim ltrim rtrim replace substr substring left right lpad rpad concat concat_ws repeat reverse
contains starts_with ends_with prefix suffix instr strpos position split_part string_split str_split split string_to_array translate format printf chr ascii unicode
regexp_matches regexp_replace regexp_extract regexp_extract_all regexp_full_match regexp_escape string_split_regex strip_accents nfc_normalize
list_value list_contains list_has array_contains list_extract list_element array_extract element_at list_sum list_avg list_min list_max list_count list_distinct list_unique
list_sort list_reverse_sort list_concat list_append list_slice array_slice list_transform list_filter array_length array_to_string unnest
row struct_pack struct_extract map map_keys map_values map_extract cardinality generate_series range grouping
""".split())


def _build() -> str:
    path = str(Path(tempfile.mkdtemp()) / "demo.duckdb")
    with duckdb.connect(path) as con:
        for name, (about, columns) in COMMENTS.items():
            con.execute(f"create table {name} as select distinct * from read_csv(?)", [str(DATA / f"raw_{name}.csv")])
            con.execute(f"comment on table {name} is '{about}'")
            for column, text in columns.items():
                con.execute(f"comment on column {name}.{column} is '{text}'")
    return path


def _parse(sql: str) -> dict:
    with duckdb.connect() as con:
        parsed = json.loads(con.execute("select json_serialize_sql(?)", [sql]).fetchone()[0])
    if parsed["error"] or len(parsed["statements"]) != 1:
        raise ExpressionError("式を解釈できません")
    return parsed["statements"][0]["node"]


def _walk(node):
    if isinstance(node, dict):
        yield node
        node = list(node.values())
    if isinstance(node, list):
        for v in node:
            yield from _walk(v)


@lru_cache(4096)
def _refs(sql: str) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """DuckDB自身の読み取り方で調べる。別の道具で読むと、解釈の違いがすり抜ける道になる。"""
    try:
        tree = _parse(sql)
    except (duckdb.Error, ExpressionError) as e:
        raise QueryError("SQLを解釈できません") from e
    full, short, inside = set(), set(), set()
    for n in _walk(tree):
        if "cte_map" in n:
            inside |= {c["key"].lower() for c in n["cte_map"]["map"]}
        if "function_name" in n:
            place = {n.get("catalog") or n.get("catalog_name") or "", n.get("schema") or n.get("schema_name") or ""}
            if n["function_name"].lower() not in FUNCTIONS or place - {"", "main"}:
                raise QueryError(f"この関数は使えません: {n['function_name'][:40]}")
        if "sample" not in n or "query_location" not in n:  # 表を読む場所だけを見る
            continue
        kind = n["type"]
        if kind == "BASE_TABLE":
            place = [p.lower() for p in (n["catalog_name"], n["schema_name"]) if p]
            if place not in ([], ["main"]):
                raise QueryError("表の名前は、一覧のとおりに書いてください")
            (full if place else short).add(n["table_name"].lower())
        elif kind == "TABLE_FUNCTION" and n["function"].get("function_name", "").lower() not in ("generate_series", "range", "unnest"):
            raise QueryError("この表の読み方は使えません")
        elif kind not in ("JOIN", "SUBQUERY", "EMPTY", "EXPRESSION_LIST", "TABLE_FUNCTION"):
            raise QueryError("この表の読み方は使えません")
    # DBの管理用の表や、場所まで書いた名前と、見分けがつかなくなる名前
    if any(re.match(r"duckdb_|pg_|sqlite_|pragma_", c) or not re.fullmatch(r"\w+", c) for c in inside):
        raise QueryError("途中の結果に、この名前は使えません")
    return frozenset(full), frozenset(short), frozenset(inside)


def _without_positions(node):
    if isinstance(node, dict):
        return {k: _without_positions(v) for k, v in node.items() if k not in ("query_location", "select_list")}
    return [_without_positions(v) for v in node] if isinstance(node, list) else node


def _uses(node, name: str) -> bool:
    if isinstance(node, dict):
        return node.get("class") == name or any(_uses(v, name) for v in node.values())
    return isinstance(node, list) and any(_uses(v, name) for v in node)


MAX_SCOPES = 32


class DuckSource(Source):
    name = "DuckDB"
    dialect = "duckdb"
    sample = True
    note = "架空の小売データ（2026年1月〜11月）です。"
    starters = {"売上の推移と、その背景は？": {"orders"}, "11月の家電の売上が落ちたのはなぜ？": {"orders"}, "セールは売上に効いている？": {"orders", "sales"},
                "欠品が多いのはどの店舗のどのカテゴリ？": {"inventory", "stores"}, "オンラインの訪問者のうち、買った人の割合は？": {"web_visits"}}
    sql_rules = "日本語の別名は必ず二重引用符で囲む（例: as \"売上（円）\"）、条件つきの集計は filter (where …)、月は strftime(日付, '%Y-%m')"
    expression_example = "sum(amount) filter (where status = 'completed')"

    def __init__(self):
        super().__init__()
        self.path = _build()
        self._open(duckdb.connect(self.path, read_only=True))
        self._scope = lru_cache(MAX_SCOPES)(lambda tables: _Scope(self.path, tables))
        self._making = threading.Lock()

    def _open(self, con) -> None:
        # 設定は最初に1回だけ。集計ごとに接続し直すと、同時に動いたときに設定の固定がぶつかって失敗する
        self.built: dict[str, str] = {}  # 作ってあるマートの名前と、その中身
        self.con = con
        self.con.execute("attach ':memory:' as marts (READ_WRITE)")  # 元の表は読み取り専用のまま、マートだけを別の場所に置く
        self.con.execute("set python_enable_replacements=false; set autoinstall_known_extensions=false; set autoload_known_extensions=false; "
                         "set enable_external_access=false; set memory_limit='256MB'; set lock_configuration=true")

    def scope(self, tables, marts=frozenset()):
        """表の組み合わせごとに、その表だけを写した別のDBを使う。元のデータは変わらないので、一度作れば使い回せる。"""
        with self._making:
            return self._scope(tables)

    def _select(self, sql):
        try:
            statements = duckdb.extract_statements(sql)
        except duckdb.Error as e:
            raise QueryError(f"SQLを解釈できません: {e}") from e
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise QueryError("実行できるのはSELECT文1つだけです")
        return statements[0]

    def refs(self, sql):
        return _refs(sql)

    def check(self, sql):
        with self.con.cursor() as con:
            try:
                con.execute("explain " + self._select(sql).query)
            except duckdb.Error as e:
                raise QueryError(f"SQLが正しくありません: {e}") from e

    def run(self, sql, limit=None):
        """SELECTを1文だけ実行する。書き込み・ファイル読み込み・外部通信はDB側でも禁止。"""
        limit = limit or base.MAX_ROWS
        statement = self._select(sql)
        con = self.con.cursor()
        timer = threading.Timer(base.TIMEOUT_SEC, con.interrupt)
        try:
            timer.start()
            cursor = con.execute(statement)
            columns, zoned = [c[0] for c in cursor.description], ["TIME ZONE" in str(c[1]).upper() for c in cursor.description]
            if any(zoned):  # 時差つきの日時は、Pythonに渡すのに別の部品（pytz）が要る。DBの中で文字にする
                inner = ", ".join(f"c{n}" for n in range(len(columns)))
                shown = ", ".join(f"cast(c{n} as varchar)" if z else f"c{n}" for n, z in enumerate(zoned))
                cursor = con.execute(f"select {shown} from (\n{statement.query.strip().rstrip(';')}\n) as found({inner})")
            rows = cursor.fetchmany(limit + 1)
        except duckdb.Error as e:
            raise QueryError(f"集計に失敗しました: {e}") from e
        finally:
            timer.cancel()
            con.close()
        return {"columns": columns, "rows": [[base.plain(v) for v in row] for row in rows[:limit]], "truncated": len(rows) > limit}

    def mart_table(self, name, sql=""):
        if name not in self.built or sql and self.built[name] != sql:  # メモリの上に置くので、起動し直すとなくなる
            raise MartMissing(name)
        return f"marts.{name}"

    def build_mart(self, name, sql, new=False):
        query = self._select(sql).query.strip().rstrip(";")
        try:
            with self.con.cursor() as con:
                con.execute(f"create {'' if new else 'or replace '}table marts.{self.quote(name)} as {query}")
        except duckdb.Error as e:
            raise QueryError(f"マートを作れません: {e}") from e
        self.built[name] = sql
        try:
            full, short, _ = _refs(sql)
        except QueryError:
            return None
        return sorted((full | short) & set(COMMENTS))

    def drop_mart(self, name):
        with self.con.cursor() as con:
            con.execute(f"drop table if exists marts.{self.quote(name)}")
        self.built.pop(name, None)

    def read_tables(self):
        about = dict(self.run("select table_name, comment from duckdb_tables()")["rows"])
        columns = self.run("select table_name, column_name, data_type, comment from duckdb_columns() "
                           "where not internal order by table_name, column_index", limit=5000)["rows"]
        return [{"name": name, "description": about.get(name) or "",
                 "columns": [{"name": c, "type": kind, "description": text or ""} for t, c, kind, text in columns if t == name]}
                for name in COMMENTS if name in about]

    def quote(self, name):
        return '"' + name.replace('"', '""') + '"'

    def check_shape(self, expression, table):
        total = lambda e: f"select ({e}) as value from {self.quote(table)}"
        if re.search(r";|--|/\*", expression):
            raise ExpressionError("使えない記号（; -- /*）があります")
        # 式を入れても、SELECTの列以外が何も変わらないこと。from や where を足す式はここで落ちる
        node, plain = _parse(total(expression)), _parse(total("count(*)"))
        if len(node.get("select_list", [])) != 1 or _without_positions(node) != _without_positions(plain):
            raise ExpressionError("集計式1つだけにしてください。from や where は書けません")
        if _uses(node["select_list"], "SUBQUERY") or _uses(node["select_list"], "WINDOW"):
            raise ExpressionError("式の中で、別の表の読み込みやウィンドウ関数は使えません")


class _Scope(DuckSource):
    """見てよい表だけを写した、別のDB。マートも、この中の表だけから作り直す。"""

    def __init__(self, path: str, tables: frozenset[str]):
        Source.__init__(self)
        con = duckdb.connect(":memory:")
        con.execute(f"attach '{path.replace(chr(39), chr(39) * 2)}' as src (READ_ONLY)")
        for name in sorted(tables):
            con.execute(f"create table {self.quote(name)} as from src.{self.quote(name)}")
        con.execute("detach src")
        self._open(con)
