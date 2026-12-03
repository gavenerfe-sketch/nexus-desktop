from __future__ import annotations

import importlib.util
import io
import os
import threading
import wave
from collections.abc import Generator
from importlib import import_module
from pathlib import Path
from typing import Any

import speech_recognition as sr

WHISPER_MODEL_OPTIONS = ("tiny", "base", "small")
WHISPER_MODEL_ESTIMATED_SIZES = {
    "tiny": "~78 MB",
    "base": "~148 MB",
    "small": "~486 MB",
}


class WasapiMicrophone(sr.AudioSource):
    """SpeechRecognition audio source backed by the installed WASAPI package."""

    def __init__(self, device_index: int | None = None) -> None:
        import pyaudiowpatch

        self.pyaudio_module = pyaudiowpatch
        self.audio = self.pyaudio_module.PyAudio()
        try:
            device = (
                self.audio.get_default_input_device_info()
                if device_index is None
                else self.audio.get_device_info_by_index(device_index)
            )
            if int(device.get("maxInputChannels", 0)) < 1:
                raise RuntimeError("The selected microphone has no input channels.")
            self.device_index = int(device["index"])
            self.format = self.pyaudio_module.paInt16
            self.SAMPLE_WIDTH = self.audio.get_sample_size(self.format)
            self.SAMPLE_RATE = int(device["defaultSampleRate"])
            self.CHUNK = 1024
            self.stream: Any = None
        except (KeyError, OSError, RuntimeError, TypeError, ValueError):
            self.audio.terminate()
            raise

    def __enter__(self) -> WasapiMicrophone:
        try:
            self.stream = self.audio.open(
                format=self.format,
                channels=1,
                rate=self.SAMPLE_RATE,
                input=True,
                input_device_index=self.device_index,
                frames_per_buffer=self.CHUNK,
            )
        except (OSError, TypeError, ValueError):
            self.audio.terminate()
            raise
        return self

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> None:
        try:
            if self.stream is not None:
                self.stream.close()
        finally:
            self.audio.terminate()


def list_microphone_devices() -> list[tuple[int, str]]:
    """Return available non-loopback microphone devices."""
    import pyaudiowpatch

    audio = pyaudiowpatch.PyAudio()
    try:
        devices: list[tuple[int, str]] = []
        for index in range(audio.get_device_count()):
            device = audio.get_device_info_by_index(index)
            if (
                int(device.get("maxInputChannels", 0)) > 0
                and not device.get("isLoopbackDevice", False)
            ):
                devices.append((int(device["index"]), str(device["name"])))
        return devices
    finally:
        audio.terminate()


def iter_class_audio_segments(
    stop_event: threading.Event,
    *,
    segment_seconds: int = 10,
    frames_per_buffer: int = 1024,
) -> Generator[tuple[bytes, int, int], None, None]:
    """Yield short WASAPI loopback recordings and release the stream on exit."""
    if segment_seconds <= 0 or frames_per_buffer <= 0:
        raise ValueError("Audio segment and buffer sizes must be positive.")

    import pyaudiowpatch as pyaudio

    audio = pyaudio.PyAudio()
    stream: Any = None

    def open_stream(device: dict[str, Any], channels: int, sample_rate: int) -> Any:
        return audio.open(
            format=pyaudio.paInt16,
            channels=channels,
            rate=sample_rate,
            input=True,
            input_device_index=device["index"],
            frames_per_buffer=frames_per_buffer,
        )

    try:
        device = audio.get_default_wasapi_loopback()
        sample_rate = int(device["defaultSampleRate"])
        channels = int(device["maxInputChannels"])
        if sample_rate <= 0 or channels <= 0:
            raise RuntimeError("The default WASAPI loopback device is unavailable.")
        stream = open_stream(device, channels, sample_rate)
        target_frames = sample_rate * segment_seconds
        while not stop_event.is_set():
            frames_captured = 0
            segment = bytearray()
            while frames_captured < target_frames and not stop_event.is_set():
                frames_to_read = min(
                    frames_per_buffer, target_frames - frames_captured
                )
                segment.extend(
                    stream.read(frames_to_read, exception_on_overflow=False)
                )
                frames_captured += frames_to_read

            if stop_event.is_set():
                break

            stream.stop_stream()
            stream.close()
            stream = None
            yield bytes(segment), channels, sample_rate
            if not stop_event.is_set():
                stream = open_stream(device, channels, sample_rate)
    finally:
        try:
            if stream is not None:
                try:
                    stream.stop_stream()
                finally:
                    stream.close()
        finally:
            audio.terminate()


def audio_segment_to_wav(raw_audio: bytes, channels: int, sample_rate: int) -> bytes:
    wav_buffer = io.BytesIO()
    with wave.open(wav_buffer, "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(raw_audio)
    return wav_buffer.getvalue()


class LocalSpeechTranscriber:
    def __init__(self, model_size: str, model_directory: str | Path) -> None:
        self._lock = threading.Lock()
        self._model: Any = None
        self.set_model(model_size, model_directory)

    @staticmethod
    def runtime_available() -> bool:
        return importlib.util.find_spec("faster_whisper") is not None

    @staticmethod
    def model_is_downloaded(model_directory: str | Path) -> bool:
        directory = Path(model_directory)
        return all(
            (directory / filename).is_file()
            for filename in (
                "config.json",
                "model.bin",
                "tokenizer.json",
                "vocabulary.txt",
            )
        )

    def set_model(self, model_size: str, model_directory: str | Path) -> None:
        normalized_size = model_size.strip().casefold()
        if normalized_size not in WHISPER_MODEL_OPTIONS:
            raise ValueError(f"Unsupported Whisper model size: {model_size}")
        with self._lock:
            self.model_size = normalized_size
            self.model_directory = Path(model_directory)
            self._model = None

    def is_ready(self) -> bool:
        return self.runtime_available() and self.model_is_downloaded(
            self.model_directory
        )

    def download_model(self) -> Path:
        if not self.runtime_available():
            raise RuntimeError(
                "Offline speech recognition requires faster-whisper. "
                "Install the project dependencies and restart N.E.X.U.S."
            )
        try:
            download_model = import_module("faster_whisper.utils").download_model
            hub_http_error = import_module(
                "huggingface_hub.errors"
            ).HTTPError
        except (AttributeError, ImportError) as error:
            raise RuntimeError(
                "The offline speech model downloader is unavailable. "
                "Reinstall the project dependencies and restart N.E.X.U.S."
            ) from error

        try:
            self.model_directory.mkdir(parents=True, exist_ok=True)
            downloaded_path = download_model(
                self.model_size,
                output_dir=str(self.model_directory),
            )
        except (
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
            hub_http_error,
        ) as error:
            raise RuntimeError(
                f"Could not download the Whisper {self.model_size} model: {error}"
            ) from error
        self.model_directory = Path(downloaded_path)
        return self.model_directory

    def transcribe_wav(self, wav_data: bytes) -> str:
        if not self.runtime_available():
            raise RuntimeError(
                "Offline speech recognition requires faster-whisper. "
                "Install the project dependencies and restart N.E.X.U.S."
            )
        if not self.model_is_downloaded(self.model_directory):
            raise RuntimeError(
                f"The local Whisper {self.model_size} model is not downloaded. "
                "Download it from N.E.X.U.S. Settings before recording."
            )

        whisper_model = import_module("faster_whisper").WhisperModel

        with self._lock:
            if self._model is None:
                self._model = whisper_model(
                    str(self.model_directory),
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=max(1, min(4, os.cpu_count() or 1)),
                )
            segments, _ = self._model.transcribe(
                io.BytesIO(wav_data),
                beam_size=3,
                vad_filter=True,
                condition_on_previous_text=False,
            )
            return " ".join(
                segment.text.strip() for segment in segments if segment.text.strip()
            ).strip()
