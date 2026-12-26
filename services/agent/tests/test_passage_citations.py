"""检索结果的每个片段各有引用编号，模型、事件流和校验使用同一套编号。"""

from types import SimpleNamespace

from agent.events import tool_events
from agent.middleware import CitationValidationMiddleware
from agent.tool_adapter import convert_result
from langchain_core.messages import AIMessage, ToolMessage
from mcp.types import CallToolResult, TextContent

CALL = {"name": "search_knowledge", "args": {}, "id": "call-1", "type": "tool_call"}


def result(passages):
    envelope = {
        "data": {"query": "补卡费用", "passages": passages},
        "source": {"ref_id": "99999999", "tool": "search_knowledge", "datasource": "知识库"},
    }
    content, artifact = convert_result(
        CallToolResult(content=[TextContent(type="text", text="原始")], structuredContent=envelope)
    )
    return ToolMessage(content, tool_call_id="call-1", artifact=artifact)


PASSAGES = [
    {"ref_id": "aaaa1111", "file_name": "办法.pdf", "page": 14, "section": "六", "text": "20 元"},
    {"ref_id": "bbbb2222", "file_name": "指南.html", "section": "", "text": "原卡作废"},
]


def test_the_model_sees_one_marker_per_passage():
    text = result(PASSAGES).text
    assert '"cite": "[1](#aaaa1111)"' in text and '"cite": "[2](#bbbb2222)"' in text
    assert "99999999" not in text and "ref_id" not in text


def test_every_passage_becomes_its_own_citation():
    events = list(tool_events(result(PASSAGES), CALL))
    assert [name for name, _ in events] == ["tool_result", "citation", "citation"]
    assert events[0][1]["source"]["ref_id"] == "aaaa1111"
    assert [data["ref_id"] for _, data in events[1:]] == ["aaaa1111", "bbbb2222"]
    fields = [
        {field["path"]: field["value"] for field in data["target"]["fields"]}
        for _, data in events[1:]
    ]
    assert fields[0] == {
        "file_name": "办法.pdf",
        "page": 14,
        "section": "六",
        "text": "20 元",
        "query": "补卡费用",
    }
    assert fields[1]["text"] == "原卡作废" and "page" not in fields[1]


def test_an_empty_search_keeps_the_reference_of_the_whole_result():
    message = result([])
    assert "[1](#99999999)" in message.text
    assert [d["ref_id"] for n, d in tool_events(message, CALL) if n == "citation"] == ["99999999"]


def test_validation_accepts_passage_references():
    messages = [AIMessage("", tool_calls=[CALL]), result(PASSAGES)]
    request = SimpleNamespace(state={"messages": messages}, messages=messages)
    refs = CitationValidationMiddleware().valid_references(request)
    assert refs == {"aaaa1111", "bbbb2222"}
