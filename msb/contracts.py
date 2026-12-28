"""Вход из доверенного приложения и границы модулей команды."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Protocol, TypedDict
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
AUTH = {"chat_intern", "mobile"}
ROUTES = {"info", "application", "loan", "profile", "calculation", "sales",
          "negative", "human", "security", "representative", "referral",
          "offtopic", "rejection", "clarification", "identity", "greeting",
          "finance", "tax", "other_bank", "sales_calc"}
TRANSFERS = {"negative", "human", "sales", "sales_calc", "security",
             "representative", "referral"}
PRIVATE = {"application", "loan", "profile", "calculation"}


def now():
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class Turn:
    question: str
    channel: str = "chat_site"
    client_id: str | None = None
    history: tuple[tuple[str, str], ...] = ()
    session_id: str = field(default_factory=lambda: uuid4().hex)
    started: str = field(default_factory=now)
    request_id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self):
        if self.channel not in AUTH | {"chat_site", "contact_center"}:
            raise ValueError("Неизвестный канал")
        if self.channel not in AUTH:
            object.__setattr__(self, "client_id", None)
        if self.client_id is not None and (
            not isinstance(self.client_id, str) or not re.fullmatch(r"C-[0-9]{6}", self.client_id)
        ):
            raise ValueError("Неверный формат ID сессии")
        if not self.question.strip() or not self.session_id or not self.request_id:
            raise ValueError("Нужны реплика, сессия и идентификатор запроса")
        if any(role not in {"assistant", "client"} for role, _ in self.history):
            raise ValueError("Недопустимая роль в истории")

    def messages(self):
        return [{"role": r, "text": t} for r, t in self.history + (("client", self.question),)]


class Passage(TypedDict):
    ref: str
    text: str


class Search(Protocol):
    def search(self, query: str) -> list[Passage]: ...


class Bank(Protocol):
    def read(self, client_id: str, kind: str) -> list[dict]: ...


class Model(Protocol):
    def classify(self, turn: Turn) -> str: ...
    def respond(self, turn: Turn, route: str, docs: list[Passage], facts: list[dict]) -> str: ...


class State(TypedDict, total=False):
    turn: Turn
    route: str
    reason: str
    docs: list[Passage]
    facts: list[dict]
    answer: str
    outcome: str
    ticket: dict
    error: str
    trace: list[str]
