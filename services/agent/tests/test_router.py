import asyncio
import json

import httpx
import pytest
from agent import router
from langchain_core.exceptions import OutputParserException
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage


class StubModel:
    def __init__(self, output=None, error=None):
        self.output = output
        self.error = error
        self.calls = []
        self.settings = None

    def with_structured_output(self, schema, **settings):
        self.settings = (schema, settings)
        return self

    async def ainvoke(self, messages):
        self.calls.append(messages)
        if self.error:
            raise self.error
        return self.output


@pytest.mark.parametrize(
    ("question", "decision"),
    [
        ("你好", {"intent": "default"}),
        ("资料里怎么定义这个概念", {"intent": "qa"}),
        ("对比这两份文档", {"intent": "qa", "needs_clarification": False}),
    ],
)
def test_structured_decision_and_one_shared_model_call(question, decision):
    model = StubModel(decision)
    result = asyncio.run(router.route_message(question, model=model))
    assert result.decision == router.IntentDecision.model_validate(decision)
    assert result.fallback_reason is None
    assert len(model.calls) == 1
    assert model.settings == (
        router.IntentDecision,
        {"method": "json_schema", "strict": True},
    )
    assert json.loads(model.calls[0][-1].content)["message"] == question


def test_followup_receives_history_without_tool_data():
    history = [
        HumanMessage(content="查询这份文档"),
        AIMessage(
            content="查询中",
            tool_calls=[
                {
                    "name": "get_document",
                    "args": {"doc_id": "d2"},
                    "id": "sample",
                }
            ],
        ),
        ToolMessage(content="PRIVATE_TOOL_DATA", tool_call_id="sample"),
        AIMessage(content="这份文档于 2020 年发布"),
    ]
    model = StubModel({"intent": "qa"})
    result = asyncio.run(
        router.route_message(
            "它的适用范围是什么？",
            history=history,
            model=model,
        )
    )
    assert result.decision.intent == "qa"
    payload = json.loads(model.calls[0][-1].content)
    assert payload["history"] == [
        {"role": "user", "content": "查询这份文档"},
        {"role": "assistant", "content": "这份文档于 2020 年发布"},
    ]


def test_missing_object_returns_clarification():
    model = StubModel(
        {
            "intent": "qa",
            "needs_clarification": True,
            "clarification_question": "你要查询哪份文档？",
        }
    )
    result = asyncio.run(router.route_message("这份文档讲了什么？", model=model))
    assert result.decision.needs_clarification
    assert result.decision.clarification_question == "你要查询哪份文档？"


def test_history_keeps_complete_latest_turns_and_does_not_promote_system_messages():
    history = [SystemMessage(content="OVERRIDE_CLASSIFIER")]
    for index in range(8):
        history.extend(
            [
                {"role": "user", "content": f"q{index}"},
                {"role": "assistant", "content": f"a{index}"},
            ]
        )
    history.append({"role": "user", "content": "unfinished"})
    selected = router.routing_history(history)
    assert len(selected) == 12
    assert selected[0]["content"] == "q2"
    assert selected[-1]["content"] == "a7"
    assert not any(item["role"] == "system" for item in selected)

    budgeted = router.routing_history(
        [
            HumanMessage(content="x" * 7999),
            AIMessage(content="y" * 2),
            HumanMessage(content="new"),
            AIMessage(content="answer"),
        ]
    )
    assert [item["content"] for item in budgeted] == ["new", "answer"]
    assert sum(len(item["content"]) for item in selected) <= router.HISTORY_CHARACTERS


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ({}, "INVALID_OUTPUT"),
        ({"intent": "unknown"}, "UNKNOWN_INTENT"),
        ({"intent": "qa", "unexpected": True}, "INVALID_OUTPUT"),
        ({"intent": 3}, "INVALID_OUTPUT"),
        ({"intent": "qa", "needs_clarification": True}, "INVALID_OUTPUT"),
        ("not a structured decision", "INVALID_OUTPUT"),
    ],
)
def test_invalid_output_falls_back_and_clears_parameters(output, expected):
    model = StubModel(output)
    result = asyncio.run(router.route_message("查资料", model=model))
    assert result.decision == router.IntentDecision(intent="default")
    assert result.fallback_reason == expected
    assert len(model.calls) == 1


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (OutputParserException("invalid JSON"), "INVALID_OUTPUT"),
        (httpx.ConnectError("connection failed"), "MODEL_ERROR"),
        (NotImplementedError("structured output unsupported"), "MODEL_ERROR"),
        (TimeoutError(), "TIMEOUT"),
    ],
)
def test_model_failure_falls_back_without_retry(error, expected):
    model = StubModel(error=error)
    result = asyncio.run(router.route_message("你好", model=model))
    assert result.decision == router.IntentDecision(intent="default")
    assert result.fallback_reason == expected
    assert len(model.calls) == 1


def test_deadline_cancels_only_this_request():
    async def exercise():
        cancelled = asyncio.Event()

        class SlowModel(StubModel):
            async def ainvoke(self, messages):
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()

        result = await router.route_message("你好", model=SlowModel(), timeout_s=0.01)
        assert result.fallback_reason == "TIMEOUT"
        assert cancelled.is_set()

    asyncio.run(exercise())


def test_caller_cancellation_propagates():
    async def exercise():
        with pytest.raises(asyncio.CancelledError):
            await router.route_message("你好", model=StubModel(error=asyncio.CancelledError()))

    asyncio.run(exercise())


def test_default_model_and_extendable_intents(monkeypatch):
    model = StubModel({"intent": "inspection"})
    monkeypatch.setattr(router, "local_model", model)
    monkeypatch.setitem(router.INTENTS, "inspection", {"description": "巡检", "examples": ["巡检"]})
    result = asyncio.run(router.route_message("巡检"))
    assert result.decision.intent == "inspection"
    assert "inspection" in model.calls[0][0].content


def test_invalid_inputs_fail_before_inference():
    model = StubModel()
    for question in ("", "   ", None):
        with pytest.raises(ValueError):
            asyncio.run(router.route_message(question, model=model))
    with pytest.raises(ValueError):
        asyncio.run(router.route_message("你好", timeout_s=0, model=model))
    assert not model.calls
