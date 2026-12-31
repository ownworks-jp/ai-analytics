"""定義の集計式を採用する前に、使える形かを確かめる。"""
from . import warehouse
from .warehouse import ExpressionError

UNITS = ("円", "件", "人", "%", "倍", "")
MAX_LENGTH = 500


def check(expression: str) -> None:
    """中心の表に対する1つの集計式か、実際に動くかを確かめる。だめなら ExpressionError。"""
    if len(expression) > MAX_LENGTH:
        raise ExpressionError("式が長すぎます")
    table = warehouse.source.main_table
    warehouse.source.check_shape(expression, table)
    try:
        rows = warehouse.run(f"select ({expression}) as value from {warehouse.source.quote(table)}")["rows"]
    except warehouse.QueryError as e:
        raise ExpressionError(f"式を実行できません（{str(e)[:200]}）") from e
    if len(rows) != 1:
        raise ExpressionError("sum や count などで、1つの値にまとめる式にしてください")
    if rows[0][0] is None or isinstance(rows[0][0], (bool, str)):
        raise ExpressionError("結果が数字になりません")
