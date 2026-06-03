"""Pytest fixtures.

Two tiers:
  * ``tools`` — fake-backed GroomingTools for the always-on deterministic checks
    (offline, fast, no LLM).
  * ``agent_env`` — a full Gemini-driven agent over fake tools, plus a Gemini judge,
    for the DeepEval checks. Skipped unless ``RUN_LLM_EVALS=1`` and a key is set,
    so the suite stays green offline.
"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from pet_grooming.config import Settings, load_settings
from pet_grooming.mcp_server.tools import GroomingTools
from pet_grooming.services.followup_service import IntentScheduler

from .agent_runner import DirectToolClient
from .fakes import FakeCalendar, FakeSheets


@pytest.fixture
def settings() -> Settings:
    # Brand config (from the fakes) supplies timezone + hours; defaults cover the rest.
    return Settings(default_timezone="Asia/Karachi", followup_delay_hours=24)


@pytest.fixture
def tools(settings: Settings) -> GroomingTools:
    return GroomingTools(FakeSheets(), FakeCalendar(), IntentScheduler(), settings)


def _llm_enabled() -> tuple[bool, str]:
    s = load_settings()
    if os.environ.get("RUN_LLM_EVALS") != "1":
        return False, "set RUN_LLM_EVALS=1 to run the DeepEval/Gemini checks"
    if not s.gemini_api_key:
        return False, "GEMINI_API_KEY not set"
    return True, ""


@pytest.fixture(scope="session")
def agent_env():
    enabled, reason = _llm_enabled()
    if not enabled:
        pytest.skip(reason)

    from google import genai

    from pet_grooming.agent.gemini_agent import GeminiAgent
    from pet_grooming.agent.session import Session

    from .judge import GeminiJudge

    settings = load_settings()
    client = genai.Client(api_key=settings.gemini_api_key)
    judge = GeminiJudge(settings.gemini_api_key, settings.gemini_model)

    def new(discord_user_id: str = "eval-user"):
        sheets, cal, sched = FakeSheets(), FakeCalendar(), IntentScheduler()
        tools = GroomingTools(sheets, cal, sched, settings)
        direct = DirectToolClient(tools)
        agent = GeminiAgent(
            client=client,
            model=settings.gemini_model,
            mcp=direct,
            settings=settings,
            brand_name="Paws & Relax",
        )
        session = Session(discord_user_id=discord_user_id)
        return SimpleNamespace(
            tools=tools, direct=direct, agent=agent, session=session,
            sheets=sheets, cal=cal, sched=sched,
        )

    return SimpleNamespace(judge=judge, new=new, settings=settings)
