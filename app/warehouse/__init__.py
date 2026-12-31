"""分析用データの接続先。環境変数 WAREHOUSE で選ぶ（duckdb = 同梱の架空データ、bigquery）。"""
import os

from .base import ExpressionError, MartMissing, QueryError


def create():
    mode = os.getenv("WAREHOUSE", "duckdb")
    if mode == "bigquery":
        from .bq import BigQuerySource

        return BigQuerySource()
    if mode != "duckdb":
        raise RuntimeError("WAREHOUSE は duckdb か bigquery にしてください")
    from .duck import DuckSource

    return DuckSource()


source = create()
# 定義の集計式が対象にする、1行1件の明細の表
source.main_table = os.getenv("MAIN_TABLE") or ("orders" if source.sample else "")
if not source.table(source.main_table):
    raise RuntimeError("MAIN_TABLE に、中心になる表の名前を設定してください（見せてよいテーブルのうちの1つ）")


def run(sql: str) -> dict:
    return source.run(sql)
