"""Entrypoint: spawn the MCP server (stdio), wire the Gemini agent, run the bot.

    python -m pet_grooming.run_bot   (or the `pet-grooming-bot` console script)
"""
from __future__ import annotations

import asyncio
import logging

from google import genai

from .agent.gemini_agent import GeminiAgent
from .agent.mcp_client import MCPToolClient
from .config import load_settings
from .discord_bot.bot import GroomingBot
from .services.followup_service import DiscordFollowupRunner


async def amain() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings().require(
        "discord_token", "gemini_api_key", "google_sheet_id", "google_service_account_file"
    )
    genai_client = genai.Client(api_key=settings.gemini_api_key)

    # The bot owns the MCP server subprocess for its whole lifetime.
    async with MCPToolClient() as mcp:
        brand = await mcp.call_tool("get_brand_info", {})
        brand_name = brand.get("brand_name", "") if isinstance(brand, dict) else ""

        runner = DiscordFollowupRunner()
        bot = GroomingBot(runner)
        bot.agent = GeminiAgent(
            client=genai_client,
            model=settings.gemini_model,
            mcp=mcp,
            settings=settings,
            brand_name=brand_name,
            timezone=settings.default_timezone,
            followup_callback=bot.on_followup,
        )
        await bot.start(settings.discord_token)


def main() -> None:
    asyncio.run(amain())


if __name__ == "__main__":
    main()
