"""Постоянная история отдельных чатов, изолированная по браузерной сессии."""
import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class SessionStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""CREATE TABLE IF NOT EXISTS sessions (
                session_hash TEXT PRIMARY KEY,
                state_json TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                active_chat_id TEXT
            )""")
            columns = {row[1] for row in connection.execute("PRAGMA table_info(sessions)")}
            if "active_chat_id" not in columns:
                connection.execute("ALTER TABLE sessions ADD COLUMN active_chat_id TEXT")
            connection.execute("""CREATE TABLE IF NOT EXISTS chats (
                id TEXT PRIMARY KEY, session_hash TEXT NOT NULL, title TEXT NOT NULL,
                custom_title INTEGER NOT NULL DEFAULT 0, state_json TEXT NOT NULL,
                mode TEXT NOT NULL, message_count INTEGER NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )""")
            connection.execute("CREATE INDEX IF NOT EXISTS chats_owner ON chats(session_hash)")
            chat_columns = {row[1] for row in connection.execute("PRAGMA table_info(chats)")}
            if "deleted_at" not in chat_columns:
                connection.execute("ALTER TABLE chats ADD COLUMN deleted_at TEXT")
            # Перенос старого диалога без изменения cookie или переписки.
            for owner, encoded, timestamp in connection.execute(
                    "SELECT session_hash, state_json, updated_at FROM sessions WHERE active_chat_id IS NULL").fetchall():
                chat_id = self.insert_chat(connection, owner, self.decode(encoded), timestamp=timestamp)
                connection.execute("UPDATE sessions SET active_chat_id = ? WHERE session_hash = ?", (chat_id, owner))

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @staticmethod
    def key(session_id):
        # Сам идентификатор cookie в базе не хранится.
        return hashlib.sha256(session_id.encode("utf-8")).hexdigest()

    @staticmethod
    def decode(encoded):
        state = json.loads(encoded)
        if not isinstance(state, dict):
            raise ValueError("Повреждён формат сохранённого диалога")
        return state

    @staticmethod
    def encode(state):
        return json.dumps(state, ensure_ascii=False, allow_nan=False)

    @staticmethod
    def automatic_title(state):
        first = next((m["text"] for m in state.get("messages", []) if m.get("role") == "user"), "")
        return " ".join(first.split())[:80] or "Новый диалог"

    def insert_chat(self, connection, owner, state, timestamp=None):
        chat_id, timestamp = uuid.uuid4().hex, timestamp or now()
        connection.execute("""INSERT INTO chats
            (id, session_hash, title, state_json, mode, message_count, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (chat_id, owner, self.automatic_title(state), self.encode(state), state.get("mode", "none"),
             len(state.get("messages", [])), timestamp, timestamp))
        return chat_id

    def active_chat(self, session_id):
        with closing(self.connect()) as connection:
            row = connection.execute("SELECT active_chat_id FROM sessions WHERE session_hash = ?", (self.key(session_id),)).fetchone()
        if row is None:
            raise LookupError("Чат не найден")
        return row[0]

    def load(self, session_id, chat_id=None):
        with closing(self.connect()) as connection:
            if chat_id is None:
                row = connection.execute("""SELECT c.state_json FROM sessions s JOIN chats c
                    ON c.id = s.active_chat_id AND c.session_hash = s.session_hash
                    WHERE s.session_hash = ? AND c.deleted_at IS NULL""", (self.key(session_id),)).fetchone()
            else:
                row = connection.execute("SELECT state_json FROM chats WHERE id = ? AND session_hash = ? AND deleted_at IS NULL",
                                         (chat_id, self.key(session_id))).fetchone()
        if row is None:
            if chat_id is not None:
                raise LookupError("Чат не найден")
            return None
        return self.decode(row[0])

    def save(self, session_id, state, chat_id=None):
        owner, encoded, timestamp = self.key(session_id), self.encode(state), now()
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            session = connection.execute("SELECT active_chat_id FROM sessions WHERE session_hash = ?", (owner,)).fetchone()
            if session is None:
                if chat_id is not None:
                    raise LookupError("Чат не найден")
                chat_id = self.insert_chat(connection, owner, state)
                connection.execute("INSERT INTO sessions (session_hash, state_json, active_chat_id, updated_at) VALUES (?, ?, ?, ?)",
                                   (owner, encoded, chat_id, timestamp))
                return chat_id
            chat_id = chat_id or session[0]
            if not connection.execute("SELECT 1 FROM chats WHERE id = ? AND session_hash = ? AND deleted_at IS NULL", (chat_id, owner)).fetchone():
                raise LookupError("Чат не найден")
            connection.execute("""UPDATE chats SET state_json = ?, mode = ?, message_count = ?, updated_at = ?,
                title = CASE WHEN custom_title = 0 THEN ? ELSE title END WHERE id = ? AND session_hash = ?""",
                (encoded, state.get("mode", "none"), len(state.get("messages", [])), timestamp,
                 self.automatic_title(state), chat_id, owner))
            if chat_id == session[0]:
                connection.execute("UPDATE sessions SET state_json = ?, updated_at = ? WHERE session_hash = ?", (encoded, timestamp, owner))
        return chat_id

    def create_chat(self, session_id, state):
        owner = self.key(session_id)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if not connection.execute("SELECT 1 FROM sessions WHERE session_hash = ?", (owner,)).fetchone():
                raise LookupError("Чат не найден")
            chat_id = self.insert_chat(connection, owner, state)
            connection.execute("UPDATE sessions SET active_chat_id = ?, state_json = ?, updated_at = ? WHERE session_hash = ?",
                               (chat_id, self.encode(state), now(), owner))
        return chat_id

    def select_chat(self, session_id, chat_id):
        owner = self.key(session_id)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT state_json FROM chats WHERE id = ? AND session_hash = ? AND deleted_at IS NULL", (chat_id, owner)).fetchone()
            if row is None:
                raise LookupError("Чат не найден")
            connection.execute("UPDATE sessions SET active_chat_id = ?, state_json = ? WHERE session_hash = ?", (chat_id, row[0], owner))

    def rename_chat(self, session_id, chat_id, title):
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 80:
            raise ValueError("Название должно содержать от 1 до 80 символов")
        with closing(self.connect()) as connection, connection:
            result = connection.execute("UPDATE chats SET title = ?, custom_title = 1 WHERE id = ? AND session_hash = ? AND deleted_at IS NULL",
                                        (title.strip(), chat_id, self.key(session_id)))
            if result.rowcount != 1:
                raise LookupError("Чат не найден")

    def list_chats(self, session_id):
        with closing(self.connect()) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute("""SELECT id, title, mode, message_count, created_at, updated_at
                FROM chats WHERE session_hash = ? AND deleted_at IS NULL ORDER BY updated_at DESC, id DESC""", (self.key(session_id),)).fetchall()
        return [dict(row) for row in rows]

    def export_all(self, session_id):
        with closing(self.connect()) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute("""SELECT id, title, created_at, updated_at, state_json
                FROM chats WHERE session_hash = ? AND deleted_at IS NULL ORDER BY created_at, id""", (self.key(session_id),)).fetchall()
        return [{k: row[k] for k in ("id", "title", "created_at", "updated_at")} | {"state": self.decode(row["state_json"])} for row in rows]

    def delete_chat(self, session_id, chat_id, empty_state):
        """Удаление из истории в корзину. Остальные чаты и их данные не изменяются."""
        owner = self.key(session_id)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            result = connection.execute("UPDATE chats SET deleted_at = ? WHERE id = ? AND session_hash = ? AND deleted_at IS NULL",
                                        (now(), chat_id, owner))
            if result.rowcount != 1:
                raise LookupError("Чат не найден")
            active = connection.execute("SELECT active_chat_id FROM sessions WHERE session_hash = ?", (owner,)).fetchone()
            if active[0] == chat_id:
                replacement = connection.execute("""SELECT id, state_json FROM chats WHERE session_hash = ?
                    AND deleted_at IS NULL ORDER BY updated_at DESC, id DESC LIMIT 1""", (owner,)).fetchone()
                if replacement is None:
                    new_id = self.insert_chat(connection, owner, empty_state)
                    replacement = (new_id, self.encode(empty_state))
                connection.execute("UPDATE sessions SET active_chat_id = ?, state_json = ?, updated_at = ? WHERE session_hash = ?",
                                   (replacement[0], replacement[1], now(), owner))

    def list_deleted(self, session_id):
        with closing(self.connect()) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute("""SELECT id, title, mode, message_count, deleted_at FROM chats
                WHERE session_hash = ? AND deleted_at IS NOT NULL ORDER BY deleted_at DESC, id DESC""",
                (self.key(session_id),)).fetchall()
        return [dict(row) for row in rows]

    def restore_chat(self, session_id, chat_id):
        with closing(self.connect()) as connection, connection:
            result = connection.execute("UPDATE chats SET deleted_at = NULL WHERE id = ? AND session_hash = ? AND deleted_at IS NOT NULL",
                                        (chat_id, self.key(session_id)))
            if result.rowcount != 1:
                raise LookupError("Чат не найден")
