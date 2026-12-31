"""時刻が来たダッシュボードを1回だけ更新して終わる。Cloud Runでは、Cloud Schedulerから Cloud Run ジョブとして動かす。
    python -m app.refresh"""
import logging

from . import boards, store

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logging.info("%d個のダッシュボードを更新しました", boards.run_due(store.create()))
