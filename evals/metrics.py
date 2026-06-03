"""DeepEval metric/test-case builders shared across the 5 cases."""
from __future__ import annotations

from deepeval.metrics import GEval, ToolCorrectnessMetric
from deepeval.test_case import LLMTestCase, LLMTestCaseParams, ToolCall

from .judge import NullJudge


def tool_case(
    input_text: str, output_text: str, called: list[str], expected: list[str]
) -> LLMTestCase:
    return LLMTestCase(
        input=input_text,
        actual_output=output_text,
        tools_called=[ToolCall(name=n) for n in called],
        expected_tools=[ToolCall(name=n) for n in expected],
    )


def tool_correctness(threshold: float = 0.5) -> ToolCorrectnessMetric:
    """Deterministic: were the expected tools actually called? (no LLM judge).

    We still pass a (no-op) model because DeepEval's metric eagerly initialises one
    in ``__init__``; it is never used for this deterministic metric's scoring.
    """
    return ToolCorrectnessMetric(threshold=threshold, model=NullJudge())


def geval(judge, name: str, criteria: str, threshold: float = 0.6) -> GEval:
    return GEval(
        name=name,
        criteria=criteria,
        evaluation_params=[LLMTestCaseParams.INPUT, LLMTestCaseParams.ACTUAL_OUTPUT],
        model=judge,
        threshold=threshold,
    )
