"""Per-Discord-user conversation state: chat history plus the lead id/status so
a conversation can be resumed across messages."""
from __future__ import annotations

from dataclasses import dataclass, field

from google.genai import types


@dataclass
class Session:
    discord_user_id: str
    history: list = field(default_factory=list)  # list[types.Content]
    lead_id: str | None = None
    status: str = "initiated"

    def add_user(self, text: str) -> None:
        self.history.append(types.Content(role="user", parts=[types.Part.from_text(text=text)]))

    def add_content(self, content) -> None:
        self.history.append(content)


class SessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}

    def get(self, discord_user_id: str) -> Session:
        key = str(discord_user_id)
        if key not in self._sessions:
            self._sessions[key] = Session(discord_user_id=key)
        return self._sessions[key]

    def reset(self, discord_user_id: str) -> None:
        self._sessions.pop(str(discord_user_id), None)
