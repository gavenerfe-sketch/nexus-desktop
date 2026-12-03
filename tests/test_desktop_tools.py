import base64
import io
import socket
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import URLError

import desktop_tools
from PIL import Image


class DesktopToolsTests(unittest.TestCase):
    def test_browser_tool_rejects_non_http_urls(self) -> None:
        with self.assertRaises(ValueError):
            desktop_tools.open_browser_url("file:///C:/Windows/win.ini")

    def test_folder_listing_reports_truncation_at_configured_limit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            folder = Path(temporary_directory)
            (folder / "one.txt").write_text("one", encoding="utf-8")
            (folder / "two.txt").write_text("two", encoding="utf-8")

            with patch.object(desktop_tools, "MAX_FOLDER_ENTRIES", 1):
                result = desktop_tools.inspect_local_folder(str(folder))

        self.assertEqual(len(result["entries"]), 1)
        self.assertTrue(result["truncated"])

    def test_key_tool_rejects_unsupported_keys_before_desktop_input(self) -> None:
        with patch.object(desktop_tools.pyautogui, "press") as press:
            with self.assertRaises(ValueError):
                desktop_tools.type_or_press_keys(keys=["ctrl+alt+delete"])

        press.assert_not_called()

    def test_screen_capture_returns_in_memory_png_data(self) -> None:
        image = Image.new("RGB", (4, 4), "red")

        with patch.object(desktop_tools.ImageGrab, "grab", return_value=image):
            result = desktop_tools.capture_screen_for_vision()

        image_bytes = base64.b64decode(result["image_base64"])
        self.assertTrue(image_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_visible_window_listing_excludes_nexus_process(self) -> None:
        fake_win32gui = SimpleNamespace(
            IsWindowVisible=lambda _handle: True,
            GetWindowText=lambda handle: {
                42: "Text Editor",
                43: "N.E.X.U.S.",
            }[handle],
            EnumWindows=lambda callback, parameter: (
                callback(42, parameter),
                callback(43, parameter),
            ),
        )
        fake_win32process = SimpleNamespace(
            GetWindowThreadProcessId=lambda handle: (
                1,
                {42: 123, 43: 999}[handle],
            )
        )

        with (
            patch.object(desktop_tools.os, "name", "nt"),
            patch.object(desktop_tools.os, "getpid", return_value=999),
            patch.dict(
                "sys.modules",
                {
                    "pywintypes": SimpleNamespace(error=RuntimeError),
                    "win32gui": fake_win32gui,
                    "win32process": fake_win32process,
                },
            ),
        ):
            windows = desktop_tools.list_visible_windows()

        self.assertEqual(windows, [(42, "Text Editor")])

    def test_focus_window_confirms_the_approved_window_is_active(self) -> None:
        active_window = 0

        def set_foreground_window(handle: int) -> None:
            nonlocal active_window
            active_window = handle

        fake_win32gui = SimpleNamespace(
            IsWindow=lambda _handle: True,
            IsWindowVisible=lambda _handle: True,
            GetWindowText=lambda handle: {42: "Text Editor", 43: "Other App"}[
                handle
            ],
            SetForegroundWindow=set_foreground_window,
            GetForegroundWindow=lambda: active_window,
        )

        with (
            patch.object(desktop_tools.os, "name", "nt"),
            patch.dict(
                "sys.modules",
                {
                    "pywintypes": SimpleNamespace(error=RuntimeError),
                    "win32gui": fake_win32gui,
                },
            ),
        ):
            focused = desktop_tools.focus_window(42, "Text Editor")
            mismatched_title = desktop_tools.focus_window(43, "Unexpected title")

        self.assertTrue(focused)
        self.assertFalse(mismatched_title)

    def test_python_file_tools_are_bounded_and_round_trip_text(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "note.txt"

            written = desktop_tools.write_file(str(path), "safe content")
            read = desktop_tools.read_file(str(path))
            files = desktop_tools.list_files(temporary_directory)
            storage = desktop_tools.check_storage(temporary_directory)

        self.assertEqual(written["characters_written"], len("safe content"))
        self.assertEqual(read["content"], "safe content")
        self.assertEqual(files["entries"][0]["name"], "note.txt")
        self.assertGreater(storage["total_gb"], 0)

    def test_system_status_returns_top_five_processes(self) -> None:
        fake_psutil = SimpleNamespace(
            Error=RuntimeError,
            cpu_percent=lambda interval: 12.5,
            virtual_memory=lambda: SimpleNamespace(
                used=2 * 1_073_741_824, total=8 * 1_073_741_824
            ),
            sensors_battery=lambda: SimpleNamespace(percent=75),
            process_iter=lambda _attrs: [
                SimpleNamespace(
                    info={
                        "pid": pid,
                        "name": f"process-{pid}",
                        "memory_info": SimpleNamespace(rss=pid * 1_048_576),
                    }
                )
                for pid in range(1, 8)
            ],
        )

        with patch.dict("sys.modules", {"psutil": fake_psutil}):
            status = desktop_tools.system_status()

        self.assertEqual(status["cpu_usage_percent"], 12.5)
        self.assertEqual(status["ram_used_gb"], 2)
        self.assertEqual(status["battery_percent"], 75)
        self.assertEqual(len(status["top_processes"]), 5)
        self.assertEqual(status["top_processes"][0]["pid"], 7)

    def test_system_status_uses_windows_stdlib_fallback_without_psutil(self) -> None:
        expected = {"cpu_usage_percent": 1.0, "top_processes": []}
        with (
            patch.dict("sys.modules", {"psutil": None}),
            patch.object(desktop_tools.sys, "platform", "win32"),
            patch.object(
                desktop_tools,
                "_windows_system_status_stdlib",
                return_value=expected,
            ) as fallback,
        ):
            status = desktop_tools.system_status()

        self.assertEqual(status, expected)
        fallback.assert_called_once_with()

    def test_network_tools_report_offline_dns_errors_clearly(self) -> None:
        with patch.object(
            desktop_tools,
            "urlopen",
            side_effect=URLError(socket.gaierror("name resolution failed")),
        ):
            with self.assertRaisesRegex(RuntimeError, "Internet is unavailable"):
                desktop_tools.web_search("weather")

    def test_powershell_reports_dns_failures_as_offline(self) -> None:
        command_result = SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="The remote name could not be resolved.",
        )
        with (
            patch.object(desktop_tools.os, "name", "nt"),
            patch.object(desktop_tools.shutil, "which", return_value="powershell.exe"),
            patch.object(desktop_tools.subprocess, "run", return_value=command_result),
        ):
            with self.assertRaisesRegex(RuntimeError, "Internet is unavailable"):
                desktop_tools.run_powershell("Invoke-WebRequest https://example.test")

    def test_fetch_url_rejects_local_addresses(self) -> None:
        with self.assertRaises(ValueError):
            desktop_tools.fetch_url("http://127.0.0.1/private")

    def test_file_reads_redact_recognized_api_keys(self) -> None:
        secret = "gsk_test00000000000000000000000000000000"
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "settings.txt"
            path.write_text(f"API_KEY={secret}", encoding="utf-8")

            result = desktop_tools.read_file(str(path))

        self.assertNotIn(secret, result["content"])
        self.assertIn("[API key omitted]", result["content"])


if __name__ == "__main__":
    unittest.main()
