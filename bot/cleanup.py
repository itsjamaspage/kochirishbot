"""Temp folder handling: one folder per request, removed afterwards."""

from __future__ import annotations

import logging
import shutil
import uuid
from pathlib import Path

log = logging.getLogger(__name__)


def wipe_tmp(tmp_dir: Path) -> None:
    """Remove everything inside tmp_dir (called on startup)."""
    tmp_dir.mkdir(parents=True, exist_ok=True)
    for child in tmp_dir.iterdir():
        if child.name == ".gitkeep":
            continue
        remove(child)


def new_workdir(tmp_dir: Path) -> Path:
    path = tmp_dir / uuid.uuid4().hex
    path.mkdir(parents=True, exist_ok=False)
    return path


def remove(path: Path | None) -> None:
    if path is None:
        return
    try:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        log.exception("Failed to remove %s", path)
