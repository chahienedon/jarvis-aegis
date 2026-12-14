"""Voice Interface — Speech-to-Text (Whisper) and Text-to-Speech (pyttsx3).

Provides voice input/output for hands-free Aegis interaction.
"""
import io
import logging
import tempfile
from pathlib import Path
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)


class VoiceInterface:
    """Handles speech-to-text and text-to-speech."""

    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir)
        self._whisper_model = None
        self._tts_engine = None

    def stt(self, audio_data: bytes, language: str = "en") -> Dict[str, Any]:
        """Speech-to-Text using Whisper."""
        try:
            import whisper
            if self._whisper_model is None:
                self._whisper_model = whisper.load_model("base")

            # Save audio to temp file
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                f.write(audio_data)
                tmp_path = f.name

            result = self._whisper_model.transcribe(tmp_path, language=language)
            Path(tmp_path).unlink(missing_ok=True)

            return {
                "success": True,
                "text": result.get("text", ""),
                "language": result.get("language", language),
                "segments": len(result.get("segments", [])),
            }
        except ImportError:
            return {"success": False, "error": "Whisper not installed. Run: pip install openai-whisper"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def stt_file(self, file_path: str, language: str = "en") -> Dict[str, Any]:
        """STT from a file path."""
        try:
            audio_data = Path(file_path).read_bytes()
            return self.stt(audio_data, language)
        except Exception as e:
            return {"success": False, "error": str(e)}

    def tts(self, text: str, voice: str = "default", rate: int = 150) -> Dict[str, Any]:
        """Text-to-Speech using pyttsx3."""
        try:
            import pyttsx3
            if self._tts_engine is None:
                self._tts_engine = pyttsx3.init()
            engine = self._tts_engine
            engine.setProperty("rate", rate)

            voices = engine.getProperty("voices")
            if voice != "default" and voices:
                for v in voices:
                    if voice.lower() in v.name.lower():
                        engine.setProperty("voice", v.id)
                        break

            # Save to temp file
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                tmp_path = f.name

            engine.save_to_file(text, tmp_path)
            engine.runAndWait()

            audio_data = Path(tmp_path).read_bytes()
            Path(tmp_path).unlink(missing_ok=True)

            return {
                "success": True,
                "audio": audio_data,
                "format": "wav",
                "length": len(audio_data),
            }
        except ImportError:
            return {"success": False, "error": "pyttsx3 not installed. Run: pip install pyttsx3"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def list_voices(self) -> list:
        """List available TTS voices."""
        try:
            import pyttsx3
            engine = pyttsx3.init()
            voices = engine.getProperty("voices")
            return [{"id": v.id, "name": v.name, "languages": v.languages} for v in voices]
        except Exception:
            return []

    def get_status(self) -> Dict[str, Any]:
        whisper_ok = False
        tts_ok = False
        try:
            import whisper
            whisper_ok = True
        except ImportError:
            pass
        try:
            import pyttsx3
            tts_ok = True
        except ImportError:
            pass
        return {
            "stt_available": whisper_ok,
            "tts_available": tts_ok,
            "whisper_model": "base" if whisper_ok else None,
        }
