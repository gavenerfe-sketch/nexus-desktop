import json
import tempfile
import unittest
from pathlib import Path

from local_storage import LocalStorage


class LocalStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.storage = LocalStorage(
            Path(self.temporary_directory.name) / "nexus.sqlite3"
        )

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_saves_and_searches_conversation_without_persisting_images(self) -> None:
        self.storage.save_conversation(
            "conversation-1",
            [
                {"role": "system", "content": "private system prompt"},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Explain this chart"},
                        {
                            "type": "image_url",
                            "image_url": {"url": "data:image/jpeg;base64,secret"},
                        },
                    ],
                },
                {
                    "role": "assistant",
                    "content": "The chart trends upward.",
                    "tool_calls": [
                        {
                            "id": "class-call",
                            "function": {
                                "name": "get_recent_class_context",
                                "arguments": "{}",
                            },
                        },
                        {
                            "id": "typing-call",
                            "function": {
                                "name": "type_or_press_keys",
                                "arguments": '{"text":"private typed text","keys":["enter"]}',
                            },
                        },
                        {
                            "id": "read-call",
                            "function": {
                                "name": "read_file",
                                "arguments": '{"path":"C:/private.txt"}',
                            },
                        },
                        {
                            "id": "write-call",
                            "function": {
                                "name": "write_file",
                                "arguments": '{"path":"C:/private.txt","content":"private transcript"}',
                            },
                        },
                        {
                            "id": "powershell-call",
                            "function": {
                                "name": "run_powershell",
                                "arguments": '{"command":"Write-Output gsk_test00000000000000000000000000000000"}',
                            },
                        },
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "class-call",
                    "content": "[2026-01-01] private transcript",
                },
                {
                    "role": "tool",
                    "tool_call_id": "typing-call",
                    "content": '{"status":"completed"}',
                },
                {
                    "role": "tool",
                    "tool_call_id": "read-call",
                    "content": "private transcript and gsk_test00000000000000000000000000000000",
                },
                {
                    "role": "tool",
                    "tool_call_id": "write-call",
                    "content": '{"characters_written":17}',
                },
                {
                    "role": "tool",
                    "tool_call_id": "powershell-call",
                    "content": "gsk_test00000000000000000000000000000000",
                },
                {
                    "role": "user",
                    "content": "A pasted key: sk-proj-abcdefghijklmnopqrstuvwxyz123456",
                },
            ],
        )

        messages = self.storage.load_conversation("conversation-1")
        serialized = json.dumps(messages)
        matches = self.storage.list_conversations("chart")

        self.assertNotIn("private system prompt", serialized)
        self.assertNotIn("base64,secret", serialized)
        self.assertNotIn("private transcript", serialized)
        self.assertNotIn("private typed text", serialized)
        self.assertNotIn("gsk_test00000000000000000000000000000000", serialized)
        self.assertNotIn("sk-proj-abcdefghijklmnopqrstuvwxyz123456", serialized)
        self.assertNotIn("Write-Output", serialized)
        self.assertIn("[PowerShell command omitted", serialized)
        self.assertIn("[Image omitted from saved conversation.]", serialized)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["title"], "Explain this chart")

    def test_settings_delete_and_export(self) -> None:
        self.storage.set_setting("appearance", "dark")
        self.assertEqual(self.storage.get_setting("appearance"), "dark")
        self.assertEqual(self.storage.get_setting("missing", "light"), "light")

        self.storage.save_conversation(
            "conversation-2",
            [{"role": "user", "content": "Save this chat"}],
        )
        self.storage.rename_conversation("conversation-2", "Renamed chat")
        self.storage.save_conversation(
            "conversation-2",
            [
                {"role": "user", "content": "Save this chat"},
                {"role": "assistant", "content": "One more turn."},
            ],
        )
        self.assertEqual(
            self.storage.get_conversation_title("conversation-2"), "Renamed chat"
        )
        export_path = Path(self.temporary_directory.name) / "conversation.json"
        self.storage.export_conversation("conversation-2", export_path)
        export_data = json.loads(export_path.read_text(encoding="utf-8"))
        self.assertEqual(export_data["messages"][0]["content"], "Save this chat")
        self.assertEqual(export_data["title"], "Renamed chat")
        self.assertTrue(self.storage.delete_conversation("conversation-2"))
        self.assertFalse(self.storage.delete_conversation("conversation-2"))

    def test_invalid_retention_and_limits_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.storage.delete_expired_conversations(-1)
        with self.assertRaises(ValueError):
            self.storage.list_conversations(limit=0)

    def test_malformed_settings_and_conversations_recover_to_defaults(self) -> None:
        with self.storage._connection() as connection:
            connection.execute(
                "INSERT INTO settings(key, value_json) VALUES(?, ?)",
                ("appearance", "{malformed"),
            )
            connection.execute(
                """
                INSERT INTO conversations(
                    id, title, messages_json, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?)
                """,
                (
                    "corrupt-conversation",
                    "Corrupt",
                    "{malformed",
                    "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00+00:00",
                ),
            )

        self.assertEqual(
            self.storage.get_setting("appearance", "light"),
            "light",
        )
        self.assertEqual(
            self.storage.get_setting("appearance", "light"),
            "light",
        )
        matches = self.storage.list_conversations()
        corrupt = next(
            item for item in matches if item["id"] == "corrupt-conversation"
        )
        self.assertEqual(corrupt["preview"], "")

    def test_malformed_saved_conversation_is_deleted_and_loads_empty(self) -> None:
        with self.storage._connection() as connection:
            connection.execute(
                """
                INSERT INTO conversations(
                    id, title, messages_json, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?)
                """,
                (
                    "broken-json",
                    "Broken",
                    "[not valid json",
                    "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00+00:00",
                ),
            )

        self.assertEqual(self.storage.load_conversation("broken-json"), [])
        self.assertFalse(self.storage.delete_conversation("broken-json"))

    def test_message_sanitizer_ignores_malformed_message_entries(self) -> None:
        stored = self.storage._sanitize_messages(
            ["bad", None, {"role": "user", "content": "valid"}]
        )
        self.assertEqual(
            stored,
            [{"role": "user", "content": "valid"}],
        )

    def test_saves_and_deletes_user_defined_workflows(self) -> None:
        action_id = self.storage.save_quick_action(
            "", "Study setup", "Open my notes app and prepare a study document."
        )
        actions = self.storage.list_quick_actions()

        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["id"], action_id)
        self.assertEqual(actions[0]["name"], "Study setup")
        self.assertTrue(self.storage.delete_quick_action(action_id))
        with self.assertRaises(ValueError):
            self.storage.save_quick_action("", " ", "No name")
        with self.assertRaises(ValueError):
            self.storage.rename_conversation(action_id, " ")


if __name__ == "__main__":
    unittest.main()
