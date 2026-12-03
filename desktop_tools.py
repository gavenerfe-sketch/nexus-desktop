from __future__ import annotations

import base64
import ctypes
import datetime
import ipaddress
import io
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import webbrowser
from difflib import get_close_matches
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

import pyautogui
from PIL import ImageGrab

from class_context import get_recent_class_context

pyautogui.FAILSAFE = True

MAX_FOLDER_ENTRIES = 100
MAX_INSTALLED_APP_RESULTS = 100
MAX_SCREEN_IMAGE_DIMENSION = 1600
SAFE_APP_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._()&'+-]{0,79}\Z")
APPOPENER_COMMAND_NAMES = {
    "cls",
    "default",
    "help",
    "log",
    "log -c",
    "ls",
    "mklist",
    "rename -m",
    "update",
    "version",
}
WINDOWS_APPS: dict[str, list[str]] = {
    "edge": ["msedge"],
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "paint": ["mspaint.exe"],
}
ALLOWED_KEYS = {
    "enter", "tab", "esc", "escape", "space", "backspace", "delete",
    "up", "down", "left", "right", "home", "end", "pageup", "pagedown",
    "ctrl", "alt", "shift", "win", "ctrl+c", "ctrl+v", "ctrl+x", "ctrl+a",
    "ctrl+z", "ctrl+y", "ctrl+s", "ctrl+f", "alt+tab",
}


def open_browser_url(url: str) -> dict[str, str]:
    """Open an HTTP(S) URL in Edge when available, otherwise the default browser."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Only complete http:// or https:// URLs can be opened.")

    edge = shutil.which("msedge")
    if edge:
        subprocess.Popen([edge, url], shell=False)
        return {"status": "opened", "url": url, "browser": "Microsoft Edge"}

    if not webbrowser.open(url, new=2):
        raise RuntimeError("Could not open a browser for that URL.")
    return {"status": "opened", "url": url, "browser": "default browser"}


def _appopener_module() -> Any:
    try:
        import AppOpener
    except ImportError as error:
        raise RuntimeError(
            "App discovery requires AppOpener and its installed dependencies."
        ) from error
    return AppOpener


def launch_windows_app(app_name: str) -> dict[str, str]:
    """Launch a supported Windows application without invoking a command shell."""
    normalized_name = app_name.strip().lower()
    command = WINDOWS_APPS.get(normalized_name)
    if command is None:
        allowed = ", ".join(sorted(WINDOWS_APPS))
        raise ValueError(f"Unsupported app. Choose one of: {allowed}.")
    executable = shutil.which(command[0])
    if executable is None and normalized_name == "edge":
        raise RuntimeError("Microsoft Edge was not found on this computer.")
    subprocess.Popen([executable or command[0]], shell=False)
    return {"status": "launched", "app": normalized_name}


def list_installed_apps(query: str = "") -> dict[str, Any]:
    """Return a bounded list of app names discovered by AppOpener."""
    app_names = sorted(str(name) for name in _appopener_module().give_appnames())
    normalized_query = query.strip().casefold()
    matching_names = [
        name for name in app_names if normalized_query in name.casefold()
    ]
    return {
        "apps": matching_names[:MAX_INSTALLED_APP_RESULTS],
        "count": len(matching_names),
        "truncated": len(matching_names) > MAX_INSTALLED_APP_RESULTS,
    }


def _resolve_installed_app_name(app_name: str) -> str:
    requested_name = app_name.strip()
    if not SAFE_APP_NAME.fullmatch(requested_name):
        raise ValueError("Use an app name containing only letters, numbers, spaces, and ._()+-'")
    if (
        requested_name.casefold() in APPOPENER_COMMAND_NAMES
        or "find " in requested_name.casefold()
    ):
        raise ValueError("That name is reserved by AppOpener and cannot be used as an app name.")

    installed_names = {
        str(name).casefold(): str(name)
        for name in _appopener_module().give_appnames()
        if isinstance(name, str)
        and SAFE_APP_NAME.fullmatch(name)
        and name.casefold() not in APPOPENER_COMMAND_NAMES
        and "find " not in name.casefold()
    }
    if not installed_names:
        raise RuntimeError("AppOpener did not discover any supported installed app names.")
    normalized_name = requested_name.casefold()
    if normalized_name in installed_names:
        return installed_names[normalized_name]

    closest = get_close_matches(
        normalized_name, list(installed_names), n=1, cutoff=0.6
    )
    if not closest:
        raise ValueError(f"No installed app closely matches {requested_name!r}.")
    return installed_names[closest[0]]


def open_installed_app(app_name: str) -> dict[str, str]:
    """Open a discovered app by name using AppOpener's closest-name matching."""
    matched_name = _resolve_installed_app_name(app_name)
    _appopener_module().open(matched_name, match_closest=True, output=False)
    return {"status": "launch requested", "app": matched_name}


def close_installed_app(app_name: str) -> dict[str, str]:
    """Request AppOpener to close a discovered app by name."""
    matched_name = _resolve_installed_app_name(app_name)
    _appopener_module().close(matched_name, match_closest=True, output=False)
    return {"status": "close requested", "app": matched_name}


def capture_screen_for_vision() -> dict[str, str]:
    """Capture a screen in memory for an explicitly requested vision analysis."""
    screenshot = ImageGrab.grab()
    screenshot.thumbnail((MAX_SCREEN_IMAGE_DIMENSION, MAX_SCREEN_IMAGE_DIMENSION))
    screenshot = screenshot.convert("RGB")
    image_buffer = io.BytesIO()
    screenshot.save(image_buffer, format="PNG", optimize=True)
    return {
        "image_base64": base64.b64encode(image_buffer.getvalue()).decode("ascii")
    }


def list_visible_windows() -> list[tuple[int, str]]:
    """Return titled visible windows outside the current process."""
    if os.name != "nt":
        raise RuntimeError("Window selection is available only on Windows.")
    try:
        import pywintypes
        import win32gui
        import win32process
    except ImportError as error:
        raise RuntimeError(
            "Windows window selection requires pywin32."
        ) from error

    current_process_id = os.getpid()
    windows: list[tuple[int, str]] = []

    def collect_window(window_handle: int, _parameter: object) -> bool:
        if not win32gui.IsWindowVisible(window_handle):
            return True
        title = win32gui.GetWindowText(window_handle).strip()
        if not title:
            return True
        _, process_id = win32process.GetWindowThreadProcessId(window_handle)
        if process_id != current_process_id:
            windows.append((int(window_handle), title))
        return True

    try:
        win32gui.EnumWindows(collect_window, None)
    except pywintypes.error as error:
        raise RuntimeError("Windows could not enumerate visible app windows.") from error
    return sorted(windows, key=lambda window: window[1].casefold())


def focus_window(window_handle: int, expected_title: str) -> bool:
    """Focus a validated Windows window and confirm that it became active."""
    if os.name != "nt":
        return False
    try:
        import pywintypes
        import win32gui
    except ImportError as error:
        raise RuntimeError(
            "Windows window targeting requires pywin32."
        ) from error

    try:
        if not win32gui.IsWindow(window_handle) or not win32gui.IsWindowVisible(
            window_handle
        ):
            return False
        if win32gui.GetWindowText(window_handle).strip() != expected_title:
            return False
        win32gui.SetForegroundWindow(window_handle)
        return (
            win32gui.GetForegroundWindow() == window_handle
            and win32gui.GetWindowText(window_handle).strip() == expected_title
        )
    except pywintypes.error as error:
        raise RuntimeError("Windows could not focus the approved target window.") from error


def inspect_local_folder(folder_path: str) -> dict[str, Any]:
    """List bounded file metadata for a local folder without opening file contents."""
    requested_path = folder_path.strip()
    if not requested_path:
        raise ValueError("A local folder path is required.")
    resolved_path = os.path.abspath(os.path.expanduser(requested_path))
    if not os.path.isdir(resolved_path):
        raise NotADirectoryError(f"Folder does not exist: {resolved_path}")

    entries: list[dict[str, Any]] = []
    truncated = False
    with os.scandir(resolved_path) as folder_entries:
        for index, entry in enumerate(folder_entries):
            if index >= MAX_FOLDER_ENTRIES:
                truncated = True
                break
            if entry.is_symlink():
                entry_type = "symlink"
            elif entry.is_dir(follow_symlinks=False):
                entry_type = "directory"
            else:
                entry_type = "file"
            item: dict[str, Any] = {"name": entry.name, "type": entry_type}
            if entry_type == "file":
                item["size_bytes"] = entry.stat(follow_symlinks=False).st_size
            entries.append(item)

    return {"path": resolved_path, "entries": entries, "truncated": truncated}


def open_local_folder(folder_path: str) -> dict[str, str]:
    """Open an existing local folder in Windows File Explorer."""
    requested_path = folder_path.strip()
    if not requested_path:
        raise ValueError("A local folder path is required.")
    resolved_path = os.path.abspath(os.path.expanduser(requested_path))
    if not os.path.isdir(resolved_path):
        raise NotADirectoryError(f"Folder does not exist: {resolved_path}")
    explorer = shutil.which("explorer.exe") or "explorer.exe"
    subprocess.Popen([explorer, resolved_path], shell=False)
    return {"status": "opened", "path": resolved_path}


def type_or_press_keys(text: str = "", keys: list[str] | None = None) -> dict[str, Any]:
    """Type text or press a limited set of keys in the currently focused window."""
    if text and len(text) > 2000:
        raise ValueError("Text input is limited to 2,000 characters per request.")
    normalized_keys = [key.strip().lower() for key in (keys or [])]
    invalid_keys = [key for key in normalized_keys if key not in ALLOWED_KEYS]
    if invalid_keys:
        raise ValueError(f"Unsupported key(s): {', '.join(invalid_keys)}.")
    if text:
        pyautogui.write(text, interval=0.01)
    for key in normalized_keys:
        if "+" in key:
            pyautogui.hotkey(*key.split("+"))
        else:
            pyautogui.press("esc" if key == "escape" else key)
    return {
        "status": "completed",
        "typed_characters": len(text),
        "keys_pressed": normalized_keys,
    }


MAX_FILE_READ_BYTES = 1_000_000
MAX_FILE_WRITE_CHARS = 50_000
MAX_WEB_RESPONSE_BYTES = 1_000_000
MAX_TOOL_TEXT_CHARS = 12_000
NETWORK_TIMEOUT_SECONDS = 12
_API_KEY_PATTERN = re.compile(
    r"(?i)\b(?:gsk_[A-Za-z0-9_-]{16,}|sk-(?:proj-)?[A-Za-z0-9_-]{16,})\b"
)


def _redact_api_keys(text: str) -> str:
    return _API_KEY_PATTERN.sub("[API key omitted]", text)


def _resolve_path(path: str) -> Path:
    requested_path = path.strip()
    if not requested_path:
        raise ValueError("A local path is required.")
    return Path(os.path.abspath(os.path.expanduser(requested_path)))


def check_storage(path: str = ".") -> dict[str, Any]:
    """Report total, used, and available disk space for a local path."""
    resolved_path = _resolve_path(path)
    if not resolved_path.exists():
        raise FileNotFoundError(f"Path does not exist: {resolved_path}")
    usage = shutil.disk_usage(resolved_path)
    return {
        "path": str(resolved_path),
        "total_gb": round(usage.total / 1_073_741_824, 2),
        "used_gb": round((usage.total - usage.free) / 1_073_741_824, 2),
        "free_gb": round(usage.free / 1_073_741_824, 2),
    }


def list_files(path: str = ".", max_entries: int = 100) -> dict[str, Any]:
    """List a bounded set of names, types, and sizes in a local directory."""
    if not 1 <= max_entries <= MAX_FOLDER_ENTRIES:
        raise ValueError(f"max_entries must be between 1 and {MAX_FOLDER_ENTRIES}.")
    resolved_path = _resolve_path(path)
    if not resolved_path.is_dir():
        raise NotADirectoryError(f"Folder does not exist: {resolved_path}")

    entries: list[dict[str, Any]] = []
    truncated = False
    with os.scandir(resolved_path) as directory:
        for index, entry in enumerate(directory):
            if index >= max_entries:
                truncated = True
                break
            item: dict[str, Any] = {"name": entry.name}
            if entry.is_symlink():
                item["type"] = "symlink"
            elif entry.is_dir(follow_symlinks=False):
                item["type"] = "directory"
            else:
                item["type"] = "file"
                item["size_bytes"] = entry.stat(follow_symlinks=False).st_size
            entries.append(item)
    return {"path": str(resolved_path), "entries": entries, "truncated": truncated}


def read_file(path: str, max_chars: int = MAX_TOOL_TEXT_CHARS) -> dict[str, Any]:
    """Read a bounded UTF-8 text file; binary and oversized files are rejected."""
    if not 1 <= max_chars <= MAX_TOOL_TEXT_CHARS:
        raise ValueError(f"max_chars must be between 1 and {MAX_TOOL_TEXT_CHARS}.")
    resolved_path = _resolve_path(path)
    if not resolved_path.is_file():
        raise FileNotFoundError(f"File does not exist: {resolved_path}")
    if resolved_path.stat().st_size > MAX_FILE_READ_BYTES:
        raise ValueError("Files larger than 1 MB cannot be read with this tool.")
    text = _redact_api_keys(resolved_path.read_text(encoding="utf-8"))
    return {
        "path": str(resolved_path),
        "content": text[:max_chars],
        "truncated": len(text) > max_chars,
    }


def write_file(path: str, content: str, append: bool = False) -> dict[str, Any]:
    """Write bounded UTF-8 text to an existing parent directory."""
    if len(content) > MAX_FILE_WRITE_CHARS:
        raise ValueError(f"File content is limited to {MAX_FILE_WRITE_CHARS} characters.")
    resolved_path = _resolve_path(path)
    if not resolved_path.parent.is_dir():
        raise NotADirectoryError(f"Parent folder does not exist: {resolved_path.parent}")
    mode = "a" if append else "w"
    with resolved_path.open(mode, encoding="utf-8", newline="") as output_file:
        output_file.write(content)
    return {
        "path": str(resolved_path),
        "characters_written": len(content),
        "append": append,
    }


def get_time() -> dict[str, str]:
    """Return the local time and timezone as ISO-formatted text."""
    now = datetime.datetime.now().astimezone()
    return {"local_time": now.isoformat(timespec="seconds"), "timezone": str(now.tzinfo)}


def _network_failure(error: BaseException) -> bool:
    reason: Any = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, (socket.gaierror, TimeoutError, ConnectionError)):
        return True
    message = str(reason).casefold()
    return any(
        phrase in message
        for phrase in (
            "name or service not known",
            "no such host",
            "name resolution",
            "dns name does not exist",
            "could not resolve",
            "unable to resolve",
            "remote name could not be resolved",
            "network is unreachable",
            "connection timed out",
            "operation timed out",
        )
    )


def _network_error_message(error: BaseException) -> str:
    if _network_failure(error):
        return "Internet is unavailable (DNS or network request failed)."
    return f"Network request failed: {error}"


class _VisibleTextParser:
    def __init__(self) -> None:
        from html.parser import HTMLParser

        class Parser(HTMLParser):
            def __init__(self, owner: _VisibleTextParser) -> None:
                super().__init__(convert_charrefs=True)
                self.owner = owner
                self.skip_depth = 0

            def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
                if tag in {"script", "style", "noscript"}:
                    self.skip_depth += 1

            def handle_endtag(self, tag: str) -> None:
                if tag in {"script", "style", "noscript"} and self.skip_depth:
                    self.skip_depth -= 1

            def handle_data(self, data: str) -> None:
                if not self.skip_depth and data.strip():
                    self.owner.parts.append(data.strip())

        self.parts: list[str] = []
        self.parser = Parser(self)

    def feed(self, text: str) -> str:
        self.parser.feed(text)
        return re.sub(r"\s+", " ", " ".join(self.parts)).strip()[:MAX_TOOL_TEXT_CHARS]


class _SearchResultsParser:
    def __init__(self) -> None:
        from html.parser import HTMLParser

        class Parser(HTMLParser):
            def __init__(self, owner: _SearchResultsParser) -> None:
                super().__init__(convert_charrefs=True)
                self.owner = owner
                self.active_href: str | None = None
                self.active_text: list[str] = []

            def handle_starttag(
                self, tag: str, attrs: list[tuple[str, str | None]]
            ) -> None:
                if tag != "a":
                    return
                values = dict(attrs)
                if "result__a" in (values.get("class") or "").split():
                    self.active_href = values.get("href")
                    self.active_text = []

            def handle_data(self, data: str) -> None:
                if self.active_href and data.strip():
                    self.active_text.append(data.strip())

            def handle_endtag(self, tag: str) -> None:
                if tag == "a" and self.active_href:
                    self.owner.results.append(
                        (" ".join(self.active_text), self.active_href)
                    )
                    self.active_href = None

        self.results: list[tuple[str, str]] = []
        self.parser = Parser(self)

    def feed(self, text: str) -> list[tuple[str, str]]:
        self.parser.feed(text)
        return self.results


def _validated_web_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Only complete HTTP or HTTPS URLs can be fetched.")
    if parsed.username or parsed.password:
        raise ValueError("URLs containing embedded credentials are not allowed.")
    hostname = parsed.hostname.casefold()
    if hostname == "localhost" or hostname.endswith(".localhost"):
        raise ValueError("Localhost URLs cannot be fetched.")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise ValueError("Private and local IP addresses cannot be fetched.")
    return url.strip()


def web_search(query: str) -> dict[str, Any]:
    """Search the public web with DuckDuckGo HTML results."""
    normalized_query = query.strip()
    if not normalized_query:
        raise ValueError("A search query is required.")
    normalized_query = _redact_api_keys(normalized_query)
    url = "https://html.duckduckgo.com/html/?" + urlencode({"q": normalized_query})
    request = Request(url, headers={"User-Agent": "N.E.X.U.S. Desktop Assistant"})
    try:
        with urlopen(request, timeout=NETWORK_TIMEOUT_SECONDS) as response:
            page = response.read(MAX_WEB_RESPONSE_BYTES + 1)
    except (OSError, URLError, TimeoutError) as error:
        raise RuntimeError(_network_error_message(error)) from error
    if len(page) > MAX_WEB_RESPONSE_BYTES:
        raise RuntimeError("The search response exceeded the 1 MB size limit.")
    parser = _SearchResultsParser()
    parser.parser.feed(page.decode("utf-8", errors="replace"))
    results: list[dict[str, str]] = []
    for title, href in parser.results[:5]:
        if not title or not href:
            continue
        result_url = href
        parsed = urlparse(href)
        if "duckduckgo.com" in (parsed.hostname or ""):
            destination = parse_qs(parsed.query).get("uddg")
            if destination:
                result_url = destination[0]
        results.append(
            {
                "title": _redact_api_keys(title),
                "url": _redact_api_keys(result_url),
            }
        )
    return {"query": normalized_query, "results": results}


def fetch_url(url: str) -> dict[str, str]:
    """Fetch a public HTTP(S) page and return a bounded text-only excerpt."""
    safe_url = _validated_web_url(url)
    request = Request(safe_url, headers={"User-Agent": "N.E.X.U.S. Desktop Assistant"})
    try:
        with urlopen(request, timeout=NETWORK_TIMEOUT_SECONDS) as response:
            content_type = response.headers.get_content_type()
            charset = response.headers.get_content_charset() or "utf-8"
            body = response.read(MAX_WEB_RESPONSE_BYTES + 1)
    except (OSError, URLError, TimeoutError) as error:
        raise RuntimeError(_network_error_message(error)) from error
    if len(body) > MAX_WEB_RESPONSE_BYTES:
        raise RuntimeError("The page exceeded the 1 MB response limit.")
    if not (content_type.startswith("text/") or "json" in content_type):
        raise ValueError(f"Cannot read non-text response type: {content_type}.")
    decoded = body.decode(charset, errors="replace")
    if "html" in content_type:
        parser = _VisibleTextParser()
        content = parser.feed(decoded)
    else:
        content = decoded[:MAX_TOOL_TEXT_CHARS]
    return {
        "url": _redact_api_keys(safe_url),
        "content": _redact_api_keys(content),
    }


def run_powershell(command: str) -> dict[str, Any]:
    """Run an explicitly approved PowerShell command with a strict time limit."""
    if os.name != "nt":
        raise RuntimeError("The PowerShell tool is available only on Windows.")
    normalized_command = command.strip()
    if not normalized_command:
        raise ValueError("A PowerShell command is required.")
    if len(normalized_command) > 2000:
        raise ValueError("PowerShell commands are limited to 2,000 characters.")
    executable = shutil.which("powershell.exe")
    if executable is None:
        raise RuntimeError("Windows PowerShell was not found on this computer.")
    try:
        result = subprocess.run(
            [
                executable,
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                normalized_command,
            ],
            capture_output=True,
            check=False,
            text=True,
            timeout=15,
            shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("PowerShell command timed out after 15 seconds.") from error
    except OSError as error:
        raise RuntimeError(f"Could not start PowerShell: {error}") from error

    output = (result.stdout or "").strip()
    error_output = (result.stderr or "").strip()
    combined_output = "\n".join(part for part in (error_output, output) if part)
    if _network_failure(RuntimeError(combined_output)):
        raise RuntimeError(_network_error_message(RuntimeError(combined_output)))
    if result.returncode:
        details = _redact_api_keys(
            error_output or output or f"exit code {result.returncode}"
        )
        raise RuntimeError(f"PowerShell command failed: {details[:MAX_TOOL_TEXT_CHARS]}")
    return {
        "output": _redact_api_keys(output)[:MAX_TOOL_TEXT_CHARS],
        "truncated": len(output) > MAX_TOOL_TEXT_CHARS,
    }


def _psutil_system_status(psutil_module: Any) -> dict[str, Any]:
    memory = psutil_module.virtual_memory()
    battery = psutil_module.sensors_battery()
    processes: list[dict[str, Any]] = []
    for process in psutil_module.process_iter(["pid", "name", "memory_info"]):
        try:
            info = process.info
            memory_info = info.get("memory_info")
            if memory_info is None:
                continue
            processes.append(
                {
                    "pid": info.get("pid"),
                    "name": info.get("name") or "unknown",
                    "memory_mb": round(memory_info.rss / 1_048_576, 1),
                }
            )
        except (psutil_module.Error, OSError, AttributeError):
            continue
    processes.sort(key=lambda item: item["memory_mb"], reverse=True)
    battery_percent = getattr(battery, "percent", None)
    return {
        "cpu_usage_percent": psutil_module.cpu_percent(interval=0.1),
        "ram_used_gb": round(memory.used / 1_073_741_824, 2),
        "ram_total_gb": round(memory.total / 1_073_741_824, 2),
        "battery_percent": round(battery_percent) if battery_percent is not None else None,
        "top_processes": processes[:5],
    }


def _windows_system_status_stdlib() -> dict[str, Any]:
    class FileTime(ctypes.Structure):
        _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_uint32),
            ("memory_load", ctypes.c_uint32),
            ("total_phys", ctypes.c_uint64),
            ("avail_phys", ctypes.c_uint64),
            ("total_page_file", ctypes.c_uint64),
            ("avail_page_file", ctypes.c_uint64),
            ("total_virtual", ctypes.c_uint64),
            ("avail_virtual", ctypes.c_uint64),
            ("avail_extended_virtual", ctypes.c_uint64),
        ]

    class PowerStatus(ctypes.Structure):
        _fields_ = [
            ("ac_line_status", ctypes.c_byte),
            ("battery_flag", ctypes.c_byte),
            ("battery_life_percent", ctypes.c_byte),
            ("reserved", ctypes.c_byte),
            ("battery_life_time", ctypes.c_uint32),
            ("battery_full_life_time", ctypes.c_uint32),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi.dll", use_last_error=True)
    memory = MemoryStatus()
    memory.length = ctypes.sizeof(memory)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
        raise ctypes.WinError(ctypes.get_last_error())

    def read_cpu_times() -> tuple[int, int]:
        idle = FileTime()
        kernel = FileTime()
        user = FileTime()
        if not kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
        ):
            raise ctypes.WinError(ctypes.get_last_error())

        def ticks(value: FileTime) -> int:
            return (value.high << 32) | value.low

        return ticks(idle), ticks(kernel) + ticks(user)

    try:
        idle_start, total_start = read_cpu_times()
        time.sleep(0.1)
        idle_end, total_end = read_cpu_times()
        total_delta = total_end - total_start
        cpu_percent = (
            round(100 * (1 - (idle_end - idle_start) / total_delta), 1)
            if total_delta > 0
            else None
        )
    except OSError:
        cpu_percent = None

    power = PowerStatus()
    has_battery = kernel32.GetSystemPowerStatus(ctypes.byref(power))
    battery_percent = (
        int(power.battery_life_percent)
        if has_battery and 0 <= power.battery_life_percent <= 100
        else None
    )

    class ProcessMemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_uint32),
            ("page_fault_count", ctypes.c_uint32),
            ("peak_working_set_size", ctypes.c_size_t),
            ("working_set_size", ctypes.c_size_t),
            ("quota_peak_paged_pool_usage", ctypes.c_size_t),
            ("quota_paged_pool_usage", ctypes.c_size_t),
            ("quota_peak_non_paged_pool_usage", ctypes.c_size_t),
            ("quota_non_paged_pool_usage", ctypes.c_size_t),
            ("pagefile_usage", ctypes.c_size_t),
            ("peak_pagefile_usage", ctypes.c_size_t),
        ]

    psapi.EnumProcesses.argtypes = [
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    process_ids = (ctypes.c_uint32 * 4096)()
    bytes_returned = ctypes.c_uint32()
    if not psapi.EnumProcesses(
        process_ids, ctypes.sizeof(process_ids), ctypes.byref(bytes_returned)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    process_count = min(
        bytes_returned.value // ctypes.sizeof(ctypes.c_uint32),
        len(process_ids),
    )
    kernel32.OpenProcess.argtypes = [
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_uint32,
    ]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    psapi.GetProcessMemoryInfo.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ProcessMemoryCounters),
        ctypes.c_uint32,
    ]
    processes: list[dict[str, Any]] = []
    for pid in process_ids[:process_count]:
        handle = kernel32.OpenProcess(0x1000 | 0x0010, False, pid)
        if not handle:
            continue
        try:
            counters = ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            if not psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), ctypes.sizeof(counters)
            ):
                continue
            image_name = ctypes.create_unicode_buffer(1024)
            name_length = ctypes.c_uint32(len(image_name))
            if not kernel32.QueryFullProcessImageNameW(
                handle, 0, image_name, ctypes.byref(name_length)
            ):
                process_name = f"PID {pid}"
            else:
                process_name = Path(image_name.value).name or f"PID {pid}"
            processes.append(
                {
                    "pid": int(pid),
                    "name": process_name,
                    "memory_mb": round(
                        counters.working_set_size / 1_048_576, 1
                    ),
                }
            )
        finally:
            kernel32.CloseHandle(handle)
    processes.sort(key=lambda item: item["memory_mb"], reverse=True)
    return {
        "cpu_usage_percent": cpu_percent,
        "ram_used_gb": round(
            (memory.total_phys - memory.avail_phys) / 1_073_741_824, 2
        ),
        "ram_total_gb": round(memory.total_phys / 1_073_741_824, 2),
        "battery_percent": battery_percent,
        "top_processes": processes[:5],
    }


def system_status() -> dict[str, Any]:
    """Report CPU, RAM, battery, and the five most memory-heavy processes."""
    try:
        import psutil
    except ImportError:
        if sys.platform == "win32":
            return _windows_system_status_stdlib()
        raise RuntimeError(
            "psutil is not installed and the standard-library fallback is Windows-only."
        )
    return _psutil_system_status(psutil)
