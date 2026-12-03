from __future__ import annotations

from typing import Any


def trim_conversation_history(
    messages: list[dict[str, Any]], *, max_turns: int
) -> None:
    """Keep recent complete user turns and remove old image payloads."""
    if max_turns < 1:
        raise ValueError("max_turns must be at least 1")

    for message in messages:
        content = message.get("content")
        if message.get("role") != "user" or not isinstance(content, list):
            continue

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
            text_parts.append("[Image omitted from conversation history.]")
        message["content"] = "\n".join(text_parts)

    conversation_start = (
        1 if messages and messages[0].get("role") == "system" else 0
    )
    turn_starts: list[int] = []
    for index in range(conversation_start, len(messages)):
        if messages[index].get("role") != "user":
            continue
        if index == conversation_start:
            turn_starts.append(index)
            continue

        previous = messages[index - 1]
        if previous.get("role") == "assistant" and not previous.get("tool_calls"):
            turn_starts.append(index)

    if len(turn_starts) > max_turns:
        keep_from = turn_starts[-max_turns]
        messages[conversation_start:] = messages[keep_from:]
