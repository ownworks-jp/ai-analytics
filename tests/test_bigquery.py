"""BigQueryの部品を、模擬のクライアントで確かめる。実際のBigQueryにはつながない。
SQLは sqlglot でDuckDB向けに訳し、同梱データで実行して数字も比べる。"""
import re
from types import SimpleNamespace

import pytest
import sqlglot
from google.cloud import bigquery

from app import llm, metrics, semantic, warehouse
from app.warehouse import bq
from app.warehouse.duck import DuckSource

DUCK = warehouse.source
TYPES = {"BIGINT": "INTEGER", "VARCHAR": "STRING", "DATE": "DATE"}


class FakeClient:
    def __init__(self):
        self.sent, self.statement, self.referenced, self.bytes, self.error, self.cancelled = [], "SELECT", None, 1000, None, False
        self.more = {}

    def query(self, sql, job_config, timeout):
        self.sent.append((sql, job_config))
        if job_config.dry_run:
            names = self.referenced if self.referenced is not None else self._written(sql)
            tables = [SimpleNamespace(project=a, dataset_id=b, table_id=c) for a, b, c in (n.split(".") for n in names)]
            return SimpleNamespace(statement_type=self.statement, referenced_tables=tables, total_bytes_processed=self.bytes, _properties={"statistics": {"query": self.more}})
        return SimpleNamespace(result=lambda max_results, timeout: self._rows(sql, job_config, max_results), cancel=self._cancel)

    def _written(self, sql):
        return dict.fromkeys(re.findall(r"`(\w+\.\w+\.\w+)`", sql))

    def _cancel(self):
        self.cancelled = True

    def _rows(self, sql, config, limit):
        if self.error:
            raise self.error
        translated = sqlglot.transpile(sql.replace("p.shop.", ""), read="bigquery", write="duckdb")[0]
        found = DUCK.run(translated, limit=limit)

        class Rows(list):
            schema = [SimpleNamespace(name=c) for c in found["columns"]]
        return Rows(dict(enumerate(r)) for r in found["rows"])

    def list_tables(self, dataset):
        return [SimpleNamespace(project="p", dataset_id="shop", table_id=t["name"]) for t in DUCK.tables()]

    def get_table(self, name):
        t = DUCK.table(name.rsplit(".", 1)[1])
        fields = [SimpleNamespace(name=c["name"], field_type=TYPES[c["type"]], mode="NULLABLE", description=c["description"]) for c in t["columns"]]
        return SimpleNamespace(description=t["description"], schema=fields)


@pytest.fixture
def source(monkeypatch):
    monkeypatch.setenv("BIGQUERY_TABLES", "p.shop.*")
    found = bq.BigQuerySource(FakeClient())
    found.main_table = "p.shop.orders"
    monkeypatch.setattr(warehouse, "source", found)
    return found


def test_許可した範囲だけを読み上限を付けて送る(source):
    sql = "select category, sum(amount) as total from `p.shop.orders` where status = 'completed' group by 1"
    assert sum(r[1] for r in source.run(sql)["rows"]) == 29980343
    (_, trial), (_, real) = source.client.sent
    assert trial.dry_run and not real.dry_run
    assert real.maximum_bytes_billed == 1024 ** 3 and int(real.job_timeout_ms) == 30000 and isinstance(real, bigquery.QueryJobConfig)


@pytest.mark.parametrize("sql", [
    "delete from `p.shop.orders` where true", "select 1; select 2", "create table `p.shop.x` as select 1", "select * from `p.other.t`",
    "select * from orders", "select (select max(x) from `q.shop.orders`) from `p.shop.orders`", "with orders as (select 1) select * from `p.x.orders`",
    "select * from `p.shop.INFORMATION_SCHEMA.TABLES`", "select * from external_query('c', 'select 1')", "select external_query('c', 'x')",
    "select shop.send(amount) from `p.shop.orders`", "select ai.generate('x')", "select * from ml.predict(model `p.shop.m`, table `p.shop.orders`)",
    "declare x int64; select 1", "export data options(uri='gs://x') as select 1", "select from where"])
def test_送る前に拒む(source, sql):
    with pytest.raises(warehouse.QueryError):
        source.run(sql)
    assert source.client.sent == []


@pytest.mark.parametrize("change", [{"statement": "SCRIPT"}, {"referenced": ["p.shop.orders", "p.secret.salary"]}, {"bytes": 2 * 1024 ** 3}])
def test_試し実行の判定で止める(source, change):
    vars(source.client).update(change)
    with pytest.raises(warehouse.QueryError):
        source.run("select count(*) from `p.shop.orders`")
    assert [c.dry_run for _, c in source.client.sent] == [True]


def test_時間切れなら実行を取り消す(source):
    source.client.error = TimeoutError("timeout")
    with pytest.raises(warehouse.QueryError):
        source.run("select count(*) from `p.shop.orders`")
    assert source.client.cancelled


def test_設定が足りなければ起動しない(monkeypatch):
    monkeypatch.delenv("BIGQUERY_TABLES", raising=False)
    with pytest.raises(RuntimeError, match="BIGQUERY_TABLES"):
        bq.BigQuerySource(FakeClient())


def test_表の情報はDBから読みAIへの指示に入る(source):
    text = semantic.fill(llm.PLAN_PROMPT)
    assert "BigQuery" in text and "DuckDB" not in text and "filter (where" not in text
    assert "p.shop.orders（定義の集計式が対象にする、中心の表）" in text and "税込みか税抜きかは記録がない" in text and "Asia/Tokyo" in text and "completed / cancelled" in text
    assert "@" not in text.replace(text[text.index("使えるテーブル"):], "")


@pytest.mark.parametrize("expression,good", [
    ("sum(if(status = 'completed', amount, 0))", True), ("safe_divide(sum(amount), count(distinct customer_id))", True), ("countif(status = 'completed')", True),
    ("sum(amount), 1", False), ("sum(amount) over ()", False), ("(select 1)", False), ("sum(amount) from `p.shop.orders` where (true", False),
    ("sum(amount)) as value from `p.shop.orders` where (true", False), ("amount", False), ("sum(amount) # x", False), ("sum(", False)])
def test_集計式の検査(source, expression, good):
    if good:
        metrics.check(expression)
    else:
        with pytest.raises(warehouse.ExpressionError):
            metrics.check(expression)


def test_個人の情報らしい列の値はAIに渡さない():
    class Source(DuckSource):
        def read_tables(self):
            C = lambda name, description="": {"name": name, "type": "VARCHAR", "description": description}
            return [{"name": "orders", "description": "", "columns": [C("category"), C("status", "担当者"), C("user_name"), C("email")]}]
    text = Source().describe()
    assert "食品" in text and "completed" not in text and "user_name VARCHAR\n" in text
