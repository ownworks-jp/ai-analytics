"""やり取りの保存先。手元ではSQLite、Cloud RunではFirestore。
Cloud Runのディスクは再起動で消えるので、本番でSQLiteは使わない。"""
import json
import logging
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from urllib.parse import quote


log = logging.getLogger("app")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def event(chat: dict, kind: str, **data) -> None:
    chat["events"].append({"at": now(), "kind": kind, **data})


def new_chat(user: str, question: str, **more) -> dict:
    chat = {"id": uuid.uuid4().hex, "created_at": now(), "user": user, "question": question,
            "status": "planning", "history": [], "events": [], **more}
    event(chat, "質問", message=question)
    return chat


class SQLiteAuth:
    """ログイン用の記録（kindごとのキーと値）の読み書き。表は、ログイン機能を使うときに初めて作る。"""

    def __init__(self, con):
        self.con = con
        con.execute("create table if not exists auth (kind text, key text, expires_at text, body text, primary key (kind, key))")

    def get(self, kind: str, key: str) -> dict | None:
        row = self.con.execute("select body from auth where kind = ? and key = ?", (kind, key)).fetchone()
        return json.loads(row[0]) if row else None

    def find(self, kind: str) -> list[tuple[str, dict]]:
        return [(k, json.loads(b)) for k, b in self.con.execute("select key, body from auth where kind = ?", (kind,))]

    def put(self, kind: str, key: str, value: dict) -> None:
        self.con.execute("insert or replace into auth values (?, ?, ?, ?)",
                         (kind, key, value.get("expires_at"), json.dumps(value, ensure_ascii=False)))

    def delete(self, kind: str, key: str) -> None:
        self.con.execute("delete from auth where kind = ? and key = ?", (kind, key))


class FirestoreAuth:
    """SQLiteAuth と同じ操作。Firestoreの決まり（読んでから書く）に合わせ、書き込みは最後にまとめる。"""

    def __init__(self, store, transaction=None):
        self.store, self.transaction, self.writes = store, transaction, []

    def _ref(self, kind: str, key: str):
        return self.store.auth.document(f"{kind}:{quote(key, safe='')}")

    def get(self, kind: str, key: str) -> dict | None:
        doc = self._ref(kind, key).get(transaction=self.transaction)
        return json.loads(doc.get("body")) if doc.exists else None

    def find(self, kind: str) -> list[tuple[str, dict]]:
        query = self.store.auth.where(filter=self.store.fs.FieldFilter("kind", "==", kind))
        return [(d.get("key"), json.loads(d.get("body"))) for d in query.stream(transaction=self.transaction)]

    def put(self, kind: str, key: str, value: dict) -> None:
        self.writes.append((self._ref(kind, key), {"kind": kind, "key": key, "expires_at": value.get("expires_at"),
                                                   "body": json.dumps(value, ensure_ascii=False)}))

    def delete(self, kind: str, key: str) -> None:
        self.writes.append((self._ref(kind, key), None))


class SQLiteStore:
    def __init__(self, path: str):
        self.lock = threading.Lock()
        self.con = sqlite3.connect(path, check_same_thread=False, timeout=30)  # MCPサーバーと同時に書くことがある
        self.con.execute("create table if not exists chats (id text primary key, created_at text, status text, body text)")
        self.con.execute("create table if not exists settings (key text primary key, body text)")
        self.con.execute("create table if not exists boards (id text primary key, body text)")

    def save(self, chat: dict) -> None:
        with self.lock, self.con:
            self.con.execute("insert or replace into chats values (?, ?, ?, ?)",
                             (chat["id"], chat["created_at"], chat["status"], json.dumps(chat, ensure_ascii=False)))

    def get(self, chat_id: str) -> dict | None:
        with self.lock:
            row = self.con.execute("select body from chats where id = ?", (chat_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def claim(self, chat: dict, status: str) -> bool:
        """確認待ちのときだけ状態を進める。二重に押されても1回しか実行しない。"""
        body = json.dumps({**chat, "status": status}, ensure_ascii=False)
        with self.lock, self.con:
            cursor = self.con.execute(
                "update chats set status = ?, body = ? where id = ? and status = 'waiting' and body = ?",
                (status, body, chat["id"], json.dumps(chat, ensure_ascii=False)))
        return cursor.rowcount == 1

    def recent(self, limit: int) -> list[dict]:
        with self.lock:
            rows = self.con.execute("select body from chats order by created_at desc limit ?", (limit,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def asked(self, user: str, limit: int) -> list[dict]:
        """その人が画面でした質問。ほかの人の記録や、MCPの記録の多さに左右されない。"""
        with self.lock:
            rows = self.con.execute("select body from chats where json_extract(body, '$.user') = ? and coalesce(json_extract(body, '$.via'), '') = '' "
                                    "order by created_at desc limit ?", (user, limit)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def get_setting(self, key: str) -> dict | None:
        with self.lock:
            row = self.con.execute("select body from settings where key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put_setting(self, key: str, value: dict) -> None:
        with self.lock, self.con:
            self.con.execute("insert or replace into settings values (?, ?)", (key, json.dumps(value, ensure_ascii=False)))

    def boards(self) -> list[dict]:
        with self.lock:
            rows = self.con.execute("select body from boards").fetchall()
        return [json.loads(r[0]) for r in rows]

    def get_board(self, board_id: str) -> dict | None:
        with self.lock:
            row = self.con.execute("select body from boards where id = ?", (board_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def put_board(self, board: dict) -> None:
        with self.lock, self.con:
            self.con.execute("insert or replace into boards values (?, ?)", (board["id"], json.dumps(board, ensure_ascii=False)))

    def change_board(self, board_id: str, change) -> dict | None:
        """最新の中身を読んで書き換える。change の中で例外が出たら、何も変えない。"""
        with self.lock, self.con:
            self.con.execute("begin immediate")
            row = self.con.execute("select body from boards where id = ?", (board_id,)).fetchone()
            if not row:
                return None
            board = json.loads(row[0])
            change(board)
            self.con.execute("update boards set body = ? where id = ?", (json.dumps(board, ensure_ascii=False), board_id))
        return board

    def delete_board(self, board_id: str) -> None:
        with self.lock, self.con:
            self.con.execute("delete from boards where id = ?", (board_id,))

    def get_auth(self, kind: str, key: str) -> dict | None:
        with self.lock:
            return SQLiteAuth(self.con).get(kind, key)

    def atomic(self, change):
        """change(tx) の読み書きを、割り込まれない1つの操作にする。例外が出たら何も残さない。"""
        with self.lock, self.con:
            tx = SQLiteAuth(self.con)
            self.con.execute("begin immediate")
            return change(tx)

    def purge_auth(self, now: str) -> None:
        self.atomic(lambda tx: self.con.execute("delete from auth where expires_at < ?", (now,)))


class FirestoreStore:
    def __init__(self):
        from google.cloud import firestore

        self.fs = firestore
        client = firestore.Client()
        name = os.getenv("FIRESTORE_COLLECTION", "ai_analytics_chats")
        self.chats = client.collection(name)
        self.settings = client.collection(f"{name}_settings")
        self.auth = client.collection(f"{name}_auth")
        self.board_docs = client.collection(f"{name}_boards")

    # Firestoreは配列の中の配列を保存できないので、全体をJSONにして持つ
    @staticmethod
    def _doc(chat: dict) -> dict:
        return {"created_at": chat["created_at"], "status": chat["status"], "asked_by": "" if chat.get("via") else chat["user"], "body": json.dumps(chat, ensure_ascii=False)}

    def save(self, chat: dict) -> None:
        self.chats.document(chat["id"]).set(self._doc(chat))

    def get(self, chat_id: str) -> dict | None:
        doc = self.chats.document(chat_id).get()
        return json.loads(doc.get("body")) if doc.exists else None

    def claim(self, chat: dict, status: str) -> bool:
        ref = self.chats.document(chat["id"])
        before = self._doc(chat)

        @self.fs.transactional
        def advance(transaction):
            current = ref.get(transaction=transaction)
            if not current.exists or current.get("status") != "waiting" or current.get("body") != before["body"]:
                return False
            transaction.set(ref, self._doc({**chat, "status": status}))
            return True

        return advance(self.chats._client.transaction())

    def boards(self) -> list[dict]:
        return [json.loads(d.get("body")) for d in self.board_docs.stream()]

    def get_board(self, board_id: str) -> dict | None:
        doc = self.board_docs.document(board_id).get()
        return json.loads(doc.get("body")) if doc.exists else None

    def put_board(self, board: dict) -> None:
        self.board_docs.document(board["id"]).set({"body": json.dumps(board, ensure_ascii=False)})

    def change_board(self, board_id: str, change) -> dict | None:
        ref = self.board_docs.document(board_id)

        @self.fs.transactional
        def write(transaction):
            doc = ref.get(transaction=transaction)
            if not doc.exists:
                return None
            board = json.loads(doc.get("body"))
            change(board)
            transaction.set(ref, {"body": json.dumps(board, ensure_ascii=False)})
            return board

        return write(self.board_docs._client.transaction())

    def delete_board(self, board_id: str) -> None:
        self.board_docs.document(board_id).delete()

    def recent(self, limit: int) -> list[dict]:
        query = self.chats.order_by("created_at", direction=self.fs.Query.DESCENDING).limit(limit)
        return [json.loads(d.get("body")) for d in query.stream()]

    def asked(self, user: str, limit: int) -> list[dict]:
        """SQLiteStore.asked と同じ。asked_by と created_at の複合索引が要る（READMEの手順で作る）。"""
        from google.api_core.exceptions import FailedPrecondition

        query = self.chats.where(filter=self.fs.FieldFilter("asked_by", "==", user)).order_by("created_at", direction=self.fs.Query.DESCENDING).limit(limit)
        try:
            return [json.loads(d.get("body")) for d in query.stream()]
        except FailedPrecondition:  # 索引がまだない。画面を止めずに、全員の新しいものの中から探す
            log.error("Firestoreの索引がないため、質問の履歴が欠けることがあります。READMEの手順で作ってください")
            return [c for c in self.recent(limit) if c["user"] == user and not c.get("via")]

    def get_setting(self, key: str) -> dict | None:
        doc = self.settings.document(key).get()
        return json.loads(doc.get("body")) if doc.exists else None

    def put_setting(self, key: str, value: dict) -> None:
        self.settings.document(key).set({"body": json.dumps(value, ensure_ascii=False)})

    def get_auth(self, kind: str, key: str) -> dict | None:
        return FirestoreAuth(self).get(kind, key)

    def atomic(self, change):
        @self.fs.transactional
        def run(transaction):
            tx = FirestoreAuth(self, transaction)
            found = change(tx)
            for ref, value in tx.writes:
                transaction.delete(ref) if value is None else transaction.set(ref, value)
            return found

        return run(self.auth._client.transaction())

    def purge_auth(self, now: str) -> None:
        for doc in self.auth.where(filter=self.fs.FieldFilter("expires_at", "<", now)).limit(100).stream():
            doc.reference.delete()


def create():
    default = "firestore" if os.getenv("K_SERVICE") else "sqlite"
    mode = os.getenv("STORE_MODE", default)
    if mode == "firestore":
        return FirestoreStore()
    if mode != "sqlite":
        raise RuntimeError("STORE_MODE は sqlite か firestore にしてください")
    return SQLiteStore(os.getenv("SQLITE_PATH", "history.db"))
