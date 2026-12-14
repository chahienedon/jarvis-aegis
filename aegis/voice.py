from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Optional, Tuple

# Voice / ASR / TTS dependencies are heavy and often missing (faster-whisper,
# piper, sounddevice, numpy). The Aegis core engine never needs them; only the
# `voice-loop` subcommand does. We therefore defer the imports to call time
# so the rest of the project can start on a stock Python install.
try:  # pragma: no cover - exercised when numpy is installed
    import numpy as _np
    _NUMPY_AVAILABLE = True
except Exception:
    _np = None  # type: ignore
    _NUMPY_AVAILABLE = False

try:  # pragma: no cover
    import sounddevice as _sd
    _SOUNDDEVICE_AVAILABLE = True
except Exception:
    _sd = None  # type: ignore
    _SOUNDDEVICE_AVAILABLE = False

try:  # pragma: no cover
    from faster_whisper import WhisperModel as _WhisperModel
    _WHISPER_AVAILABLE = True
except Exception:
    _WhisperModel = None  # type: ignore
    _WHISPER_AVAILABLE = False

try:  # pragma: no cover
    from piper import PiperVoice as _PiperVoice
    _PIPER_AVAILABLE = True
except Exception:
    _PiperVoice = None  # type: ignore
    _PIPER_AVAILABLE = False


def _require_numpy():
    if not _NUMPY_AVAILABLE:
        raise RuntimeError(
            "numpy is required for Aegis voice features. "
            "Install it with `pip install numpy`."
        )
    return _np


def _require_sounddevice():
    if not _SOUNDDEVICE_AVAILABLE:
        raise RuntimeError(
            "sounddevice is required to capture microphone audio. "
            "Install it with `pip install sounddevice`."
        )
    return _sd


def _require_whisper():
    if not _WHISPER_AVAILABLE:
        raise RuntimeError(
            "faster-whisper is required for speech-to-text. "
            "Install it with `pip install faster-whisper`."
        )
    return _WhisperModel


def _require_piper():
    if not _PIPER_AVAILABLE:
        raise RuntimeError(
            "piper-tts is required for speech synthesis. "
            "Install it with `pip install piper-tts`."
        )
    return _PiperVoice


_DEFAULT_MODEL = "tiny"
_DEFAULT_VOICE_MODEL = "en_US-lessac-low"
_DEFAULT_MODEL_DIR = Path(__file__).resolve().parent / ".aegis" / "models"
_DEFAULT_PIPER_DIR = _DEFAULT_MODEL_DIR / "piper"
_DEFAULT_WHISPER_DIR = _DEFAULT_MODEL_DIR / "whisper"


def _ensure_model_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def _ensure_piper_voice(model_name: str = _DEFAULT_VOICE_MODEL, model_dir: Optional[str | os.PathLike[str]] = None) -> Tuple[Path, Path]:
    base_dir = Path(model_dir or _DEFAULT_PIPER_DIR).expanduser().resolve()
    base_dir.mkdir(parents=True, exist_ok=True)
    model_path = base_dir / f"{model_name}.onnx"
    config_path = base_dir / f"{model_name}.onnx.json"
    if model_path.exists() and config_path.exists():
        return model_path, config_path

    model_url = (
        "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/low/"
        f"{model_name}.onnx"
    )
    config_url = (
        "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/low/"
        f"{model_name}.onnx.json"
    )

    import requests

    for url, destination in ((model_url, model_path), (config_url, config_path)):
        if destination.exists():
            continue
        response = requests.get(url, timeout=120)
        response.raise_for_status()
        destination.write_bytes(response.content)
    return model_path, config_path


def transcribe_audio(audio_path: str | os.PathLike[str], model_size: str = _DEFAULT_MODEL, model_dir: Optional[str | os.PathLike[str]] = None) -> str:
    """Transcribe an audio WAV file using faster-whisper."""
    if not Path(audio_path).exists():
        raise FileNotFoundError(audio_path)

    WhisperModel = _require_whisper()
    whisper_dir = _ensure_model_dir(Path(model_dir or _DEFAULT_WHISPER_DIR))
    model = WhisperModel(model_size, device="cpu", compute_type="int8", download_root=str(whisper_dir))
    segments, _ = model.transcribe(str(audio_path), beam_size=1)
    text = " ".join(segment.text.strip() for segment in segments if segment.text and segment.text.strip())
    return text.strip()


def listen_once(output_path: Optional[str | os.PathLike[str]] = None, duration: float = 5.0, sample_rate: int = 16000, channels: int = 1) -> Path:
    """Capture microphone audio and save it as a WAV file."""
    np = _require_numpy()
    sd = _require_sounddevice()
    audio = sd.rec(int(duration * sample_rate), samplerate=sample_rate, channels=channels, dtype="int16")
    sd.wait()
    target = Path(output_path or (Path(tempfile.gettempdir()) / "aegis_input.wav"))
    target.parent.mkdir(parents=True, exist_ok=True)
    write_wav(audio, target, sample_rate=sample_rate, channels=channels)
    return target


def write_wav(audio, output_path: str | os.PathLike[str], sample_rate: int = 16000, channels: int = 1) -> Path:
    np = _require_numpy()
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output), "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(np.asarray(audio).astype(np.int16).tobytes())
    return output


def speak_text(text: str, output_path: Optional[str | os.PathLike[str]] = None, play_audio: bool = False, model_name: str = _DEFAULT_VOICE_MODEL) -> Path:
    """Synthesize speech to a WAV file and optionally play it back."""
    if not text or not text.strip():
        raise ValueError("Text must not be empty")

    PiperVoice = _require_piper()
    model_path, config_path = _ensure_piper_voice(model_name=model_name)
    voice = PiperVoice.load(model_path, config_path=config_path)
    chunks = list(voice.synthesize(text, None))
    if not chunks:
        raise RuntimeError("Piper produced no audio chunks")

    target = Path(output_path or (Path(tempfile.gettempdir()) / "aegis_output.wav"))
    target.parent.mkdir(parents=True, exist_ok=True)

    with wave.open(str(target), "wb") as wav_file:
        wav_file.setnchannels(chunks[0].sample_channels)
        wav_file.setsampwidth(chunks[0].sample_width)
        wav_file.setframerate(chunks[0].sample_rate)
        for chunk in chunks:
            wav_file.writeframes(chunk.audio_int16_bytes)

    if play_audio:
        data, sr = _load_wav(target)
        sd = _require_sounddevice()
        sd.play(data, sr)
        sd.wait()

    return target


def _load_wav(path: str | os.PathLike[str]) -> Tuple["object", int]:
    np = _require_numpy()
    with wave.open(str(path), "rb") as wav_file:
        sample_rate = wav_file.getframerate()
        frames = wav_file.readframes(wav_file.getnframes())
        audio = np.frombuffer(frames, dtype=np.int16)
    return audio, sample_rate
