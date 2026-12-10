"""Central logging: a rotating log file plus the console.

Call configure_logging(cfg) once at start-up. All modules use
logging.getLogger("eia....") and never print().
Log lines never contain passwords or voter personal details: audit text uses
voter IDs / row numbers only, and the login code logs usernames but not passwords.
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from .config import AppConfig

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_configured = False


def configure_logging(cfg: AppConfig, level: int = logging.INFO, console: bool = True) -> None:
    """Install handlers on the 'eia' logger (idempotent)."""
    global _configured
    logger = logging.getLogger("eia")
    if _configured:
        return
    logger.setLevel(level)
    logger.propagate = False
    formatter = logging.Formatter(_FORMAT)
    try:
        cfg.log_dir.mkdir(parents=True, exist_ok=True)
        # 1 MB per file, keep 5 old files -> at most ~6 MB of logs, then the oldest are discarded.
        file_handler = RotatingFileHandler(cfg.log_dir / "eia.log", maxBytes=1_000_000, backupCount=5, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError as exc:  # e.g. read-only folder: keep running, log to console only
        logging.getLogger().warning("Could not open log file in %s: %s", cfg.log_dir, exc)
    if console:
        stream = logging.StreamHandler()
        stream.setFormatter(formatter)
        logger.addHandler(stream)
    _configured = True
