from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

_API_KEY_PATTERN = re.compile(
    r"(?i)\b(?:gsk_[A-Za-z0-9_-]{16,}|sk-(?:proj-)?[A-Za-z0-9_-]{16,})\b"
)
_IMAGE_DATA_PATTERN = re.compile(
    r"data:image/[A-Za-z0-9.+-]+;base64,[A-Za-z0-9+/=\r\n]+",
    re.IGNORECASE,
)


def default_data_directory() -> Path:
    configured_directory = os.environ.get("NEXUS_DATA_DIR")
    if configured_directory:
        return Path(configured_directory).expanduser()
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "N.E.X.U.S."
    return Path.home() / ".nexus"


class LocalStorage:
    """SQLite-backed local preferences and conversation history."""

    def __init__(self, database_path: str | Path | None = None) -> None:
        self.database_path = (
            Path(database_path)
            if database_path is not None
            else default_data_directory() / "nexus.sqlite3"
        )
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    messages_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS conversations_updated_at
                ON conversations(updated_at DESC)
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS quick_actions (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def get_setting(self, key: str, default: Any = None) -> Any:
        try:
            with self._connection() as connection:
                row = connection.execute(
                    "SELECT value_json FROM settings WHERE key = ?", (key,)
                ).fetchone()
        except (OSError, sqlite3.Error):
            return default
        if row is None:
            return default
        try:
            return json.loads(row["value_json"])
        except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
            try:
                with self._connection() as connection:
                    connection.execute("DELETE FROM settings WHERE key = ?", (key,))
            except (OSError, sqlite3.Error):
                pass
            return default

    def set_setting(self, key: str, value: Any) -> None:
        value_json = json.dumps(value, ensure_ascii=False)
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO settings(key, value_json) VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                """,
                (key, value_json),
            )

    @staticmethod
    def _message_text(message: Any) -> str:
        if not isinstance(message, dict):
            return ""
        content = message.get("content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            return "\n".join(
                item["text"].strip()
                for item in content
                if isinstance(item, dict)
                and item.get("type") == "text"
                and isinstance(item.get("text"), str)
                and item["text"].strip()
            )
        return ""

    @classmethod
    def _conversation_title(cls, messages: list[dict[str, Any]]) -> str:
        for message in messages:
            if not isinstance(message, dict):
                continue
            if message.get("role") != "user":
                continue
            text = cls._message_text(message)
            text = text.replace(
                "\n[Image omitted from saved conversation.]", ""
            ).strip()
            if text:
                return text[:80]
        return "New conversation"

    def save_conversation(
        self,
        conversation_id: str,
        messages: list[dict[str, Any]],
    ) -> None:
        if not conversation_id:
            raise ValueError("A conversation ID is required.")
        stored_messages = self._sanitize_messages(messages)
        if not stored_messages:
            return
        messages_json = json.dumps(stored_messages, ensure_ascii=False)
        title = self._conversation_title(stored_messages)
        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO conversations(id, title, messages_json, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    messages_json = excluded.messages_json,
                    updated_at = excluded.updated_at
                """,
                (conversation_id, title, messages_json, now, now),
            )

    @classmethod
    def _sanitize_messages(
        cls, messages: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        if not isinstance(messages, list):
            return []
        tool_names = {
            call["id"]: call["function"]["name"]
            for message in messages
            if isinstance(message, dict)
            for call in (
                message.get("tool_calls", [])
                if isinstance(message.get("tool_calls", []), list)
                else []
            )
            if isinstance(call, dict)
            and isinstance(call.get("id"), str)
            and isinstance(call.get("function"), dict)
            and isinstance(call["function"].get("name"), str)
        }
        stored_messages: list[dict[str, Any]] = []
        for original_message in messages:
            if not isinstance(original_message, dict):
                continue
            if original_message.get("role") == "system":
                continue
            message = deepcopy(original_message)
            content = message.get("content")
            tool_name = tool_names.get(message.get("tool_call_id"))
            if (
                message.get("role") == "tool"
                and tool_name == "get_recent_class_context"
            ):
                message["content"] = (
                    "[Recent class transcript omitted from saved conversation.]"
                )
                stored_messages.append(message)
                continue
            if (
                message.get("role") == "tool"
                and tool_name in {"read_file", "run_powershell"}
            ):
                message["content"] = (
                    "[Potentially sensitive tool output omitted from saved conversation.]"
                )
                stored_messages.append(message)
                continue
            if message.get("role") == "assistant":
                for call in message.get("tool_calls", []):
                    if not (
                        isinstance(call, dict)
                        and isinstance(call.get("function"), dict)
                    ):
                        continue
                    function = call["function"]
                    function_name = function.get("name")
                    if function_name == "type_or_press_keys":
                        try:
                            arguments = json.loads(
                                function.get("arguments", "{}")
                            )
                        except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
                            arguments = {}
                        if isinstance(arguments, dict):
                            function["arguments"] = json.dumps(
                                {
                                    "text": (
                                        "[Typed text omitted from saved conversation.]"
                                        if arguments.get("text")
                                        else ""
                                    ),
                                    "keys": arguments.get("keys", []),
                                },
                                ensure_ascii=False,
                            )
                    elif function_name == "write_file":
                        try:
                            arguments = json.loads(function.get("arguments", "{}"))
                        except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
                            arguments = {}
                        if isinstance(arguments, dict):
                            arguments["content"] = (
                                "[File content omitted from saved conversation.]"
                            )
                            function["arguments"] = json.dumps(
                                arguments, ensure_ascii=False
                            )
                    elif function_name == "run_powershell":
                        function["arguments"] = (
                            '{"command":"[PowerShell command omitted from saved conversation.]"}'
                        )
            if message.get("role") == "user" and isinstance(content, list):
                text_parts = [
                    item["text"]
                    for item in content
                    if isinstance(item, dict)
                    and item.get("type") == "text"
                    and isinstance(item.get("text"), str)
                ]
                if any(
                    isinstance(item, dict) and item.get("type") == "image_url"
                    for item in content
                ):
                    text_parts.append("[Image omitted from saved conversation.]")
                message["content"] = "\n".join(text_parts)
            stored_messages.append(cls._redact_sensitive_values(message))
        return stored_messages

    @classmethod
    def _redact_sensitive_values(cls, value: Any) -> Any:
        if isinstance(value, str):
            without_images = _IMAGE_DATA_PATTERN.sub(
                "[Image omitted from saved conversation.]", value
            )
            return _API_KEY_PATTERN.sub("[API key omitted]", without_images)
        if isinstance(value, list):
            return [cls._redact_sensitive_values(item) for item in value]
        if isinstance(value, dict):
            return {
                key: cls._redact_sensitive_values(item)
                for key, item in value.items()
            }
        return value

    def list_conversations(
        self, query: str = "", limit: int = 100
    ) -> list[dict[str, str]]:
        if limit < 1:
            raise ValueError("Conversation limit must be positive.")
        normalized_query = query.strip().casefold()
        with self._connection() as connection:
            if normalized_query:
                pattern = f"%{normalized_query}%"
                rows = connection.execute(
                    """
                    SELECT id, title, messages_json, updated_at
                    FROM conversations
                    WHERE lower(title) LIKE ? OR lower(messages_json) LIKE ?
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (pattern, pattern, limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT id, title, messages_json, updated_at
                    FROM conversations
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [
            {
                "id": row["id"],
                "title": str(row["title"]) if row["title"] is not None else "Untitled",
                "updated_at": str(row["updated_at"]) if row["updated_at"] is not None else "",
                "preview": self._conversation_preview(row["messages_json"]),
            }
            for row in rows
        ]

    @classmethod
    def _conversation_preview(cls, messages_json: str) -> str:
        try:
            messages = json.loads(messages_json)
        except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
            return ""
        if not isinstance(messages, list):
            return ""
        for message in reversed(messages):
            if not isinstance(message, dict):
                continue
            if message.get("role") not in {"user", "assistant"}:
                continue
            text = cls._message_text(message)
            if text:
                return text.replace("\n", " ")[:140]
        return ""

    def load_conversation(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT messages_json FROM conversations WHERE id = ?",
                (conversation_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Conversation not found: {conversation_id}")
        try:
            messages = json.loads(row["messages_json"])
        except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
            with self._connection() as connection:
                connection.execute(
                    "DELETE FROM conversations WHERE id = ?", (conversation_id,)
                )
            return []
        if not isinstance(messages, list):
            with self._connection() as connection:
                connection.execute(
                    "DELETE FROM conversations WHERE id = ?", (conversation_id,)
                )
            return []
        return [message for message in messages if isinstance(message, dict)]

    def get_conversation_title(self, conversation_id: str) -> str:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT title FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"Conversation not found: {conversation_id}")
        return str(row["title"])

    def rename_conversation(self, conversation_id: str, title: str) -> None:
        normalized_title = title.strip()
        if not normalized_title:
            raise ValueError("A conversation title is required.")
        if len(normalized_title) > 80:
            raise ValueError("Conversation titles are limited to 80 characters.")
        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE conversations SET title = ?, updated_at = ?
                WHERE id = ?
                """,
                (normalized_title, now, conversation_id),
            )
        if cursor.rowcount == 0:
            raise KeyError(f"Conversation not found: {conversation_id}")

    def delete_conversation(self, conversation_id: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM conversations WHERE id = ?", (conversation_id,)
            )
        return cursor.rowcount > 0

    def clear_conversations(self) -> int:
        with self._connection() as connection:
            cursor = connection.execute("DELETE FROM conversations")
        return cursor.rowcount

    def delete_expired_conversations(self, retention_days: int) -> int:
        if retention_days < 0:
            raise ValueError("Conversation retention days cannot be negative.")
        if retention_days == 0:
            return 0
        cutoff = (
            datetime.now(timezone.utc) - timedelta(days=retention_days)
        ).isoformat()
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM conversations WHERE updated_at < ?", (cutoff,)
            )
        return cursor.rowcount

    def export_conversation(self, conversation_id: str, destination: str | Path) -> None:
        messages = self.load_conversation(conversation_id)
        export_data = {
            "id": conversation_id,
            "title": self.get_conversation_title(conversation_id),
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "messages": messages,
        }
        Path(destination).write_text(
            json.dumps(export_data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def save_quick_action(
        self, action_id: str, name: str, prompt: str
    ) -> str:
        normalized_name = name.strip()
        normalized_prompt = prompt.strip()
        if not normalized_name or not normalized_prompt:
            raise ValueError("A workflow name and prompt are both required.")
        if not action_id:
            action_id = str(uuid4())
        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO quick_actions(id, name, prompt, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    prompt = excluded.prompt,
                    updated_at = excluded.updated_at
                """,
                (action_id, normalized_name, normalized_prompt, now, now),
            )
        return action_id

    def list_quick_actions(self) -> list[dict[str, str]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT id, name, prompt, updated_at
                FROM quick_actions
                ORDER BY name COLLATE NOCASE
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_quick_action(self, action_id: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM quick_actions WHERE id = ?", (action_id,)
            )
        return cursor.rowcount > 0

    @staticmethod
    def new_conversation_id() -> str:
        return str(uuid4())
