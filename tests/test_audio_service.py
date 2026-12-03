import io
import sys
import threading
import tempfile
import types
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from audio_service import (
    LocalSpeechTranscriber,
    WasapiMicrophone,
    audio_segment_to_wav,
    iter_class_audio_segments,
    list_microphone_devices,
)


class FakeAudioStream:
    def __init__(self, channels: int, stop_event: threading.Event | None = None) -> None:
        self.channels = channels
        self.stop_event = stop_event
        self.read_calls = 0
        self.stopped = False
        self.closed = False

    def read(self, frames: int, *, exception_on_overflow: bool) -> bytes:
        self.read_calls += 1
        if self.stop_event is not None and self.read_calls == 1:
            self.stop_event.set()
        return b"\x00" * frames * self.channels * 2

    def stop_stream(self) -> None:
        self.stopped = True

    def close(self) -> None:
        self.closed = True


class FakeAudio:
    def __init__(self, stream: FakeAudioStream) -> None:
        self.stream = stream
        self.terminated = False

    def get_default_wasapi_loopback(self) -> dict[str, int]:
        return {"defaultSampleRate": 2, "maxInputChannels": 1, "index": 4}

    def open(self, **_kwargs: object) -> FakeAudioStream:
        return self.stream

    def terminate(self) -> None:
        self.terminated = True


class FakeDeviceAudio:
    def __init__(self) -> None:
        self.terminated = False

    def get_default_input_device_info(self) -> dict[str, object]:
        return {
            "index": 0,
            "defaultSampleRate": 16000,
            "maxInputChannels": 1,
        }

    def get_device_info_by_index(self, index: int) -> dict[str, object]:
        devices = {
            0: {
                "index": 0,
                "name": "Microphone",
                "defaultSampleRate": 16000,
                "maxInputChannels": 1,
            },
            1: {
                "index": 1,
                "name": "Loopback",
                "defaultSampleRate": 16000,
                "maxInputChannels": 2,
                "isLoopbackDevice": True,
            },
            2: {
                "index": 2,
                "name": "Line in",
                "defaultSampleRate": 48000,
                "maxInputChannels": 2,
            },
        }
        return devices[index]

    def get_device_count(self) -> int:
        return 3

    def get_sample_size(self, _format: int) -> int:
        return 2

    def terminate(self) -> None:
        self.terminated = True


class AudioServiceTests(unittest.TestCase):
    def _pyaudio_module(self, audio: FakeAudio) -> types.ModuleType:
        module = types.ModuleType("pyaudiowpatch")
        module.PyAudio = lambda: audio
        module.paInt16 = 8
        return module

    def test_loopback_stops_reading_in_small_buffers_and_closes_stream_before_yield(self) -> None:
        stop_event = threading.Event()
        stream = FakeAudioStream(channels=1)
        audio = FakeAudio(stream)
        iterator = iter_class_audio_segments(
            stop_event, segment_seconds=1, frames_per_buffer=1
        )

        with patch.dict(sys.modules, {"pyaudiowpatch": self._pyaudio_module(audio)}):
            segment, channels, sample_rate = next(iterator)
            self.assertEqual((channels, sample_rate), (1, 2))
            self.assertEqual(len(segment), 4)
            self.assertTrue(stream.stopped)
            self.assertTrue(stream.closed)
            stop_event.set()
            with self.assertRaises(StopIteration):
                next(iterator)

        self.assertTrue(audio.terminated)

    def test_stop_during_partial_segment_discards_it_and_releases_audio(self) -> None:
        stop_event = threading.Event()
        stream = FakeAudioStream(channels=1, stop_event=stop_event)
        audio = FakeAudio(stream)
        iterator = iter_class_audio_segments(
            stop_event, segment_seconds=2, frames_per_buffer=1
        )

        with patch.dict(sys.modules, {"pyaudiowpatch": self._pyaudio_module(audio)}):
            with self.assertRaises(StopIteration):
                next(iterator)

        self.assertEqual(stream.read_calls, 1)
        self.assertTrue(stream.closed)
        self.assertTrue(audio.terminated)

    def test_audio_segment_is_encoded_as_pcm_wave(self) -> None:
        wav_data = audio_segment_to_wav(b"\x00\x00", channels=1, sample_rate=16000)

        with wave.open(io.BytesIO(wav_data), "rb") as wav_file:
            self.assertEqual(wav_file.getnchannels(), 1)
            self.assertEqual(wav_file.getframerate(), 16000)
            self.assertEqual(wav_file.readframes(1), b"\x00\x00")

    def test_local_speech_model_requires_all_model_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            model_directory = Path(temporary_directory)
            self.assertFalse(
                LocalSpeechTranscriber.model_is_downloaded(model_directory)
            )
            for filename in (
                "config.json",
                "model.bin",
                "tokenizer.json",
                "vocabulary.txt",
            ):
                (model_directory / filename).write_text("model", encoding="utf-8")

            self.assertTrue(
                LocalSpeechTranscriber.model_is_downloaded(model_directory)
            )

    def test_local_transcriber_reuses_cpu_int8_model_and_joins_segments(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            model_directory = Path(temporary_directory)
            for filename in (
                "config.json",
                "model.bin",
                "tokenizer.json",
                "vocabulary.txt",
            ):
                (model_directory / filename).write_text("model", encoding="utf-8")

            model_instance = SimpleNamespace(
                transcribe=lambda wav, **_kwargs: (
                    iter(
                        [
                            SimpleNamespace(text=" First part. "),
                            SimpleNamespace(text="Second part."),
                        ]
                    ),
                    None,
                )
            )
            model_factory = Mock(return_value=model_instance)
            faster_whisper = types.ModuleType("faster_whisper")
            faster_whisper.WhisperModel = model_factory
            transcriber = LocalSpeechTranscriber("base", model_directory)

            with (
                patch.object(
                    LocalSpeechTranscriber, "runtime_available", return_value=True
                ),
                patch.dict(sys.modules, {"faster_whisper": faster_whisper}),
                patch("audio_service.import_module", return_value=faster_whisper),
            ):
                first_result = transcriber.transcribe_wav(b"first wav")
                second_result = transcriber.transcribe_wav(b"second wav")

        self.assertEqual(first_result, "First part. Second part.")
        self.assertEqual(second_result, "First part. Second part.")
        self.assertEqual(model_factory.call_count, 1)
        self.assertEqual(model_factory.call_args.kwargs["device"], "cpu")
        self.assertEqual(model_factory.call_args.kwargs["compute_type"], "int8")

    def test_local_model_download_uses_configured_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            model_directory = Path(temporary_directory) / "whisper-base"
            download = Mock(return_value=str(model_directory))
            modules = {
                "faster_whisper.utils": SimpleNamespace(download_model=download),
                "huggingface_hub.errors": SimpleNamespace(HTTPError=OSError),
            }
            transcriber = LocalSpeechTranscriber("base", model_directory)

            with (
                patch.object(
                    LocalSpeechTranscriber, "runtime_available", return_value=True
                ),
                patch(
                    "audio_service.import_module",
                    side_effect=lambda module_name: modules[module_name],
                ),
            ):
                result = transcriber.download_model()

        self.assertEqual(result, model_directory)
        download.assert_called_once_with(
            "base", output_dir=str(model_directory)
        )

    def test_microphone_selection_and_enumeration_exclude_loopback_devices(self) -> None:
        audio = FakeDeviceAudio()
        module = types.ModuleType("pyaudiowpatch")
        module.PyAudio = lambda: audio
        module.paInt16 = 8

        with patch.dict(sys.modules, {"pyaudiowpatch": module}):
            microphones = list_microphone_devices()
            source = WasapiMicrophone(2)

        self.assertEqual(microphones, [(0, "Microphone"), (2, "Line in")])
        self.assertEqual(source.device_index, 2)
        self.assertEqual(source.SAMPLE_RATE, 48000)
        source.__exit__(None, None, None)
        self.assertTrue(audio.terminated)


if __name__ == "__main__":
    unittest.main()
