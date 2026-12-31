"""手元のClaude CodeやClaudeデスクトップアプリから、同じ定義と同じデータで分析するためのMCPサーバー（stdio）。
道具の中身は app/mcp_tools.py にある。
このファイルの絶対パスを指定すれば、どのフォルダから起動しても動く。標準出力は通信に使うので、print は書かない。"""
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.stderr.reconfigure(encoding="utf-8")  # デスクトップアプリのログで文字化けさせない
if "SQLITE_PATH" not in os.environ:  # 質問画面（run-local.ps1）と同じ保存先
    folder = Path(os.getenv("LOCALAPPDATA") or Path.home() / ("AppData/Local" if os.name == "nt" else ".local/share")) / "ai-analytics-demo"
    # デスクトップアプリ（Windowsのストア形式）が AppData に作る新しいファイルは、アプリ専用の場所に隔離され、質問画面から見えない。
    # すでにあるファイルなら同じものを使えるので、ここでは作らない
    if not (folder / "history.db").exists():
        sys.exit(f"記録の保存先がありません。先に run-local.ps1 で質問画面を一度起動してください: {folder / 'history.db'}")
    os.environ["SQLITE_PATH"] = str(folder / "history.db")

os.environ["AUTH_MODE"] = "local"  # 手元で自分だけが使う。クラウドでは app/auth.py が起動を止める

from mcp.server.mcpserver.exceptions import ToolError

from app import groups, mcp_tools, store

USER = "local-user"  # 手元で自分だけが使う前提。人を見分ける仕組みはない


def alone() -> tuple:
    """グループで見られるデータを分けている保存先では動かさない。ここでは誰が使っているか分からず、全部見えてしまうため。"""
    if db.atomic(lambda tx: tx.find("group")):
        raise ToolError("グループで見られるデータを分けているため、この道具は使えません。画面から質問してください")
    return db, groups.Access(USER)


db = store.create()
server = mcp_tools.create(alone)

if __name__ == "__main__":
    server.run()
