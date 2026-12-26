"""Translate LangGraph message chunks and completed tool calls into workbench events."""

import math
import re
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import aclosing
from time import monotonic

from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
from langgraph.graph.state import CompiledStateGraph

from .activity import Activity, Event
from .tool_adapter import evidence_rows, tool_envelope, tool_evidence_source

# 为 MCP 工具登记证据卡片的标题和字段：{工具名: (标题, ((数据路径, 标签, 单位), ...))}。
# 没有登记的工具使用工具名作为标题，字段列表为空。
TOOL_DISPLAY: dict[str, tuple[str, tuple[tuple[str, str, str], ...]]] = {
    "search_knowledge": ("知识库原文", (("query", "检索内容", ""),)),
    "list_documents": ("已入库文档", (("total", "文档总数", "份"),)),
    "list_source_files": ("资料目录", (("total", "文件总数", "份"),)),
    "ingest_documents": ("提交入库", (("submitted", "已提交", "份"), ("rejected", "未接受", "份"))),
    "get_ingest_status": (
        "入库进度",
        (
            ("done", "已完成", "份"),
            ("processing", "处理中", "份"),
            ("failed", "失败", "份"),
        ),
    ),
}

# 返回列表的工具按行展开字段：{工具名: (列表所在的键, ((列名, 标签, 单位), ...))}。
ROW_FIELDS: dict[str, tuple[str, tuple[tuple[str, str, str], ...]]] = {
    "search_knowledge": (
        "passages",
        (
            ("file_name", "文档", ""),
            ("page", "页码", ""),
            ("section", "章节", ""),
            ("text", "原文", ""),
        ),
    ),
    "list_documents": ("documents", (("file_name", "文档", ""), ("chunks", "片段数", "个"))),
    "list_source_files": ("files", (("file_name", "文件", ""),)),
    "ingest_documents": ("files", (("file_name", "文件", ""), ("message", "状态", ""))),
    "get_ingest_status": (
        "files",
        (("file_name", "文件", ""), ("message", "状态", ""), ("chunks", "片段数", "个")),
    ),
}


def evidence_fields(tool: str, data: dict) -> list[dict]:
    paths = list(TOOL_DISPLAY.get(tool, (tool, ()))[1])
    if tool in ROW_FIELDS:
        key, columns = ROW_FIELDS[tool]
        rows = data.get(key)
        if isinstance(rows, list):
            for index in range(len(rows)):
                paths.extend((f"{key}.{index}.{col}", label, unit) for col, label, unit in columns)
    return read_fields(data, paths)


def read_fields(data: dict, paths: Sequence[tuple[str, str, str]]) -> list[dict]:
    fields = []
    for path, label, unit in paths:
        value = data
        for part in path.split("."):
            if isinstance(value, dict):
                value = value.get(part)
            elif isinstance(value, list) and part.isdecimal() and int(part) < len(value):
                value = value[int(part)]
            else:
                value = None
                break
        if type(value) in (str, int) or (isinstance(value, float) and math.isfinite(value)):
            fields.append({"path": path, "label": label, "value": value, "unit": unit})
    return fields


def citations(tool: str, title: str, source: dict, data: dict) -> list[dict]:
    """一次工具结果对应的引用。各行自带编号时每行一条，否则整个结果一条。"""

    def citation(ref: str, fields: list[dict]) -> dict:
        target = {"title": title, "tool": tool, "detail": source["datasource"], "fields": fields}
        return {"ref_id": ref, "kind": "tool", "target": target}

    found = evidence_rows(data)
    if found is None:
        return [citation(source["ref_id"], evidence_fields(tool, data))]
    key, rows = found
    row_key, columns = ROW_FIELDS.get(tool, ("", ()))
    columns = columns if row_key == key else ()
    shared = read_fields(data, TOOL_DISPLAY.get(tool, (tool, ()))[1])
    return [citation(row["ref_id"], read_fields(row, columns) + shared) for row in rows]


def tool_events(message: ToolMessage, call: dict) -> Iterator[Event]:
    name = call["name"]
    ref = message.tool_call_id
    title = TOOL_DISPLAY.get(name, (name, ()))[0]
    envelope = tool_envelope(message)
    source = tool_evidence_source(message, call)
    error = envelope.get("error")
    data = envelope.get("data")
    if source is not None:
        cited = citations(name, title, source, data)
        # *   处理过程里的“查看证据”打开这次结果的第一条引用。
        opened = {**source, "ref_id": cited[0]["ref_id"]}
        yield "tool_result", {"call_id": ref, "summary": title, "source": opened}
        for citation in cited:
            yield "citation", citation
    else:
        error = error if isinstance(error, dict) else {}
        yield (
            "tool_result",
            {
                "call_id": ref,
                "summary": error.get("message") or "未取得可引用的结果。",
                "code": error.get("code") or "TOOL_ERROR",
            },
        )


def _stream_item(item):
    """把父图事件和子图事件收成同一种三元组：命名空间、事件种类、内容。

    打开子图流之后，库会给出（命名空间，种类，内容）。没有命名空间的旧格式则补上一个空命名空间。
    空命名空间表示事件来自父图；非空表示来自某个专职步骤。
    """
    if isinstance(item, tuple) and len(item) == 3 and isinstance(item[0], tuple):
        return item
    mode, event = item
    return (), mode, event


def skill_read(call: dict) -> Activity | None:
    if not isinstance(call, dict) or call.get("name") != "read_file" or not call.get("id"):
        return None
    path = call["args"].get("file_path")
    if isinstance(path, str):
        skill = re.fullmatch(r"/skills/([a-z0-9][a-z0-9-]{0,63})/SKILL\.md", path)
        if skill:
            return Activity(f"skill-{call['id']}", "skill", f"读取技能 {skill[1]}")
    return None


async def graph_events(
    graph: CompiledStateGraph, messages: Sequence, *, parent_checkpoint_id: str | None = None
) -> AsyncIterator[Event]:
    """把一次图运行变成工作台可以展示的事件。

    父图写出的正文会逐段发出。专职步骤内部的正文不发给用户，
    其中的工具结果仍变成引用卡片，同一次调用只记录一条。
    """
    mcp_tool_names = frozenset(
        (graph.config or {}).get("configurable", {}).get("mcp_tool_names", ())
    )
    config = None
    modes = ["messages", "updates", "tasks"]
    if parent_checkpoint_id is not None:
        config = {"configurable": {"checkpoint_id": parent_checkpoint_id}}
        modes.append("checkpoints")

    skill_reads: dict[str, Activity] = {}
    index: Activity | None = None
    pending = {}
    emitted: set[str] = set()
    draft = False
    thinking: Activity | None = None
    thinking_round = 0
    answered = False
    checkpoint_id = None
    inputs = {"messages": list(messages)}
    if "skills_metadata" in graph.channels:
        # Checkpoints retain the prior turn's skill catalogue. Load the current one.
        inputs["skills_metadata"] = None
    async with aclosing(
        graph.astream(
            inputs,
            config,
            stream_mode=modes,
            subgraphs=True,
            durability="sync" if config else None,
        )
    ) as streaming:
        async for item in streaming:
            namespace, mode, event = _stream_item(item)
            # *   专职步骤里的模型正文不展示给用户；它的工具结果仍要变成引用卡片。
            in_subgraph = bool(namespace)
            if mode == "tasks":
                if event["name"] == "tools":
                    calls = event.get("input")
                    if isinstance(calls, list):
                        for call in calls:
                            skill = skill_read(call)
                            if skill:
                                skill_reads[call["id"]] = skill
                                yield skill.event("start")
                    continue
                if event["name"] != "SkillsMiddleware.before_agent":
                    continue
                if "input" in event and event["input"].get("skills_metadata") is None:
                    index = Activity(f"skills-{event['id']}", "skills", "索引可用技能")
                    yield index.event("start")
                elif index is not None and "result" in event:
                    result = event["result"] or {}
                    skills = result.get("skills_metadata", [])
                    names = [skill["name"] for skill in skills]
                    failed = event.get("error") or result.get("skills_load_errors")
                    index.detail = "、".join(names) or ("索引读取失败" if failed else "未发现技能")
                    yield index.event("error" if failed else "end")
                    index = None
                continue
            if mode == "checkpoints":
                if in_subgraph or event["next"]:
                    continue
                checkpoint_id = event["config"]["configurable"]["checkpoint_id"]
                continue
            if mode == "messages":
                if in_subgraph:
                    continue
                chunk, metadata = event
                if metadata.get("langgraph_node") != "model" or not isinstance(
                    chunk, AIMessageChunk
                ):
                    continue
                if chunk.response_metadata.get("reasoning_active") and thinking is None:
                    thinking_round += 1
                    thinking = Activity(f"thinking-{thinking_round}", "thinking", "模型思考")
                    yield thinking.event("start")
                if thinking and (
                    chunk.text
                    or chunk.tool_call_chunks
                    or chunk.response_metadata.get("finish_reason")
                ):
                    yield thinking.event("end")
                    thinking = None
                if chunk.text:
                    draft = draft or bool(chunk.text.strip())
                    yield "token", {"text": chunk.text}
                continue
            for update in event.values():
                if not isinstance(update, dict):
                    continue
                for message in update.get("messages", []):
                    if isinstance(message, AIMessage):
                        if thinking:
                            yield thinking.event("end")
                            thinking = None
                        if message.tool_calls:
                            if draft and not in_subgraph:
                                yield "token_reset", {}
                            for call in message.tool_calls:
                                name, ref = call["name"], call["id"]
                                if name not in mcp_tool_names or not ref or ref in pending:
                                    continue
                                title = TOOL_DISPLAY.get(name, (name, ()))[0]
                                pending[ref] = (call, title, monotonic())
                                yield "step", {"step_id": ref, "name": title, "status": "start"}
                                yield (
                                    "tool_call",
                                    {"call_id": ref, "tool": name, "args": call["args"]},
                                )
                        elif message.response_metadata.get("finish_reason") == "length":
                            if in_subgraph:
                                continue
                            yield (
                                "error",
                                {
                                    "code": "ANSWER_TRUNCATED",
                                    "message": "本次回答达到模型长度上限，正文未完成。",
                                },
                            )
                            return
                        elif message.text.strip():
                            if in_subgraph:
                                continue
                            if not draft:
                                yield "token", {"text": message.text}
                            answered = True
                        draft = False
                    elif isinstance(message, ToolMessage) and message.tool_call_id in skill_reads:
                        activity = skill_reads.pop(message.tool_call_id)
                        yield activity.event("end" if message.status == "success" else "error")
                    elif isinstance(message, ToolMessage) and message.tool_call_id in pending:
                        if message.tool_call_id in emitted:
                            pending.pop(message.tool_call_id, None)
                            continue
                        emitted.add(message.tool_call_id)
                        call, title, started = pending.pop(message.tool_call_id)
                        for name, payload in tool_events(message, call):
                            yield name, payload
                        yield (
                            "step",
                            {
                                "step_id": message.tool_call_id,
                                "name": title,
                                "status": "end",
                                "duration_ms": round((monotonic() - started) * 1000),
                            },
                        )

    if not (answered or draft):
        yield (
            "error",
            {"code": "NO_FINAL_ANSWER", "message": "本次调用已结束，助手未生成文字回答。"},
        )
    elif checkpoint_id is not None:
        yield "checkpoint", {"checkpoint_id": checkpoint_id}
