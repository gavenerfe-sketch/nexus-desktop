import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import assistant_service
from assistant_service import (
    AssistantService,
    TOOL_DECLARATIONS,
    TOOL_FUNCTIONS,
    TOOL_SCHEMAS,
    validate_tool_arguments,
)


def ollama_tags_response(*model_names: str) -> io.BytesIO:
    models = [{"name": name} for name in model_names]
    return io.BytesIO(json.dumps({"models": models}).encode())


class AssistantServiceTests(unittest.TestCase):
    def test_selects_supported_provider_models(self) -> None:
        service = AssistantService("openai")

        self.assertEqual(service.model_name, "gpt-4o-mini")
        self.assertEqual(service.transcription_model, "whisper-1")
        self.assertEqual(
            AssistantService("groq").transcription_model,
            "whisper-large-v3-turbo",
        )
        self.assertEqual(AssistantService("ollama").model_name, "qwen3:4b")
        with self.assertRaisesRegex(RuntimeError, "Cloud speech transcription requires"):
            AssistantService("ollama").transcription_model
        with self.assertRaisesRegex(RuntimeError, "Cloud speech transcription requires"):
            AssistantService("ollama").transcribe_wav(b"audio")
        with self.assertRaises(ValueError):
            AssistantService("unsupported")

    def test_ollama_provider_uses_local_chat_without_cloud_client(self) -> None:
        service = AssistantService("ollama")
        response = io.BytesIO(
            json.dumps({"message": {"content": "Local answer"}}).encode()
        )
        statuses = []
        requests = []

        def fake_urlopen(request, timeout):
            requests.append(request)
            if request.full_url == assistant_service.OLLAMA_TAGS_URL:
                return ollama_tags_response(
                    "my-agent:latest", "qwen2.5-coder:1.5b"
                )
            return response

        with (
            patch.object(service, "get_client", side_effect=AssertionError),
            patch.object(assistant_service, "urlopen", side_effect=fake_urlopen),
        ):
            text, calls = service.stream_chat_message(
                [{"role": "user", "content": "Hello"}],
                lambda _text: None,
                on_status=statuses.append,
            )

        self.assertEqual(text, "Local answer")
        self.assertEqual(calls, [])
        self.assertEqual(service.last_backend, "ollama")
        self.assertEqual(service.last_model, "my-agent:latest")
        self.assertTrue(any("Using local Ollama" in status for status in statuses))
        chat_payload = json.loads(requests[-1].data)
        self.assertNotIn("tools", chat_payload)

    def test_selected_ollama_chat_model_is_tried_before_defaults(self) -> None:
        service = AssistantService("ollama")
        service.set_ollama_chat_model("qwen2.5-coder:1.5b")
        response = io.BytesIO(
            json.dumps({"message": {"content": "Selected model answer"}}).encode()
        )
        requests = []

        def fake_urlopen(request, timeout):
            requests.append(request)
            if request.full_url == assistant_service.OLLAMA_TAGS_URL:
                return ollama_tags_response(
                    "my-agent:latest", "qwen2.5-coder:1.5b"
                )
            return response

        with patch.object(assistant_service, "urlopen", side_effect=fake_urlopen):
            text, calls = service.stream_chat_message(
                [{"role": "user", "content": "Hello"}], lambda _text: None
            )

        self.assertEqual(text, "Selected model answer")
        self.assertEqual(calls, [])
        self.assertEqual(
            json.loads(requests[-1].data)["model"], "qwen2.5-coder:1.5b"
        )

    def test_local_transcription_uses_configured_whisper_backend(self) -> None:
        service = AssistantService("ollama")
        service.set_transcription_mode("local")
        service.set_local_speech_model("base", "models/faster-whisper-base")
        transcriber = service._local_speech_transcriber
        self.assertIsNotNone(transcriber)

        with patch.object(
            transcriber, "transcribe_wav", return_value="offline transcript"
        ) as transcribe:
            result = service.transcribe_wav(b"wav-data")

        self.assertEqual(result, "offline transcript")
        transcribe.assert_called_once_with(b"wav-data")
        self.assertEqual(service.last_backend, "faster-whisper")
        self.assertEqual(service.last_model, "faster-whisper-base")

    def test_ollama_model_inspection_returns_reported_capabilities(self) -> None:
        service = AssistantService("ollama")

        def fake_urlopen(request, timeout):
            if request.full_url == assistant_service.OLLAMA_TAGS_URL:
                return ollama_tags_response("my-agent:latest")
            return io.BytesIO(
                json.dumps(
                    {"capabilities": ["completion", "tools"]}
                ).encode()
            )

        with patch.object(assistant_service, "urlopen", side_effect=fake_urlopen):
            models = service.inspect_ollama_models()

        self.assertEqual(
            models, {"my-agent:latest": ("completion", "tools")}
        )

    def test_ollama_only_sends_relevant_tool_schemas(self) -> None:
        ordinary_tools = AssistantService._ollama_tools_for_messages(
            [{"role": "user", "content": "Hello"}]
        )
        search_tools = AssistantService._ollama_tools_for_messages(
            [{"role": "user", "content": "Search the web for today's weather."}]
        )

        self.assertEqual(ordinary_tools, [])
        self.assertEqual(
            [tool["function"]["name"] for tool in search_tools],
            ["web_search"],
        )

    def test_ollama_provider_summarizes_locally_without_cloud_client(self) -> None:
        service = AssistantService("ollama")
        response = io.BytesIO(
            json.dumps({"message": {"content": "## Key Takeaways\n- Local summary"}})
            .encode()
        )
        with (
            patch.object(service, "get_client", side_effect=AssertionError),
            patch.object(
                assistant_service,
                "urlopen",
                side_effect=[ollama_tags_response("qwen3:4b"), response],
            ),
        ):
            summary = service.summarize_class_notes("lecture transcript")

        self.assertIn("Local summary", summary)
        self.assertEqual(service.last_backend, "ollama")

    def test_tries_newest_active_groq_model_before_older_candidates(self) -> None:
        service = AssistantService()
        attempted_models = []

        class FreePlanUnavailableError(RuntimeError):
            status_code = 403

        def create_completion(**kwargs: object) -> list[object]:
            model = kwargs["model"]
            attempted_models.append(model)
            if model == "qwen/qwen3.8-27b":
                raise FreePlanUnavailableError("not available on free plan")
            self.assertEqual(kwargs["max_completion_tokens"], 800)
            return []

        service._client = SimpleNamespace(
            models=SimpleNamespace(
                list=lambda: SimpleNamespace(
                    data=[
                        SimpleNamespace(
                            id="whisper-large-v3-turbo",
                            created=500,
                            active=True,
                        ),
                        SimpleNamespace(
                            id="qwen/qwen3.8-27b",
                            created=400,
                            active=True,
                        ),
                        SimpleNamespace(
                            id="openai/gpt-oss-20b",
                            created=300,
                            active=True,
                        ),
                        SimpleNamespace(
                            id="future-inactive-model",
                            created=600,
                            active=False,
                        ),
                    ]
                )
            ),
            chat=SimpleNamespace(
                completions=SimpleNamespace(create=create_completion)
            ),
        )

        text, calls = service.stream_chat_message(
            [{"role": "user", "content": "Hello"}], lambda _text: None
        )

        self.assertEqual(
            attempted_models, ["qwen/qwen3.8-27b", "openai/gpt-oss-20b"]
        )
        self.assertEqual(text, "")
        self.assertEqual(calls, [])
        self.assertEqual(service.last_model, "openai/gpt-oss-20b")

    def test_tool_schemas_reject_extra_arguments_and_filter_signature(self) -> None:
        self.assertTrue(
            all(
                tool["function"]["parameters"]["additionalProperties"] is False
                for tool in TOOL_DECLARATIONS
            )
        )
        with self.assertRaisesRegex(ValueError, "Unexpected tool argument"):
            validate_tool_arguments("get_time", {"hallucinated": True})

        with patch.dict(
            TOOL_SCHEMAS,
            {
                "get_time": {
                    "type": "object",
                    "properties": {"unused": {"type": "string"}},
                    "required": [],
                    "additionalProperties": False,
                }
            },
        ):
            self.assertEqual(
                validate_tool_arguments("get_time", {"unused": "ignored"}), {}
            )

    def test_groq_failure_falls_back_to_ollama_with_image_and_keep_alive(self) -> None:
        service = AssistantService()
        service._client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **_kwargs: (_ for _ in ()).throw(
                        RuntimeError("Groq unavailable")
                    )
                )
            )
        )
        response = io.BytesIO(
            json.dumps(
                {"message": {"content": "Local vision answer", "tool_calls": []}}
            ).encode()
        )
        requests = []

        def fake_urlopen(request, timeout):
            requests.append((request, timeout))
            if request.full_url == assistant_service.OLLAMA_TAGS_URL:
                return ollama_tags_response(assistant_service.OLLAMA_VISION_MODEL)
            if request.full_url == assistant_service.OLLAMA_SHOW_URL:
                return io.BytesIO(
                    json.dumps(
                        {"capabilities": ["completion", "vision"]}
                    ).encode()
                )
            return response

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Describe this screen."},
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/png;base64,cGl4ZWw="},
                    },
                ],
            }
        ]
        updates = []
        with patch.object(assistant_service, "urlopen", side_effect=fake_urlopen):
            text, calls = service.stream_chat_message(
                messages, updates.append, on_status=updates.append
            )

        request, timeout = requests[-1]
        payload = json.loads(request.data)
        self.assertEqual(timeout, 30)
        self.assertEqual(payload["keep_alive"], "90s")
        self.assertEqual(payload["model"], "qwen2.5vl:3b")
        self.assertEqual(payload["messages"][0]["images"], ["cGl4ZWw="])
        self.assertEqual(text, "Local vision answer")
        self.assertEqual(calls, [])
        self.assertEqual(service.last_backend, "ollama")
        self.assertTrue(any("Groq is unavailable" in update for update in updates))

    def test_missing_groq_key_falls_back_to_ollama(self) -> None:
        service = AssistantService()
        statuses = []
        response = io.BytesIO(
            json.dumps({"message": {"content": "Local answer"}}).encode()
        )
        with (
            patch.object(
                service,
                "get_client",
                side_effect=RuntimeError("No Groq API key is configured."),
            ),
            patch.object(
                assistant_service,
                "urlopen",
                side_effect=[ollama_tags_response("qwen3:4b"), response],
            ),
        ):
            text, calls = service.stream_chat_message(
                [{"role": "user", "content": "Hello"}],
                lambda _text: None,
                on_status=statuses.append,
            )

        self.assertEqual(text, "Local answer")
        self.assertEqual(calls, [])
        self.assertEqual(service.last_backend, "ollama")
        self.assertTrue(any("no API key is configured" in status for status in statuses))

    def test_reports_groq_failure_when_ollama_fallback_also_fails(self) -> None:
        service = AssistantService()

        class UnauthorizedError(RuntimeError):
            status_code = 401

        def fail_groq(**_kwargs: object) -> None:
            raise UnauthorizedError("unauthorized")

        service._client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(create=fail_groq)
            )
        )
        with patch.object(
            assistant_service,
            "urlopen",
            side_effect=[ollama_tags_response("qwen3:4b"), TimeoutError()],
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                r"Groq request failed: authorization failed \(HTTP 401\).*"
                r"Local Ollama fallback also failed",
            ):
                service.stream_chat_message(
                    [{"role": "user", "content": "Hello"}], lambda _text: None
                )

    def test_ollama_text_backup_model_is_tried_after_primary_model_failure(self) -> None:
        service = AssistantService()
        service._client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **_kwargs: (_ for _ in ()).throw(
                        RuntimeError("Groq unavailable")
                    )
                )
            )
        )
        payloads = []
        responses = [
            {"error": "model not found"},
            {"message": {"content": "Backup answer"}},
        ]

        def fake_urlopen(request, timeout):
            if request.full_url == assistant_service.OLLAMA_TAGS_URL:
                return ollama_tags_response("qwen3:4b", "llama3.2:3b")
            payloads.append(json.loads(request.data))
            return io.BytesIO(json.dumps(responses[len(payloads) - 1]).encode())

        with patch.object(assistant_service, "urlopen", side_effect=fake_urlopen):
            text, calls = service.stream_chat_message(
                [{"role": "user", "content": "Hello"}], lambda _text: None
            )

        self.assertEqual([payload["model"] for payload in payloads], [
            "qwen3:4b",
            "llama3.2:3b",
        ])
        self.assertTrue(all(payload["keep_alive"] == "90s" for payload in payloads))
        self.assertEqual(text, "Backup answer")
        self.assertEqual(calls, [])

    def test_class_summary_uses_local_chat_fallback(self) -> None:
        service = AssistantService()
        service._client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **_kwargs: (_ for _ in ()).throw(
                        RuntimeError("Groq unavailable")
                    )
                )
            )
        )
        response = io.BytesIO(
            json.dumps(
                {"message": {"content": "## Key Takeaways\n- Lecture summary"}}
            ).encode()
        )
        statuses = []

        with patch.object(
            assistant_service,
            "urlopen",
            side_effect=[ollama_tags_response("qwen3:4b"), response],
        ):
            summary = service.summarize_class_notes(
                "private lecture transcript", on_status=statuses.append
            )

        self.assertIn("Lecture summary", summary)
        self.assertEqual(service.last_backend, "ollama")
        self.assertTrue(any("local Ollama" in status for status in statuses))

    def test_network_options_are_bounded_and_reset_the_cached_client(self) -> None:
        service = AssistantService()
        service._client = object()

        service.set_network_options(60, 2)

        self.assertEqual(service.timeout_seconds, 60)
        self.assertEqual(service.max_retries, 2)
        self.assertIsNone(service._client)
        with self.assertRaises(ValueError):
            service.set_network_options(1, 0)

    def test_streams_text_and_collects_complete_tool_calls(self) -> None:
        delta = SimpleNamespace(
            content="Launching app.",
            tool_calls=[
                SimpleNamespace(
                    index=0,
                    id="call-1",
                    function=SimpleNamespace(
                        name="open_app", arguments='{"app_name":"Notepad"}'
                    ),
                )
            ],
        )
        stream = [
            SimpleNamespace(choices=[SimpleNamespace(delta=delta)]),
        ]
        client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **_kwargs: stream,
                )
            )
        )
        service = AssistantService()
        service._client = client
        updates: list[str] = []

        text, calls = service.stream_chat_message([], updates.append)

        self.assertEqual(text, "Launching app.")
        self.assertEqual(updates, ["Launching app."])
        self.assertEqual(
            calls,
            [
                {
                    "id": "call-1",
                    "name": "open_app",
                    "arguments": '{"app_name":"Notepad"}',
                }
            ],
        )

    def test_cancel_closes_active_stream(self) -> None:
        class FakeStream:
            closed = False

            def close(self) -> None:
                self.closed = True

        service = AssistantService()
        stream = FakeStream()
        service._active_stream = stream

        service.cancel_current_request()

        self.assertTrue(stream.closed)

    def test_cancel_during_stream_creation_closes_stream_before_reading(self) -> None:
        class FakeStream:
            closed = False

            def close(self) -> None:
                self.closed = True

        service = AssistantService()
        stream = FakeStream()

        def create_stream(**_kwargs: object) -> FakeStream:
            service.cancel_current_request()
            return stream

        service._client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(create=create_stream),
            )
        )

        with self.assertRaisesRegex(RuntimeError, "Request cancelled"):
            service.stream_chat_message([], lambda _text: None)

        self.assertTrue(stream.closed)


if __name__ == "__main__":
    unittest.main()
