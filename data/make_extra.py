"""注文（raw_orders.csv）と食い違わない、セール・在庫・サイト訪問の架空データを作る。注文は変えない。作り直すとき: python data/make_extra.py
仕込んだ筋書き（AIが見つけられるかを試すためのもの）:
- 9〜11月、渋谷店と横浜店の家電で欠品が続く。欠品の日は注文が0件
- オンラインの家電は、9月からページを見る人が減る
- セールは春に多く、11月は1つもない。7月の衣料のセールは、やっても注文が増えなかった"""
import csv
import random
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
DAYS = [date(2026, 1, 1) + timedelta(i) for i in range(334)]
CATEGORIES = ("家電", "食品", "衣料", "日用品")
ONLINE = "5"
SALES = [("初売りセール", ["食品"], "2026-01-10", "2026-01-20", 10), ("冬の家電セール", ["家電"], "2026-02-03", "2026-02-12", 15),
         ("春の新生活セール", CATEGORIES, "2026-03-02", "2026-03-15", 10), ("大型連休セール", ["衣料"], "2026-04-28", "2026-05-07", 20),
         ("夏物セール", ["衣料"], "2026-07-10", "2026-07-20", 30), ("夏の家電セール", ["家電"], "2026-08-01", "2026-08-10", 15),
         ("秋の日用品フェア", ["日用品"], "2026-09-21", "2026-09-30", 10), ("秋の食品フェア", ["食品"], "2026-10-24", "2026-10-31", 5)]
# (店舗, カテゴリ, この日以降, この日まで, 注文がこの日数以上途切れた所を欠品にする)
STOCKOUTS = [("1", "家電", "2026-09-01", "2026-11-30", 4), ("2", "家電", "2026-09-01", "2026-11-30", 4), ("3", "家電", "2026-10-08", "2026-10-17", 8),
             ("3", "食品", "2026-11-12", "2026-11-15", 4), ("4", "日用品", "2026-05-23", "2026-06-01", 8), ("5", "衣料", "2026-08-08", "2026-08-12", 5)]


def read(name):
    with open(HERE / name, encoding="utf-8-sig") as f:
        return sorted({tuple(sorted(r.items())): r for r in csv.DictReader(f)}.values(), key=lambda r: int(next(iter(r.values()))))


def write(name, header, rows):
    with open(HERE / name, "w", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows([header, *rows])


def empty_runs(ordered, start, end, least):
    """注文が1件もない日が続く所。"""
    found, run = [], []
    for i, day in enumerate(DAYS):
        if start <= str(day) <= end and not ordered[i]:
            run.append(i)
            continue
        found, run = found + ([run] if len(run) >= least else []), []
    return found + ([run] if len(run) >= least else [])


def inventory(orders):
    ordered, sold = defaultdict(Counter), defaultdict(Counter)
    for r in orders:
        key, i = (r["store_id"], r["category"]), (date.fromisoformat(r["ordered_at"]) - DAYS[0]).days
        ordered[key][i] += 1
        sold[key][i] += r["status"] == "completed"
    rows = []
    for key in sorted(ordered):
        out = [run for s, c, start, end, least in STOCKOUTS if (s, c) == key for run in empty_runs(ordered[key], start, end, least)]
        closed = {i for run in out for i in run}
        starts, restart = sorted(run[0] for run in out), {run[-1] + 1 for run in out}
        buffer = max(3, round(sum(sold[key].values()) / 334 * 6))
        stock = buffer
        for i, day in enumerate(DAYS):
            limit = next((s for s in starts if s > i), None)  # 次の欠品まで
            received = 0
            if i not in closed and (i == 0 or day.weekday() == 0 or i in restart):
                need = buffer + sum(sold[key][j] for j in range(i, i + 7))
                if limit is not None:
                    left = sum(sold[key][j] for j in range(i, limit))
                    need = min(need, left)
                received = max(0, need - stock)
            stock += received - sold[key][i]
            assert stock >= 0
            if i in closed:
                stock = 0
            rows.append((day, *key, received, sold[key][i], stock))
    return rows


def visits(orders, rng):
    seen = Counter()
    for r in orders:
        if r["store_id"] == ONLINE:  # 買った人は、その日にその売り場を見ている
            seen[(r["ordered_at"], 100000 + int(r["customer_id"]), r["customer_id"], r["category"])] += rng.randint(4, 12)
    for day in DAYS:
        for category, base in zip(CATEGORIES, (26, 24, 28, 20)):
            if category == "家電":
                base *= {9: 0.8, 10: 0.65, 11: 0.5}.get(day.month, 1)
            if any(category in c and start <= str(day) <= end for _, c, start, end, _ in SALES):
                base *= 1.35
            if day.weekday() >= 5:
                base *= 1.2
            for _ in range(max(0, round(rng.gauss(base, base * 0.12)))):
                visitor = 200000 + int(9000 * rng.random() ** 1.7)
                seen[(str(day), visitor, "", category)] += min(20, 1 + int(rng.expovariate(0.5)))
    return [(*key, pages) for key, pages in sorted(seen.items())]


if __name__ == "__main__":
    orders = read("raw_orders.csv")
    write("raw_sales.csv", ["sale_id", "sale_name", "category", "start_date", "end_date", "discount_percent"],
          [(i, name, c, start, end, percent) for i, (name, c, start, end, percent) in
           enumerate(((n, c, s, e, p) for n, cs, s, e, p in SALES for c in cs), 1)])
    write("raw_inventory.csv", ["stock_date", "store_id", "category", "received_qty", "sold_qty", "stock_qty"], inventory(orders))
    write("raw_web_visits.csv", ["visit_date", "visitor_id", "customer_id", "category", "page_views"], visits(orders, random.Random(7)))
