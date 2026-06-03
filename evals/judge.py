"""A Gemini-backed DeepEval judge, so the eval suite needs only GEMINI_API_KEY
(no OpenAI key). Supports DeepEval's structured-output path via google-genai's
``response_schema``.
"""
from __future__ import annotations

from google import genai
from deepeval.models import DeepEvalBaseLLM


class NullJudge(DeepEvalBaseLLM):
    """A no-op judge for deterministic metrics (e.g. ToolCorrectnessMetric) whose
    ``__init__`` eagerly initialises a model but which never actually calls it.
    Keeps the always-on suite offline and key-free."""

    def __init__(self) -> None:
        super().__init__("null")

    def load_model(self):
        return None

    def get_model_name(self) -> str:
        return "null"

    def generate(self, *args, **kwargs):  # pragma: no cover - never invoked
        raise NotImplementedError("NullJudge does not generate")

    async def a_generate(self, *args, **kwargs):  # pragma: no cover
        raise NotImplementedError("NullJudge does not generate")


class GeminiJudge(DeepEvalBaseLLM):
    def __init__(self, api_key: str, model: str = "gemini-2.5-flash"):
        self._model_name = model
        self._client = genai.Client(api_key=api_key)
        super().__init__(model)

    def load_model(self):
        return self._client

    def get_model_name(self) -> str:
        return f"gemini/{self._model_name}"

    def generate(self, prompt: str, schema=None, **kwargs):
        from google.genai import types

        if schema is not None:
            cfg = types.GenerateContentConfig(
                response_mime_type="application/json", response_schema=schema
            )
            resp = self._client.models.generate_content(
                model=self._model_name, contents=prompt, config=cfg
            )
            parsed = getattr(resp, "parsed", None)
            if parsed is not None:
                return parsed
            return schema.model_validate_json(resp.text)
        resp = self._client.models.generate_content(model=self._model_name, contents=prompt)
        return resp.text

    async def a_generate(self, prompt: str, schema=None, **kwargs):
        return self.generate(prompt, schema=schema, **kwargs)
