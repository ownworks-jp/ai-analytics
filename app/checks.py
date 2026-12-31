"""決まった手順で調べられることは、AIではなくプログラムで調べる。"""
import re

from . import marks, warehouse

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def run(conditions: list[str], sql: str, result: dict, answer: str, extras: list[dict] = (), marts: list[dict] = ()) -> list[str]:
    """extras は追加の集計（title、sql、result）。marts は、SQLが使うマートの登録。"""
    issues = [f"追加の集計「{e['title']}」: {found}" for e in extras for found in run(conditions, e["sql"], e["result"], "")] + marks.problems(sql, marts)
    if not result["rows"]:
        issues.append("集計結果が0件です。条件が厳しすぎる可能性があります。")
    if result["truncated"]:
        issues.append(f"結果が多いため、先頭の{len(result['rows'])}行だけを使っています。")
    lowered = sql.lower()
    says_excluded = any(re.search(r"キャンセル.{0,8}(除く|除き|除外(?!なし|しない|せず)|含めない|含まない)", c) for c in conditions)
    # 同梱データの列名に合わせた検査。ほかの接続先ではAIのチェックに任せる
    if warehouse.source.sample and says_excluded and re.search(r"\bamount\b", lowered) and not re.search(r"\bstatus\b", lowered):
        issues.append("条件ではキャンセルを除くとしていますが、SQLに注文の状態の条件がありません。")
    unknown = _unknown_numbers(conditions, [result, *(e["result"] for e in extras)], answer)
    if unknown:
        issues.append("結果の表にない数字が回答にあります: " + "、".join(unknown[:5]))
    return issues


def _unknown_numbers(conditions: list[str], results: list[dict], answer: str) -> list[str]:
    # 列名や条件の文に入っている数字も、根拠があるものとして扱う
    known = set()
    for value in [*conditions, *(c for r in results for c in r["columns"]), *(v for r in results for row in r["rows"] for v in row)]:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            known.update([abs(value), *(round(abs(value), d) for d in range(3))])  # 「69,212円の減少」のように符号は言葉で書かれる
        else:
            known.update(float(n.replace(",", "")) for n in NUMBER.findall(str(value)))
    unknown = []
    for match in NUMBER.finditer(answer):
        after = answer[match.end():match.end() + 1]
        if after and after in "年月日つ位":  # 日付や「1つ」は金額・件数ではない
            continue
        number = float(match.group().replace(",", ""))
        if number < 10 and number.is_integer():  # 「1注文あたり」など。1桁の件数の誤りは見逃す
            continue
        if number not in known:
            unknown.append(match.group())
    return unknown
