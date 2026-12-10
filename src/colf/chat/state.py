import json
import logging
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

IDLE_LIMIT = timedelta(minutes=30)
log = logging.getLogger(__name__)


class ChatState:
    """Stato persistente della chat: fuso, sessione LLM e ultima attività. Il tempo arriva sempre da fuori."""

    def __init__(self, path: Path, default_tz: str = "UTC"):
        self._path = Path(path)
        self._default_tz = default_tz

    def _load(self) -> dict:
        if not self._path.exists():
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except ValueError:
            log.warning("file di stato della chat non leggibile, lo ignoro: %s", self._path)
            return {}
        if not isinstance(data, dict):
            log.warning("file di stato della chat non valido, lo ignoro: %s", self._path)
            return {}
        return data

    def _save(self, data: dict) -> None:
        tmp = self._path.with_name(self._path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, self._path)

    @property
    def tz(self) -> ZoneInfo:
        name = self._load().get("tz", self._default_tz)
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            log.warning("fuso salvato non valido (%r), uso %s", name, self._default_tz)
            return ZoneInfo(self._default_tz)

    def set_tz(self, name: str) -> None:
        try:
            ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError) as e:
            raise ValueError(f"fuso orario non valido: {name}") from e
        data = self._load()
        data["tz"] = name
        self._save(data)

    def today(self, now: datetime) -> date:
        return now.astimezone(self.tz).date()

    def session_for(self, provider: str) -> str | None:
        session = self._load().get("session")
        if isinstance(session, dict) and session.get("provider") == provider and isinstance(session.get("id"), str):
            return session["id"]
        return None

    def set_session(self, provider: str, session: str) -> None:
        data = self._load()
        data["session"] = {"provider": provider, "id": session}
        self._save(data)

    def reset(self) -> None:
        data = self._load()
        data.pop("session", None)
        self._save(data)

    def touch(self, now: datetime) -> bool:
        """Registra un'attività. Se sono passati più di 30 minuti dalla precedente, azzera la sessione."""
        data = self._load()
        idle = False
        try:
            last = datetime.fromisoformat(data["last_activity"])
            idle = now - last > IDLE_LIMIT
        except (KeyError, ValueError, TypeError):
            pass  # assente o malformata: trattata come assente
        if idle:
            data.pop("session", None)
        data["last_activity"] = now.isoformat()
        self._save(data)
        return idle
