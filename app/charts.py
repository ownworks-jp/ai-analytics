"""集計結果をどのグラフで見せるかを決める。AIには描かせず、結果の表の値をそのまま使う。
向かない結果は無理に描かず、理由を note に入れて表だけにする。"""
import re
from calendar import monthrange
from datetime import date, timedelta

STYLES = ("おまかせ", "折れ線", "棒", "表だけ")
MAX_BARS, MAX_POINTS, MAX_LINES, MAX_SERIES, MAX_CHARTS, MAX_CELLS = 20, 400, 6, 3, 3, 40

_UNIT = re.compile(r"[（(]([^（）()]{1,4})[）)]$|_(円|件|人|%|％|倍)$")
_GUESS = ((r"増減率|割合|比率|構成比|[^倍効]率$", "%"), (r"倍率", "倍"), (r"件数|注文数", "件"), (r"人数|客数|顧客数", "人"),
          (r"売上|金額|単価|粗利|利益|原価", "円"))
_TIME_NAME = re.compile(r"^(年|月|日|年月|年月日|日付|注文日|注文月|年度)$")
_TOTAL = re.compile(r"^(全体|合計|総計|計|全店|全店舗)$")


def _unit(name: str) -> str:
    found = _UNIT.search(name)
    if found:
        return (found[1] or found[2]).replace("％", "%")
    return next((unit for pattern, unit in _GUESS if re.search(pattern, name)), "")


def _title(name: str) -> str:
    return _UNIT.sub("", name).strip("_ ") or name


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _parse_time(values: list) -> tuple[str, list] | None:
    """すべての値が同じ形の日付なら、(月か日か, 日付の一覧) を返す。"""
    found = []
    for value in values:
        m = re.fullmatch(r"(\d{4})(?:-|/|年)(\d{1,2})(?:(?:-|/|月)(\d{1,2})日?|月)?(?:T00:00:00)?", str(value))
        if not m:
            return None
        try:
            found.append((date(int(m[1]), int(m[2]), int(m[3] or 1)), bool(m[3])))
        except ValueError:
            return None
    if len({has_day for _, has_day in found}) != 1:
        return None
    days = [d for d, _ in found]
    # date_trunc で月にまとめた結果は、毎月1日の日付で返る
    monthly = not found[0][1] or (len(set(days)) > 1 and all(d.day == 1 for d in days))
    return ("month" if monthly else "day"), days


def _axis(kind: str, days: list) -> list:
    """データのない月や日も軸に残す。詰めると、続いているように見えてしまう。"""
    axis, at, last = [], min(days), max(days)
    while at <= last and len(axis) <= MAX_POINTS:
        axis.append(at)
        at += timedelta(days=monthrange(at.year, at.month)[1] if kind == "month" else 1)
    return axis


def _groups(columns: list[tuple[str, list]]) -> list[list[tuple[str, list]]]:
    """1つのグラフに並べるのは、単位が同じで大きさも近い数字だけ。2つの縦軸は使わない。"""
    groups: list[list] = []
    size = lambda values: max((abs(v) for v in values if v is not None), default=0)
    negative = lambda values: any(v is not None and v < 0 for v in values)
    for name, values in columns:
        for group in groups:
            first_name, first = group[0]
            big, small = max(size(first), size(values)), min(size(first), size(values))
            if (_unit(name) and _unit(name) == _unit(first_name) and len(group) < MAX_SERIES
                    and negative(first) == negative(values) and small * 10 >= big):
                group.append((name, values))
                break
        else:
            groups.append([(name, values)])
    return groups


def _chart(title: str, unit: str, series: list[tuple[str, list]]) -> dict:
    return {"title": title, "unit": unit, "series": [{"name": n, "values": v} for n, v in series]}


def only(result: dict, wanted: list[str]) -> dict | None:
    """追加の集計は列が多いので、選ばれた数字の列だけを描く。名前が合わなければ描かない。"""
    rows, names = result["rows"], result["columns"]
    number = lambda i: any(_is_number(r[i]) for r in rows) and not _TIME_NAME.match(names[i])
    if not any(name in wanted for name in names):
        return None
    keep = [i for i, name in enumerate(names) if name in wanted or not number(i)]
    return {**result, "columns": [names[i] for i in keep], "rows": [[r[i] for i in keep] for r in rows]}


def _split(text: list) -> tuple[list, list, list] | None:
    """区分が2つなら、1つ目を並び、2つ目を色分けにする。返り値: (並び, 色分け, 行ごとの位置)。"""
    if len(text) != 2:
        return None
    rows = list(zip(text[0][1], text[1][1]))
    if any(_TOTAL.match(v) for row in rows for v in row) or len(set(rows)) != len(rows):
        return None
    if len({color for _, color in rows}) > MAX_LINES:
        rows = [(color, name) for name, color in rows]
    names, colors = (list(dict.fromkeys(v)) for v in zip(*rows))
    if len(colors) > MAX_LINES or min(len(names), len(colors)) < 2 or len(names) * len(colors) > MAX_CELLS or len(rows) * 2 < len(names) * len(colors):
        return None
    return names, colors, rows


def build(result: dict | None, style: str | None = None) -> dict | None:
    """返り値: {kind: line/column/bar, labels, charts, note}。描かないときは kind が None。"""
    if not result or style == "表だけ":
        return None
    asked = style in ("折れ線", "棒")
    none = lambda reason: {"kind": None, "note": reason} if asked else None
    names, rows = result["columns"], result["rows"]
    if result.get("truncated"):
        return none("結果が多く、途中で切れているため、グラフにせず表で示します。")
    if len(rows) < 2:
        return none("比べる相手がないため、グラフにせず表で示します。")

    columns = [(name, [row[i] for row in rows]) for i, name in enumerate(names)]
    numbers, labels = [], []
    for name, values in columns:
        numeric = all(v is None or _is_number(v) for v in values) and any(v is not None for v in values)
        if re.search(r"(ID|id|番号|コード)$", name):
            continue
        (numbers if numeric and not _TIME_NAME.match(name) else labels).append((name, values))
    if not numbers or not labels:
        return none("この結果はグラフに向かないため、表で示します。")

    if any(re.search(r"切り口|集計軸", name) for name, _ in labels):  # 地域と店舗などが1つの表に混ざり、並べると重複する
        return none("違う切り口の数字が混ざっているため、グラフにせず表で示します。")
    times = [(name, _parse_time(values)) for name, values in labels]
    time_name, time = next(((n, t) for n, t in times if t), (None, None))
    text = [(n, [("（なし）" if v is None else str(v)) for v in values]) for n, values in labels if n != time_name]
    # 店舗名と地域のように片方で行が決まるなら、それだけを名前に使う
    single = next(([n_v] for n_v in text if len(set(n_v[1])) == len(rows)), None)

    if time and len(set(time[1])) > 1:
        kind, days = time
        axis = _axis(kind, days)
        parts = ["・".join(p) for p in zip(*(v for _, v in text))] if text else [""] * len(rows)
        if len(axis) > MAX_POINTS or len(set(zip(days, parts))) != len(rows):
            return none("この結果はグラフに向かないため、表で示します。")
        members = list(dict.fromkeys(parts))
        if len(members) > MAX_LINES:
            return {"kind": None, "note": f"比べる項目が{len(members)}個あり、線が重なって読めないため、表で示します。"}
        spread = lambda values, member: [
            {d: v for d, v, p in zip(days, values, parts) if p == member}.get(day) for day in axis]
        if len(members) > 1:
            charts = [_chart(_title(n), _unit(n), [(m, spread(v, m)) for m in members]) for n, v in numbers]
        else:
            charts = [_chart("・".join(_title(n) for n, _ in g), _unit(g[0][0]), [(_title(n), spread(v, members[0])) for n, v in g])
                      for g in _groups(numbers)]
        shape = "column" if (len(axis) < 3 or style == "棒") and len(axis) * len(charts[0]["series"]) <= 40 else "line"
        if style == "折れ線":
            shape = "line"
        years = len({d.year for d in axis}) > 1
        head = lambda d: f"{d.year}年" if years else ""
        label = [f"{head(d)}{d.month}月" + (f"{d.day}日" if kind == "day" else "") for d in axis]
        note = ""
    elif not single and not time and (found := _split(text)):
        label, colors, rows = found
        charts = []
        for name, values in numbers:
            at = dict(zip(rows, values))
            charts.append(_chart(_title(name), _unit(name), [(c, [at.get((n, c)) for n in label]) for c in colors]))
        shape, note = "bar", "続きのある並びではないため、折れ線でなく棒で示します。" if style == "折れ線" else ""
    else:
        chosen = single or (text + ([(time_name, [str(v) for v in dict(labels)[time_name]])] if time_name else []))
        label = ["・".join(p) for p in zip(*(v for _, v in chosen))]
        if len(set(label)) != len(rows):
            return none("この結果はグラフに向かないため、表で示します。")
        keep = [i for i, name in enumerate(label) if not _TOTAL.match(name)]  # 合計は内訳と並べない
        note = "合計の行は、グラフには入れていません。" if len(keep) < len(rows) else ""
        if len(keep) > MAX_BARS:
            keep, note = keep[:MAX_BARS], f"グラフは表の先頭{MAX_BARS}件です。"
        if len(keep) < 2:
            return none("比べる相手がないため、グラフにせず表で示します。")
        label = [label[i] for i in keep]
        numbers = [(n, [v[i] for i in keep]) for n, v in numbers]
        charts = [_chart("・".join(_title(n) for n, _ in g), _unit(g[0][0]), [(_title(n), v) for n, v in g]) for g in _groups(numbers)]
        shape = "bar"
        if style == "折れ線":
            note = ("続きのある並びではないため、折れ線でなく棒で示します。" + note)
    if len(charts) > MAX_CHARTS:
        charts, note = charts[:MAX_CHARTS], note + "ほかの項目は下の表にあります。"
    return {"kind": shape, "labels": label, "charts": charts, "note": note}
