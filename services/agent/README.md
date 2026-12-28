# 智能体核心

| 模块 | 职责 |
|---|---|
| `server.py` | HTTP 与 SSE 接口 |
| `turn_runner.py` | 每轮请求的持久化、断线重放和停止 |
| `safety.py` | 安全路由：检索和生成之前判断意图，涉及伤害和求助时直接返回固定话术 |
| `voice.py` | 语音和文字对话各自的回答要求，只在调用模型时附加 |
| `titles.py` | 概括对话标题，显示在边栏 |
| `scope.py` | 服务范围：每轮先查知识库，或说明为什么不用查 |
| `main.py` | 打开 MCP 会话和数据库，恢复历史分支 |
| `assemble.py` | 把模型、提示词、工具、技能和子代理组装成图 |
| `subagents.py` | 专职子代理的登记与调用上限 |
| `middleware.py` | 引用校验、重试、缓存、摘要等中间件 |
| `tool_adapter.py` | 把 MCP 工具转换为 LangChain 工具 |
| `events.py`、`activity.py` | 把图的运行过程转换为界面事件 |
| `citation_fix.py` | 改正模型抄错的引用编号 |
| `memory.py`、`store.py`、`check.py` | 长期偏好与会话检查点 |

## 服务范围

以校园助手的身份回答知识库里的校园问题。每轮第一步强制调用工具：要么查询知识库，要么调用 `reply_without_lookup` 说明原因（寒暄、情绪化内容、改写、回顾对话上一条回答、需要澄清、超出范围），再按它返回的提示回复。介绍自己能帮什么时，主题取自实际入库的文档。校园问题查不到时说明暂未收录，建议换个说法或联系对应部门，不用外部知识补充。

每次提问先经过 `safety.py`：用同一个模型（关闭思考）分成 `HARM_OTHERS`、`SELF_HARM`、`SEEKING_HELP`、`NORMAL` 四类。前三类不检索也不调用主模型，由后端直接返回 `REPLIES` 里的固定话术，并写入会话历史。分类出错、超时或结果无法识别时按 `NORMAL` 继续。

范围和语气写在 `prompt/assistant.md` 和 `scope.py`，两处要一起改。技能在 `skills/`，采用 [Agent Skills](https://agentskills.io/home) 格式，固定规则在 `memory/AGENTS.md`。

## 接入工具

`QNA_MCP_URL` 里可以写多个 MCP 服务，用逗号分隔，工具名不能重复。任何一个连不上，对话都会报错。它们提供的工具会自动开放给智能体。工具按下面的结构返回，结果才会成为可点击的引用：

```json
{
  "data": {},
  "source": {"ref_id": "a1b2c3d4", "tool": "<工具名>", "datasource": "<来源名称>"}
}
```

该结构须出现在 MCP 的 `structuredContent` 中。使用 Python SDK 的 FastMCP 时，返回类型要写成 `dict[str, Any]`，只写 `dict` 不会生成结构化结果。`ref_id` 是八位小写十六进制。

`data` 里的列表如果每行都带有自己的 `ref_id`（例如 `search_knowledge` 的 `passages`），每行会单独成为一条引用，`source.ref_id` 不再展示。失败时返回 `{"error": {"code": "", "message": "", "retryable": false}}`。

可选的登记位置：

- `events.py` 的 `TOOL_DISPLAY`、`ROW_FIELDS`：引用卡片的标题和字段。
- `assemble.py` 的 `PARENT_DATA_TOOLS`：限制智能体可直接调用的工具。
- `subagents.py` 的 `SUBAGENT_DEFINITIONS`：专职子代理。
- 前端 `apps/web/src/display.ts` 的 `TOOL_LABELS`：处理过程中显示的工具名称。
