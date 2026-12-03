import unittest

from conversation_history import trim_conversation_history


class TrimConversationHistoryTests(unittest.TestCase):
    def test_keeps_system_message_and_only_most_recent_turns(self) -> None:
        messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "answer one"},
            {"role": "user", "content": "second"},
            {"role": "assistant", "content": "answer two"},
            {"role": "user", "content": "third"},
            {"role": "assistant", "content": "answer three"},
        ]

        trim_conversation_history(messages, max_turns=2)

        self.assertEqual(
            [message["content"] for message in messages],
            ["system", "second", "answer two", "third", "answer three"],
        )

    def test_tool_followup_image_remains_in_its_request_turn(self) -> None:
        messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "older request"},
            {"role": "assistant", "content": "older answer"},
            {"role": "user", "content": "inspect my screen"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [{"id": "call-1"}],
            },
            {"role": "tool", "tool_call_id": "call-1", "content": '{"status":"captured"}'},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Analyze this screen."},
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64,private-payload"},
                    },
                ],
            },
            {"role": "assistant", "content": "Screen analysis"},
        ]

        trim_conversation_history(messages, max_turns=1)

        self.assertEqual(
            [message["role"] for message in messages],
            ["system", "user", "assistant", "tool", "user", "assistant"],
        )
        self.assertEqual(
            messages[-2]["content"],
            "Analyze this screen.\n[Image omitted from conversation history.]",
        )
        self.assertNotIn("private-payload", repr(messages))


if __name__ == "__main__":
    unittest.main()
