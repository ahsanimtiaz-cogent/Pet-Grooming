"""``GeminiAgent`` — the explicit MCP ↔ Gemini function-calling loop.

For each user message:
  1. send the running history + the MCP tools (as FunctionDeclarations) to Gemini;
  2. if Gemini returns function calls, dispatch each to the MCP server and feed the
     results back;
  3. repeat until Gemini returns a plain text answer (or we hit the iteration cap).

The MCP server enforces the business rules, so this loop stays simple: it injects
known defaults (discord id / lead id), tracks the lead id/status from tool results,
and fires the host-side follow-up callback when `schedule_followup` succeeds.

(`google-genai` can also accept an MCP session directly with automatic function
calling; we keep the explicit bridge for control and transparency.)
"""
from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Any, Awaitable, Callable

from google.genai import errors as genai_errors
from google.genai import types

log = logging.getLogger("pet_grooming.agent")

# Transient statuses worth retrying with backoff (then falling back to next model).
_RETRY_STATUS = {429, 500, 502, 503, 504}
# Statuses meaning "this model isn't usable here" — skip straight to the next model.
_SKIP_STATUS = {404}

from ..config import Settings
from ..timeutils import now_iso
from .mcp_client import MCPToolClient
from .prompts import system_prompt
from .schema import mcp_tools_to_gemini_tool
from .session import Session

FollowupCallback = Callable[[dict], Awaitable[None] | None]


class GeminiAgent:
    def __init__(
        self,
        client,
        model: str,
        mcp: MCPToolClient,
        settings: Settings,
        brand_name: str = "",
        timezone: str | None = None,
        followup_callback: FollowupCallback | None = None,
        max_iterations: int = 8,
    ):
        self.client = client
        self.model = model
        self.mcp = mcp
        self.settings = settings
        self.brand_name = brand_name
        self.timezone = timezone or settings.default_timezone
        self.followup_callback = followup_callback
        self.max_iterations = max_iterations
        # Models to try in order; once one works we prefer it (avoids hammering an
        # overloaded model on every turn).
        self.models = [model] + [m for m in settings.gemini_fallback_models if m != model]
        self._preferred_model: str | None = None
        self._tool: types.Tool | None = None
        self._tool_params: dict[str, set[str]] = {}

    async def _ensure_tools(self) -> types.Tool:
        if self._tool is None:
            tools = await self.mcp.list_tools()
            self._tool = mcp_tools_to_gemini_tool(tools)
            for t in tools:
                props = (getattr(t, "inputSchema", None) or {}).get("properties") or {}
                self._tool_params[t.name] = set(props.keys())
        return self._tool

    def _config(self, sys_prompt: str, tool: types.Tool) -> types.GenerateContentConfig:
        return types.GenerateContentConfig(
            system_instruction=sys_prompt,
            tools=[tool],
            temperature=0.4,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )

    async def handle(self, session: Session, user_text: str) -> str:
        tool = await self._ensure_tools()
        sys_prompt = system_prompt(
            brand_name=self.brand_name,
            today_iso=now_iso(self.timezone)[:10],
            timezone=self.timezone,
            discord_user_id=session.discord_user_id,
        )
        cfg = self._config(sys_prompt, tool)
        session.add_user(user_text)

        final_text = ""
        for _ in range(self.max_iterations):
            response = await self._generate(session.history, cfg)
            candidate = response.candidates[0] if response.candidates else None
            if candidate is None or candidate.content is None:
                break
            session.add_content(candidate.content)

            parts = candidate.content.parts or []
            calls = [p.function_call for p in parts if getattr(p, "function_call", None)]
            texts = [p.text for p in parts if getattr(p, "text", None)]
            if texts:
                final_text = "\n".join(texts).strip()
            if not calls:
                break

            response_parts = []
            for fc in calls:
                args = dict(fc.args) if fc.args else {}
                self._inject_defaults(fc.name, args, session)
                result = await self.mcp.call_tool(fc.name, args)
                await self._post_process(fc.name, result, session)
                response_parts.append(
                    types.Part.from_function_response(name=fc.name, response=_wrap(result))
                )
            session.add_content(types.Content(role="user", parts=response_parts))

        return final_text or "Sorry, I lost my train of thought — could you say that again?"

    def _model_order(self) -> list[str]:
        order = list(self.models)
        if self._preferred_model and self._preferred_model in order:
            order.remove(self._preferred_model)
            order.insert(0, self._preferred_model)
        return order

    async def _generate(self, contents, cfg, attempts_per_model: int = 3):
        """Call Gemini with backoff; on a transient 429/5xx, retry, then fall back
        to the next configured model. Remembers the model that worked."""
        last_exc: Exception | None = None
        for model in self._model_order():
            delay = 1.0
            for attempt in range(attempts_per_model):
                try:
                    resp = await self.client.aio.models.generate_content(
                        model=model, contents=contents, config=cfg
                    )
                    self._preferred_model = model
                    return resp
                except genai_errors.APIError as exc:
                    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
                    last_exc = exc
                    if code in _SKIP_STATUS:
                        log.warning("Gemini %s on %s (unavailable); trying next model", code, model)
                        break  # don't retry a model that doesn't exist on this key
                    if code not in _RETRY_STATUS:
                        raise  # surface real errors (bad request, auth) immediately
                    if attempt < attempts_per_model - 1:
                        log.warning("Gemini %s on %s, retrying in %.1fs", code, model, delay)
                        await asyncio.sleep(delay)
                        delay = min(delay * 2, 8)
                    else:
                        log.warning("Gemini %s on %s exhausted; trying next model", code, model)
        if last_exc:
            raise last_exc

    # --- helpers -----------------------------------------------------------
    def _inject_defaults(self, name: str, args: dict[str, Any], session: Session) -> None:
        accepted = self._tool_params.get(name, set())
        if "discord_user_id" in accepted and not args.get("discord_user_id"):
            args["discord_user_id"] = session.discord_user_id
        if "lead_id" in accepted and not args.get("lead_id") and session.lead_id:
            args["lead_id"] = session.lead_id

    async def _post_process(self, name: str, result: dict[str, Any], session: Session) -> None:
        if not isinstance(result, dict):
            return
        lead = result.get("lead")
        if isinstance(lead, dict):
            session.lead_id = lead.get("lead_id", session.lead_id)
            session.status = lead.get("status", session.status)
        if name == "start_lead":
            brand = result.get("brand") or {}
            if brand.get("brand_name"):
                self.brand_name = brand["brand_name"]
        if name == "book_appointment" and result.get("ok"):
            session.status = "booked"
        if name == "schedule_followup" and result.get("ok") and self.followup_callback:
            maybe = self.followup_callback(result)
            if inspect.isawaitable(maybe):
                await maybe


def _wrap(result: Any) -> dict[str, Any]:
    return result if isinstance(result, dict) else {"result": result}
