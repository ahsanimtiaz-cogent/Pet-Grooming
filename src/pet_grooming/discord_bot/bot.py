"""The Discord client. Each message (DM, or a mention in a channel) is routed to
the per-user agent session; replies are chunked to Discord's 2000-char limit.

When the agent schedules a follow-up, ``on_followup`` registers a real timer that
DMs the customer at the due time (the host side of the split scheduler).
"""
from __future__ import annotations

import logging

import discord
from google.genai import errors as genai_errors

from ..agent.gemini_agent import GeminiAgent
from ..agent.session import SessionStore
from ..services.followup_service import DiscordFollowupRunner
from ..timeutils import parse_iso

log = logging.getLogger("pet_grooming.bot")

FOLLOWUP_DM = (
    "Hi! 🐾 Just checking back in about grooming for your pet. "
    "Want me to find a time that works for you?"
)


def _chunks(text: str, size: int = 1900):
    for i in range(0, len(text), size):
        yield text[i : i + size]


class GroomingBot(discord.Client):
    def __init__(self, followup_runner: DiscordFollowupRunner):
        intents = discord.Intents.default()
        intents.message_content = True  # required to read message text
        super().__init__(intents=intents)
        self.followup_runner = followup_runner
        self.sessions = SessionStore()
        self.agent: GeminiAgent | None = None

    async def on_ready(self) -> None:
        log.info("Logged in as %s (id=%s)", self.user, getattr(self.user, "id", "?"))
        self.followup_runner.start()

    async def on_message(self, message: discord.Message) -> None:
        if self.agent is None or message.author == self.user or message.author.bot:
            return
        is_dm = message.guild is None
        # In a server, only respond when mentioned; in DMs, always respond.
        if not is_dm and (self.user not in message.mentions):
            return

        content = message.clean_content.strip()
        if not content:
            return
        session = self.sessions.get(str(message.author.id))
        try:
            async with message.channel.typing():
                reply = await self.agent.handle(session, content)
        except genai_errors.APIError as exc:  # model overloaded / transient
            log.warning("Gemini unavailable for user %s: %s", message.author.id, exc)
            reply = ("I'm experiencing high demand right now and couldn't think that through. "
                     "Please send that again in a few seconds 🙏")
        except Exception:  # noqa: BLE001 - never crash the bot on one message
            log.exception("agent failed for user %s", message.author.id)
            reply = "Sorry, something went wrong on my end — could you try that again?"
        for chunk in _chunks(reply):
            await message.channel.send(chunk)

    def on_followup(self, result: dict) -> None:
        """Host-side delivery: schedule the reminder DM at the tool's due time."""
        run_at = parse_iso(result.get("scheduled_at_iso", ""))
        uid = str(result.get("discord_user_id", "") or "")
        if not run_at or not uid:
            return

        async def _send_dm() -> None:
            try:
                user = await self.fetch_user(int(uid))
                await user.send(FOLLOWUP_DM)
            except Exception:  # noqa: BLE001
                log.exception("failed to send follow-up DM to %s", uid)

        self.followup_runner.schedule(run_at, _send_dm)
