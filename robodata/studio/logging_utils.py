"""Structured logging and secret redaction for RoboData Studio."""

from __future__ import annotations

import logging
import os
import re
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

_INIT_LOCK = threading.Lock()
_ROOT_LOGGER_NAME = "robodata.studio"
_CONFIGURED_LOG_DIR: Path | None = None

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{8,})\b"), "sk-***REDACTED***"),
    (re.compile(r"\b(hf_[A-Za-z0-9]{8,})\b"), "hf_***REDACTED***"),
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-+/=]{8,}"), r"\1***REDACTED***"),
    (
        re.compile(r"""(?i)(["']?(?:api[_-]?key|token|secret|password)["']?\s*[=:]\s*["']?)([^\s,;\"']{6,})"""),
        r"\1***REDACTED***",
    ),
)


def redact_secrets(text: str) -> str:
    """Mask API keys, HF tokens, and bearer credentials before emitting logs."""
    cleaned = str(text)
    for pattern, repl in _SECRET_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


class _RedactingFormatter(logging.Formatter):
    """Formatter that redacts secrets across message, interpolated Exception args, and tracebacks."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets(super().format(record))


def _resolve_log_dir() -> Path:
    explicit = os.getenv("ROBODATA_LOG_DIR", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    home_override = os.getenv("ROBODATA_HOME", "").strip()
    if home_override:
        return Path(home_override).expanduser() / "logs"
    return Path.home() / ".robodata" / "logs"


def configure_studio_logging(log_dir: Path | None = None) -> logging.Logger:
    """Configure rotating file + stderr warning logging for robodata.studio."""
    global _CONFIGURED_LOG_DIR
    target_dir = (log_dir or _resolve_log_dir()).resolve()
    root = logging.getLogger(_ROOT_LOGGER_NAME)

    with _INIT_LOCK:
        if _CONFIGURED_LOG_DIR == target_dir and root.handlers:
            return root
        for h in list(root.handlers):
            root.removeHandler(h)
            try:
                h.close()
            except OSError:
                pass

        root.setLevel(logging.DEBUG)
        root.propagate = False
        fmt = _RedactingFormatter(
            "%(asctime)s %(levelname)-7s [%(name)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

        stream_handler = logging.StreamHandler()
        stream_handler.setLevel(logging.WARNING)
        stream_handler.setFormatter(fmt)
        root.addHandler(stream_handler)

        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                target_dir / "studio.log",
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            file_handler.setLevel(logging.DEBUG)
            file_handler.setFormatter(fmt)
            root.addHandler(file_handler)
        except OSError:
            # Read-only or restricted environments still retain stderr warning handler.
            stream_handler.setLevel(logging.INFO)

        _CONFIGURED_LOG_DIR = target_dir
        return root


def get_studio_logger(module_name: str) -> logging.Logger:
    """Return a child logger under robodata.studio with lazy initialization."""
    if _CONFIGURED_LOG_DIR is None:
        configure_studio_logging()
    if module_name.startswith(_ROOT_LOGGER_NAME):
        return logging.getLogger(module_name)
    short = module_name.rsplit(".", 1)[-1]
    return logging.getLogger(f"{_ROOT_LOGGER_NAME}.{short}")
