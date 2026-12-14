"""Built-in Aegis tool: multimodal file reading & analysis (guarded imports).

This module lets Aegis inspect files of many kinds — plain text, source code,
JSON, CSV, PDF, images, video and audio — and, crucially, report *exactly which
tool is missing* when it cannot read a given type. That "missing tool" signal is
what lets the self-healing engine synthesize a reader on demand
(see :func:`suggest_tool_task`).

Design principles (mirroring :mod:`tools.sys_info` / :mod:`tools.sys_control`):

* **Read-only.** Every function here only *reads* files and gathers metadata;
  nothing mutates the system, so no :mod:`core.safety` gate is required.
* **No hard third-party dependencies.** Each optional backend
  (``pypdf``/``PyPDF2`` for PDF text, ``Pillow`` for images, ``opencv-python``
  for video, ``pytesseract`` for OCR) is imported behind a ``try/except`` and
  exposed via an availability flag. The module always imports; when a backend is
  absent the relevant analyzer degrades gracefully and reports a
  ``missing_tool`` hint instead of raising.
* **Never crash on ordinary input.** :func:`analyze_file` never raises for a
  normal binary/unreadable file — it returns ``readable=False`` with a reason.

Public API:
    * :func:`detect_type`
    * :func:`read_text_file`
    * :func:`extract_pdf_text`
    * :func:`analyze_image`
    * :func:`analyze_video`
    * :func:`analyze_audio`
    * :func:`analyze_file`
    * :func:`read_file`
    * :func:`suggest_tool_task`
    * :func:`bytes_to_human`

Note:
    True *visual* understanding of an image or video frame requires a vision
    model; the analyzers here return structural metadata (and OCR text when
    ``tesseract`` is installed), not semantic scene descriptions.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.file_analyzer")

# --------------------------------------------------------------------------- #
# Optional dependencies — each guarded, each with an availability flag.
# --------------------------------------------------------------------------- #
try:  # PDF text extraction. Prefer modern pypdf, fall back to legacy PyPDF2.
    import pypdf  # type: ignore

    _PDF_BACKEND = "pypdf"
    PYPDF_AVAILABLE = True
except Exception:  # pragma: no cover - guard misbehaving optional backends too
    try:
        import PyPDF2 as pypdf  # type: ignore

        _PDF_BACKEND = "PyPDF2"
        PYPDF_AVAILABLE = True
    except Exception:  # pragma: no cover - guard misbehaving optional backends too
        pypdf = None  # type: ignore[assignment]
        _PDF_BACKEND = None
        PYPDF_AVAILABLE = False

try:  # Image metadata (and, with pytesseract, OCR).
    from PIL import Image  # type: ignore

    try:  # ExifTags is part of Pillow; guard defensively anyway.
        from PIL import ExifTags  # type: ignore

        _EXIF_TAGS = getattr(ExifTags, "TAGS", {})
    except Exception:  # pragma: no cover - very old Pillow
        _EXIF_TAGS = {}
    PIL_AVAILABLE = True
except Exception:  # pragma: no cover - guard misbehaving optional backends too
    Image = None  # type: ignore[assignment]
    _EXIF_TAGS = {}
    PIL_AVAILABLE = False

try:  # Video metadata.
    import cv2  # type: ignore

    CV2_AVAILABLE = True
except Exception:  # pragma: no cover - guard misbehaving optional backends too
    cv2 = None  # type: ignore[assignment]
    CV2_AVAILABLE = False

try:  # Optical character recognition for images.
    import pytesseract  # type: ignore

    PYTESSERACT_AVAILABLE = True
except Exception:  # pragma: no cover - guard misbehaving optional backends too
    pytesseract = None  # type: ignore[assignment]
    PYTESSERACT_AVAILABLE = False


# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #
_BYTE_UNITS = ("B", "KB", "MB", "GB", "TB", "PB", "EB", "ZB", "YB")

#: Extension -> logical type. Checked before any content sniffing.
_CODE_EXTS = {
    ".py", ".pyw", ".js", ".jsx", ".ts", ".tsx", ".java", ".c", ".h", ".cc",
    ".cpp", ".cxx", ".hpp", ".hh", ".cs", ".go", ".rs", ".rb", ".php", ".swift",
    ".kt", ".kts", ".scala", ".sh", ".bash", ".zsh", ".ps1", ".psm1", ".bat",
    ".cmd", ".sql", ".r", ".m", ".mm", ".lua", ".pl", ".pm", ".dart", ".groovy",
    ".html", ".htm", ".xhtml", ".css", ".scss", ".sass", ".less", ".xml", ".svg",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".properties", ".vue",
    ".gradle", ".dockerfile", ".makefile", ".mk", ".cmake", ".vim", ".el",
}
_TEXT_EXTS = {
    ".txt", ".text", ".md", ".markdown", ".rst", ".log", ".rtf", ".tex",
    ".srt", ".vtt", ".nfo", ".me", ".readme",
}
_JSON_EXTS = {".json", ".jsonl", ".ndjson", ".geojson", ".json5"}
_CSV_EXTS = {".csv", ".tsv", ".psv"}
_PDF_EXTS = {".pdf"}
_IMAGE_EXTS = {
    ".png", ".jpg", ".jpeg", ".jpe", ".jfif", ".gif", ".bmp", ".dib", ".tif",
    ".tiff", ".webp", ".ico", ".heic", ".heif", ".ppm", ".pgm", ".pbm",
}
_VIDEO_EXTS = {
    ".mp4", ".m4v", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".mpg",
    ".mpeg", ".mpe", ".3gp", ".ogv", ".ts", ".mts",
}
_AUDIO_EXTS = {
    ".wav", ".wave", ".mp3", ".flac", ".aac", ".ogg", ".oga", ".opus", ".m4a",
    ".wma", ".aiff", ".aif", ".alac",
}
_ARCHIVE_EXTS = {
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".tbz2", ".xz", ".txz", ".7z",
    ".rar", ".jar", ".war", ".whl", ".egg",
}

#: pip-installable package name suggested for each backend gap.
_PIP_HINT = {
    "pypdf": "pip install pypdf",
    "Pillow": "pip install Pillow",
    "opencv-python": "pip install opencv-python",
    "pytesseract": "pip install pytesseract (and the Tesseract OCR binary)",
    "mutagen": "pip install mutagen",
}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def bytes_to_human(num_bytes: float, *, precision: int = 2) -> str:
    """Convert a byte count into a human-readable, base-1024 string.

    Args:
        num_bytes: The number of bytes. Non-numeric input yields ``"0 B"``.
        precision: Decimal places to keep for units above bytes.

    Returns:
        A string such as ``"1.50 GB"`` or ``"512 B"``.

    Examples:
        >>> bytes_to_human(0)
        '0 B'
        >>> bytes_to_human(1536)
        '1.50 KB'
    """
    try:
        value = float(num_bytes)
    except (TypeError, ValueError):
        return "0 B"

    sign = "-" if value < 0 else ""
    value = abs(value)

    unit_index = 0
    while value >= 1024.0 and unit_index < len(_BYTE_UNITS) - 1:
        value /= 1024.0
        unit_index += 1

    if unit_index == 0:
        return f"{sign}{int(value)} {_BYTE_UNITS[unit_index]}"
    return f"{sign}{value:.{precision}f} {_BYTE_UNITS[unit_index]}"


def _read_magic(path: Path, num: int = 32) -> bytes:
    """Return the first *num* bytes of *path* (empty bytes on any error)."""
    try:
        with path.open("rb") as fh:
            return fh.read(num)
    except OSError as exc:  # pragma: no cover - permission/IO edge
        logger.debug("Could not read magic bytes from %s: %s", path, exc)
        return b""


def _sniff_magic_type(magic: bytes) -> Optional[str]:
    """Classify a file from its leading bytes.

    Args:
        magic: The first bytes of a file (see :func:`_read_magic`).

    Returns:
        A logical type string, or ``None`` when nothing matches.
    """
    if not magic:
        return None

    if magic.startswith(b"%PDF"):
        return "pdf"
    if magic.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image"
    if magic.startswith(b"\xff\xd8\xff"):
        return "image"
    if magic.startswith((b"GIF87a", b"GIF89a")):
        return "image"
    if magic.startswith(b"BM"):
        return "image"
    if magic[:4] in (b"II*\x00", b"MM\x00*"):
        return "image"  # TIFF
    if magic.startswith((b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07")):
        return "archive"
    if magic.startswith(b"PK\x03\x04"):
        return "archive"  # zip family (also docx/xlsx/jar/whl)
    if magic.startswith(b"\x1f\x8b"):
        return "archive"  # gzip
    if magic.startswith(b"\xfd7zXZ\x00"):
        return "archive"  # xz
    if magic.startswith(b"fLaC"):
        return "audio"
    if magic.startswith(b"OggS"):
        return "audio"
    if magic.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")):
        return "audio"
    if magic.startswith(b"\x1aE\xdf\xa3"):
        return "video"  # Matroska / WebM
    if magic[4:8] == b"ftyp":
        return "video"  # ISO base media (mp4/mov/m4v/3gp) — audio m4a also uses this
    if magic.startswith(b"RIFF") and len(magic) >= 12:
        fourcc = magic[8:12]
        if fourcc == b"WAVE":
            return "audio"
        if fourcc == b"AVI ":
            return "video"
        if fourcc == b"WEBP":
            return "image"
    return None


def _looks_textual(sample: bytes) -> bool:
    """Heuristically decide whether a byte sample is decodable text.

    A NUL byte is treated as a strong binary signal; otherwise the sample must
    decode as UTF-8 (allowing a trailing multibyte sequence to be cut off).

    Args:
        sample: A chunk read from the start of a file.

    Returns:
        ``True`` if the sample appears to be text.
    """
    if not sample:
        return True  # empty file: treat as (empty) text
    if b"\x00" in sample:
        return False
    try:
        sample.decode("utf-8")
        return True
    except UnicodeDecodeError as exc:
        # A multibyte character split across the sample boundary is fine.
        return exc.start >= len(sample) - 4


def detect_type(path: str) -> str:
    """Classify a file by extension first, then a small magic-byte sniff.

    Args:
        path: Path to the file to classify.

    Returns:
        One of ``"text"``, ``"code"``, ``"json"``, ``"csv"``, ``"pdf"``,
        ``"image"``, ``"video"``, ``"audio"``, ``"archive"``, ``"binary"`` or
        ``"unknown"``. ``"unknown"`` is returned when the path does not exist or
        cannot be read at all; a readable file with no recognizable signature
        resolves to ``"text"`` or ``"binary"`` by content.
    """
    p = Path(path)
    ext = p.suffix.lower()
    # Files like "Dockerfile"/"Makefile" have no suffix but a telling name.
    name = p.name.lower()

    if ext in _PDF_EXTS:
        return "pdf"
    if ext in _JSON_EXTS:
        return "json"
    if ext in _CSV_EXTS:
        return "csv"
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _VIDEO_EXTS:
        return "video"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _ARCHIVE_EXTS:
        return "archive"
    if ext in _CODE_EXTS or name in {"dockerfile", "makefile", "cmakelists.txt"}:
        return "code"
    if ext in _TEXT_EXTS:
        return "text"

    # Unknown/missing extension -> sniff content.
    if not p.exists() or not p.is_file():
        return "unknown"

    magic = _read_magic(p, 32)
    sniffed = _sniff_magic_type(magic)
    if sniffed:
        return sniffed

    # Fall back to a textual vs binary decision on a larger sample.
    try:
        with p.open("rb") as fh:
            sample = fh.read(8192)
    except OSError:
        return "unknown"
    return "text" if _looks_textual(sample) else "binary"


def read_text_file(path: str, max_bytes: int = 2_000_000) -> str:
    """Read a text file as UTF-8 (``errors="replace"``), truncating if huge.

    Args:
        path: Path to the file.
        max_bytes: Maximum number of bytes to read; anything beyond is dropped
            and a truncation note is appended.

    Returns:
        The decoded text. If the file is larger than *max_bytes* a
        ``"... [truncated N bytes]"`` note is appended.

    Raises:
        FileNotFoundError: If *path* does not exist.
        IsADirectoryError: If *path* is a directory.
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"No such file: {p}")
    if p.is_dir():
        raise IsADirectoryError(f"Path is a directory: {p}")

    try:
        total = p.stat().st_size
    except OSError:
        total = -1

    with p.open("rb") as fh:
        raw = fh.read(max(0, max_bytes))
    text = raw.decode("utf-8", errors="replace")

    if total > max_bytes >= 0:
        dropped = total - max_bytes
        text += f"\n... [truncated {dropped} bytes; read {max_bytes} of {total}]"
    return text


def extract_pdf_text(path: str, max_pages: int = 50) -> Dict[str, Any]:
    """Extract text from a PDF using ``pypdf``/``PyPDF2`` when available.

    Args:
        path: Path to the PDF file.
        max_pages: Maximum number of pages to extract text from.

    Returns:
        A dict with keys ``pages`` (int page count, 0 if unknown), ``text``
        (extracted text, possibly empty), ``readable`` (bool) and
        ``missing_tool`` (``"pypdf"`` when no PDF backend is installed, else
        ``None``). On a read/parse error ``readable`` is ``False`` and an
        ``error`` key is added.
    """
    result: Dict[str, Any] = {
        "pages": 0,
        "text": "",
        "readable": False,
        "missing_tool": None,
    }
    if not PYPDF_AVAILABLE or pypdf is None:
        result["missing_tool"] = "pypdf"
        result["error"] = "no PDF backend installed (pypdf or PyPDF2)"
        return result

    p = Path(path)
    if not p.exists():
        result["error"] = f"no such file: {p}"
        return result

    try:
        reader = pypdf.PdfReader(str(p))  # type: ignore[attr-defined]
        pages = list(getattr(reader, "pages", []))
        result["pages"] = len(pages)
        chunks: List[str] = []
        for page in pages[: max(0, max_pages)]:
            try:
                chunks.append(page.extract_text() or "")
            except Exception as exc:  # noqa: BLE001 - per-page best effort
                logger.debug("PDF page extract failed for %s: %s", p, exc)
                chunks.append("")
        result["text"] = "\n".join(chunks).strip()
        result["readable"] = True
    except Exception as exc:  # noqa: BLE001 - surface parse failure, never raise
        logger.warning("extract_pdf_text failed for %s: %s", p, exc)
        result["error"] = str(exc)
    return result


def analyze_image(path: str) -> Dict[str, Any]:
    """Inspect an image's metadata and, when possible, OCR its text.

    Uses :mod:`Pillow` for ``format``/``width``/``height``/``mode``/``exif`` and
    :mod:`pytesseract` (if installed, along with the Tesseract binary) for OCR
    text.

    Note:
        This returns *structural* metadata plus OCR text only. Understanding
        what an image actually depicts requires a vision model and is out of
        scope here.

    Args:
        path: Path to the image file.

    Returns:
        A dict with ``readable`` and, when Pillow is present, ``format``,
        ``width``, ``height``, ``mode`` and (when present) ``exif``. When
        Pillow is absent it sets ``readable=False``, ``missing_tool="Pillow"``
        and reports the on-disk ``size_bytes`` plus a ``magic_hex`` preview.
        OCR text (when available) is placed under ``ocr_text``.
    """
    p = Path(path)
    result: Dict[str, Any] = {"readable": False, "missing_tool": None}

    if not p.exists():
        result["error"] = f"no such file: {p}"
        return result

    if not PIL_AVAILABLE or Image is None:
        magic = _read_magic(p, 16)
        result["missing_tool"] = "Pillow"
        result["error"] = "Pillow not installed; cannot decode image metadata"
        try:
            result["size_bytes"] = p.stat().st_size
        except OSError:
            result["size_bytes"] = None
        result["magic_hex"] = magic.hex()
        return result

    try:
        with Image.open(str(p)) as img:
            result["format"] = img.format
            result["width"], result["height"] = img.size
            result["mode"] = img.mode
            exif = _extract_exif(img)
            if exif:
                result["exif"] = exif
            result["readable"] = True
            ocr = _ocr_image(img)
    except Exception as exc:  # noqa: BLE001 - never raise for a bad image
        logger.warning("analyze_image failed for %s: %s", p, exc)
        result["error"] = str(exc)
        return result

    if ocr is not None:
        result["ocr_text"] = ocr
    elif not PYTESSERACT_AVAILABLE:
        result["ocr_missing_tool"] = "pytesseract"
    return result


def _extract_exif(img: "Image.Image") -> Dict[str, Any]:  # type: ignore[name-defined]
    """Return a small, stringified EXIF mapping for *img* (best effort)."""
    exif: Dict[str, Any] = {}
    try:
        raw = img.getexif()
    except Exception:  # pragma: no cover - format without EXIF support
        return exif
    if not raw:
        return exif
    for tag_id, value in raw.items():
        name = _EXIF_TAGS.get(tag_id, str(tag_id))
        if isinstance(value, bytes):
            value = f"<{len(value)} bytes>"
        else:
            text = str(value)
            value = text if len(text) <= 200 else text[:200] + "..."
        exif[str(name)] = value
    return exif


def _ocr_image(img: "Image.Image") -> Optional[str]:  # type: ignore[name-defined]
    """Return OCR text for *img*, or ``None`` when OCR is unavailable/failed."""
    if not PYTESSERACT_AVAILABLE or pytesseract is None:
        return None
    try:
        return (pytesseract.image_to_string(img) or "").strip()
    except Exception as exc:  # noqa: BLE001 - tesseract binary may be missing
        logger.debug("OCR failed: %s", exc)
        return None


def analyze_video(path: str) -> Dict[str, Any]:
    """Probe a video's dimensions, frame rate and duration.

    Prefers :mod:`cv2` (opencv-python). When OpenCV is absent it falls back to
    an ``ffprobe`` invocation if that binary is on ``PATH``; failing both it
    reports ``missing_tool="opencv-python"``.

    Args:
        path: Path to the video file.

    Returns:
        A dict with ``readable`` and, when successful, ``width``, ``height``,
        ``fps``, ``frame_count`` and ``duration_s`` (plus ``source`` naming the
        backend used). Otherwise ``readable=False`` with ``missing_tool`` and/or
        ``error``.
    """
    p = Path(path)
    result: Dict[str, Any] = {"readable": False, "missing_tool": None}
    if not p.exists():
        result["error"] = f"no such file: {p}"
        return result

    if CV2_AVAILABLE and cv2 is not None:
        cap = None
        try:
            cap = cv2.VideoCapture(str(p))
            if cap.isOpened():
                width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                fps = float(cap.get(cv2.CAP_PROP_FPS)) or 0.0
                frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
                result.update(
                    {
                        "width": width,
                        "height": height,
                        "fps": round(fps, 3),
                        "frame_count": frame_count,
                        "duration_s": round(frame_count / fps, 3) if fps > 0 else None,
                        "readable": True,
                        "source": "opencv-python",
                    }
                )
                return result
            result["error"] = "OpenCV could not open the video"
        except Exception as exc:  # noqa: BLE001 - never raise
            logger.warning("analyze_video (cv2) failed for %s: %s", p, exc)
            result["error"] = str(exc)
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:  # pragma: no cover
                    pass
        return result

    # No OpenCV — try ffprobe if it is on PATH.
    probed = _ffprobe(p)
    if probed is not None:
        return probed

    result["missing_tool"] = "opencv-python"
    result["error"] = "opencv-python not installed and ffprobe not on PATH"
    return result


def _ffprobe(p: Path) -> Optional[Dict[str, Any]]:
    """Probe a media file with ``ffprobe`` (JSON), or ``None`` if unavailable."""
    if not shutil.which("ffprobe"):
        return None
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v", "quiet",
                "-print_format", "json",
                "-show_streams",
                "-show_format",
                str(p),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        data = json.loads(proc.stdout or "{}")
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError) as exc:
        logger.debug("ffprobe failed for %s: %s", p, exc)
        return None

    video_stream = next(
        (s for s in data.get("streams", []) if s.get("codec_type") == "video"),
        None,
    )
    fmt = data.get("format", {})
    result: Dict[str, Any] = {
        "readable": video_stream is not None,
        "missing_tool": None,
        "source": "ffprobe",
    }
    if video_stream is not None:
        result["width"] = video_stream.get("width")
        result["height"] = video_stream.get("height")
        result["fps"] = _parse_fraction(video_stream.get("avg_frame_rate"))
        nb = video_stream.get("nb_frames")
        result["frame_count"] = int(nb) if str(nb or "").isdigit() else None
    duration = fmt.get("duration") or (video_stream or {}).get("duration")
    try:
        result["duration_s"] = round(float(duration), 3) if duration else None
    except (TypeError, ValueError):
        result["duration_s"] = None
    if video_stream is None:
        result["error"] = "ffprobe found no video stream"
    return result


def _parse_fraction(value: Any) -> Optional[float]:
    """Parse an ``"num/den"`` frame-rate string into a float (or ``None``)."""
    if not value or not isinstance(value, str) or "/" not in value:
        try:
            return round(float(value), 3) if value else None
        except (TypeError, ValueError):
            return None
    num, _, den = value.partition("/")
    try:
        d = float(den)
        return round(float(num) / d, 3) if d else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def analyze_audio(path: str) -> Dict[str, Any]:
    """Probe an audio file's properties.

    Uses the stdlib :mod:`wave` module for uncompressed ``.wav`` files (no
    third-party dependency). For compressed formats it tries ``ffprobe`` when
    present, otherwise returns basic on-disk metadata plus a
    ``missing_tool="mutagen"`` hint.

    Args:
        path: Path to the audio file.

    Returns:
        A dict with ``readable`` and, for WAV, ``channels``, ``sample_rate``,
        ``frames``, ``sample_width`` and ``duration_s`` (``source="wave"``).
        Compressed formats yield either an ``ffprobe`` result or
        ``readable=False`` with ``missing_tool`` set.
    """
    p = Path(path)
    result: Dict[str, Any] = {"readable": False, "missing_tool": None}
    if not p.exists():
        result["error"] = f"no such file: {p}"
        return result

    magic = _read_magic(p, 12)
    is_wav = p.suffix.lower() in {".wav", ".wave"} or (
        magic.startswith(b"RIFF") and magic[8:12] == b"WAVE"
    )
    if is_wav:
        try:
            with wave.open(str(p), "rb") as wf:
                channels = wf.getnchannels()
                rate = wf.getframerate()
                frames = wf.getnframes()
                width = wf.getsampwidth()
                result.update(
                    {
                        "channels": channels,
                        "sample_rate": rate,
                        "frames": frames,
                        "sample_width": width,
                        "duration_s": round(frames / rate, 3) if rate else None,
                        "readable": True,
                        "source": "wave",
                    }
                )
                return result
        except (wave.Error, EOFError, OSError) as exc:
            logger.debug("wave probe failed for %s: %s", p, exc)
            result["error"] = f"wave could not parse file: {exc}"
            # Fall through to ffprobe / metadata below.

    probed = _ffprobe(p)
    if probed is not None:
        # ffprobe with no video stream still exposes format duration for audio.
        probed.setdefault("source", "ffprobe")
        probed["readable"] = probed.get("duration_s") is not None
        probed.pop("width", None)
        probed.pop("height", None)
        probed.pop("fps", None)
        probed.pop("frame_count", None)
        if not probed["readable"]:
            probed["missing_tool"] = "mutagen"
            probed["error"] = "ffprobe returned no audio duration"
        return probed

    result["missing_tool"] = "mutagen"
    result.setdefault(
        "error", "no audio backend for compressed formats (wave handles WAV only)"
    )
    try:
        result["size_bytes"] = p.stat().st_size
    except OSError:
        result["size_bytes"] = None
    return result


def _list_archive(p: Path) -> Dict[str, Any]:
    """List entries in a zip/tar archive using the stdlib (best effort)."""
    import tarfile
    import zipfile

    meta: Dict[str, Any] = {"readable": False}
    try:
        if zipfile.is_zipfile(str(p)):
            with zipfile.ZipFile(str(p)) as zf:
                names = zf.namelist()
            meta.update(
                {"archive_format": "zip", "entry_count": len(names),
                 "entries": names[:50], "readable": True}
            )
            return meta
        if tarfile.is_tarfile(str(p)):
            with tarfile.open(str(p)) as tf:
                names = tf.getnames()
            meta.update(
                {"archive_format": "tar", "entry_count": len(names),
                 "entries": names[:50], "readable": True}
            )
            return meta
    except Exception as exc:  # noqa: BLE001 - never raise on a bad archive
        logger.debug("archive listing failed for %s: %s", p, exc)
        meta["error"] = str(exc)
        return meta
    meta["error"] = "unsupported archive format (stdlib handles zip/tar only)"
    return meta


def analyze_file(path: str, *, deep: bool = False) -> Dict[str, Any]:
    """Analyze any file and return a unified, JSON-friendly report.

    This never raises for a normal unreadable/binary file; instead it reports
    ``readable=False`` with a reason. When a type needs a backend that is not
    installed, ``missing_tool`` names the pip package and ``suggestion`` holds a
    natural-language task the Aegis autonomous agent could build a tool from.

    Args:
        path: Path to the file to analyze.
        deep: When ``True``, read fuller text (up to the text-read limit) rather
            than a short preview, and extract more PDF pages.

    Returns:
        A dict with keys: ``path``, ``type``, ``size_bytes``, ``size_human``,
        ``readable``, ``metadata`` and ``summary``; plus ``text`` (for textual
        and PDF types), ``missing_tool`` and ``suggestion`` when applicable, and
        ``error`` when the file cannot be accessed.
    """
    p = Path(path)
    result: Dict[str, Any] = {
        "path": str(p),
        "type": "unknown",
        "size_bytes": None,
        "size_human": None,
        "readable": False,
        "metadata": {},
        "summary": "",
    }

    if not p.exists():
        result["error"] = "file not found"
        result["summary"] = f"No such file: {p}"
        return result
    if p.is_dir():
        result["error"] = "path is a directory"
        result["summary"] = f"Path is a directory, not a file: {p}"
        return result

    try:
        size = p.stat().st_size
    except OSError as exc:
        result["error"] = f"cannot stat file: {exc}"
        result["summary"] = f"Cannot access {p}: {exc}"
        return result

    ftype = detect_type(path)
    result["type"] = ftype
    result["size_bytes"] = size
    result["size_human"] = bytes_to_human(size)

    text_limit = 2_000_000 if deep else 8_000
    pdf_pages = 200 if deep else 50

    if ftype in {"text", "code", "json", "csv"}:
        try:
            text = read_text_file(path, max_bytes=text_limit)
            result["text"] = text
            result["readable"] = True
            result["metadata"] = {
                "encoding": "utf-8",
                "line_count": text.count("\n") + 1 if text else 0,
                "preview_only": (not deep) and size > text_limit,
            }
        except Exception as exc:  # noqa: BLE001 - degrade rather than raise
            result["error"] = str(exc)

    elif ftype == "pdf":
        pdf = extract_pdf_text(path, max_pages=pdf_pages)
        result["readable"] = pdf["readable"]
        result["text"] = pdf["text"]
        result["metadata"] = {"pages": pdf["pages"]}
        if pdf.get("missing_tool"):
            result["missing_tool"] = pdf["missing_tool"]
        if pdf.get("error"):
            result["error"] = pdf["error"]

    elif ftype == "image":
        img = analyze_image(path)
        result["readable"] = img.get("readable", False)
        result["metadata"] = {
            k: v for k, v in img.items()
            if k not in {"readable", "missing_tool", "error", "ocr_text"}
        }
        if img.get("ocr_text"):
            result["text"] = img["ocr_text"]
        if img.get("missing_tool"):
            result["missing_tool"] = img["missing_tool"]
        if img.get("error"):
            result["error"] = img["error"]

    elif ftype == "video":
        vid = analyze_video(path)
        result["readable"] = vid.get("readable", False)
        result["metadata"] = {
            k: v for k, v in vid.items()
            if k not in {"readable", "missing_tool", "error"}
        }
        if vid.get("missing_tool"):
            result["missing_tool"] = vid["missing_tool"]
        if vid.get("error"):
            result["error"] = vid["error"]

    elif ftype == "audio":
        aud = analyze_audio(path)
        result["readable"] = aud.get("readable", False)
        result["metadata"] = {
            k: v for k, v in aud.items()
            if k not in {"readable", "missing_tool", "error"}
        }
        if aud.get("missing_tool"):
            result["missing_tool"] = aud["missing_tool"]
        if aud.get("error"):
            result["error"] = aud["error"]

    elif ftype == "archive":
        arc = _list_archive(p)
        result["readable"] = arc.get("readable", False)
        result["metadata"] = {
            k: v for k, v in arc.items() if k not in {"readable", "error"}
        }
        if arc.get("error"):
            result["error"] = arc["error"]

    else:  # binary / unknown
        magic = _read_magic(p, 16)
        result["metadata"] = {"magic_hex": magic.hex()}
        result["error"] = f"{ftype} content is not directly readable as text"

    result["suggestion"] = _suggest_for(ftype, result.get("missing_tool"))
    if result.get("suggestion") is None:
        result.pop("suggestion", None)
    result["summary"] = _summarize(result)
    return result


def read_file(path: str) -> str:
    """Render :func:`analyze_file` as a human/LLM-friendly string (best effort).

    Args:
        path: Path to the file.

    Returns:
        A readable multi-line string: for textual/PDF files it returns the
        extracted text (with a short header); for other types it returns a
        metadata summary and, when a backend is missing, the suggested tool task.
    """
    info = analyze_file(path, deep=True)
    lines = [
        f"File: {info['path']}",
        f"Type: {info['type']}  |  Size: {info.get('size_human')}  |  "
        f"Readable: {info.get('readable')}",
    ]
    if info.get("error"):
        lines.append(f"Note: {info['error']}")
    if info.get("missing_tool"):
        lines.append(f"Missing tool: {info['missing_tool']} "
                     f"({_PIP_HINT.get(info['missing_tool'], 'pip install ...')})")

    text = info.get("text")
    if text:
        lines.append("-" * 60)
        lines.append(text)
    elif info.get("metadata"):
        lines.append("-" * 60)
        lines.append("Metadata:")
        for key, value in info["metadata"].items():
            lines.append(f"  {key}: {value}")

    if info.get("suggestion"):
        lines.append("-" * 60)
        lines.append(f"Suggested tool to build: {info['suggestion']}")
    return "\n".join(lines)


def suggest_tool_task(path: str) -> Optional[str]:
    """Return a natural-language task to build a reader, or ``None``.

    When :func:`analyze_file` reports a ``missing_tool`` for *path*, this returns
    a one-sentence task description suitable for Aegis's autonomous agent to
    synthesize a tool from (e.g. *"Write a tool that extracts text from a PDF at
    a given path using pypdf and prints it."*). Returns ``None`` when the file is
    already readable with the installed backends.

    Args:
        path: Path to the file.

    Returns:
        A task string, or ``None`` when no tool is missing.
    """
    info = analyze_file(path)
    missing = info.get("missing_tool")
    if not missing:
        return None
    return _suggest_for(info.get("type", "unknown"), missing)


# --------------------------------------------------------------------------- #
# Suggestion / summary rendering
# --------------------------------------------------------------------------- #
def _suggest_for(ftype: str, missing_tool: Optional[str]) -> Optional[str]:
    """Compose a build-a-tool task string for a missing backend, or ``None``."""
    if not missing_tool:
        return None
    hint = _PIP_HINT.get(missing_tool, f"pip install {missing_tool}")
    tasks = {
        "pdf": (
            "Write a tool that extracts text from a PDF at a given path using "
            "pypdf and prints it."
        ),
        "image": (
            "Write a tool that reads image metadata (format, size, mode) using "
            "Pillow, and optionally OCRs the image with pytesseract."
        ),
        "video": (
            "Write a tool that reports a video's width, height, fps and duration "
            "using opencv-python (or ffprobe as a fallback)."
        ),
        "audio": (
            "Write a tool that reports an audio file's channels, sample rate and "
            "duration using mutagen for compressed formats."
        ),
    }
    base = tasks.get(
        ftype,
        f"Write a tool that reads a {ftype} file using the {missing_tool} package.",
    )
    return f"{base} (Install with: {hint})"


def _summarize(result: Dict[str, Any]) -> str:
    """Build a one-line human summary from an :func:`analyze_file` result."""
    ftype = result.get("type", "unknown")
    size = result.get("size_human", "?")
    if result.get("readable"):
        extra = ""
        meta = result.get("metadata", {})
        if ftype == "pdf":
            extra = f", {meta.get('pages', '?')} page(s)"
        elif ftype in {"image"}:
            extra = f", {meta.get('width', '?')}x{meta.get('height', '?')}"
        elif ftype in {"video"}:
            extra = f", {meta.get('width', '?')}x{meta.get('height', '?')}, {meta.get('duration_s', '?')}s"
        elif ftype in {"audio"}:
            extra = f", {meta.get('duration_s', '?')}s"
        elif ftype == "archive":
            extra = f", {meta.get('entry_count', '?')} entries"
        return f"Readable {ftype} file, {size}{extra}."
    if result.get("missing_tool"):
        return (
            f"{ftype.capitalize()} file, {size}: needs '{result['missing_tool']}' "
            f"to read (see suggestion)."
        )
    reason = result.get("error", "not readable as text")
    return f"{ftype.capitalize()} file, {size}: {reason}."


def main() -> None:
    """Print a read-only, side-effect-free demo: analyze this very file."""
    print("file_analyzer backends:")
    print(f"  pypdf/PyPDF2 : {PYPDF_AVAILABLE} ({_PDF_BACKEND})")
    print(f"  Pillow       : {PIL_AVAILABLE}")
    print(f"  opencv-python: {CV2_AVAILABLE}")
    print(f"  pytesseract  : {PYTESSERACT_AVAILABLE}")
    print()
    report = analyze_file(__file__)
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
