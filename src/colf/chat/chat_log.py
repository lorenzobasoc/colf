"""Registro dei messaggi in JSON Lines (permessi 600), per misurare il router della fase 2."""
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

KEEP = timedelta(days=90)


def _open(path: Path, flags: int):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | flags, 0o600)
    os.fchmod(fd, 0o600)
    return os.fdopen(fd, "a" if flags & os.O_APPEND else "w", encoding="utf-8")


def append(path: Path, record: dict) -> None:
    with _open(Path(path), os.O_APPEND) as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


def prune(path: Path, now: datetime) -> None:
    """Toglie le righe più vecchie di 90 giorni (e quelle illeggibili). Da chiamare all'avvio."""
    path = Path(path)
    if not path.exists():
        return
    keep = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            if now - datetime.fromisoformat(json.loads(line)["ts"]) <= KEEP:
                keep.append(line + "\n")
        except (ValueError, KeyError, TypeError):
            continue
    tmp = path.with_name(path.name + ".tmp")
    with _open(tmp, os.O_TRUNC) as f:
        f.writelines(keep)
    os.replace(tmp, path)
