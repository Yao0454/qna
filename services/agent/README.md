# 智能体核心

| 模块 | 职责 |
|---|---|
| `server.py` | HTTP 与 SSE 接口 |
| `turn_runner.py`、`interrupt.py` | 每轮请求的持久化、断线重放、停止和模式确认 |
| `router.py` | 意图识别与澄清 |
| `main.py` | 打开 MCP 会话和数据库，恢复历史分支 |
| `assemble.py` | 按模式选择模型、提示词、工具、技能和子代理，组装成图 |
| `subagents.py` | 专职子代理的登记与调用上限 |
| `middleware.py` | 引用校验、重试、缓存、摘要等中间件 |
| `tool_adapter.py` | 把 MCP 工具转换为 LangChain 工具 |
| `events.py`、`activity.py` | 把图的运行过程转换为界面事件 |
| `memory.py`、`store.py`、`check.py` | 长期偏好与会话检查点 |

## 模式

- `default`：日常交流和直接查询。识别到知识库问题时，会询问是否切换到问答模式；前端可开启自动路由。
- `qa`：知识库问答。

提示词在 `prompt/`，技能在 `skills/<模式>/`，采用 [Agent Skills](https://agentskills.io/home) 格式，固定规则在 `memory/AGENTS.md`。

## 接入工具

`QNA_MCP_URL` 里可以写多个 MCP 服务，用逗号分隔，工具名不能重复。任何一个连不上，对话都会报错。它们提供的工具会自动开放给两种模式。工具按下面的结构返回，结果才会成为可点击的引用：

```json
{
  "data": {},
  "source": {"ref_id": "a1b2c3d4", "tool": "<工具名>", "datasource": "<来源名称>"}
}
```

该结构须出现在 MCP 的 `structuredContent` 中。使用 Python SDK 的 FastMCP 时，返回类型要写成 `dict[str, Any]`，只写 `dict` 不会生成结构化结果。`ref_id` 是八位小写十六进制。失败时返回 `{"error": {"code": "", "message": "", "retryable": false}}`。

可选的登记位置：

- `events.py` 的 `TOOL_DISPLAY`、`ROW_FIELDS`：引用卡片的标题和字段。
- `assemble.py` 的 `PARENT_DATA_TOOLS`：限制某个模式可直接调用的工具。
- `subagents.py` 的 `SUBAGENT_DEFINITIONS`：专职子代理。
- 前端 `apps/web/src/display.ts` 的 `TOOL_LABELS`：处理过程中显示的工具名称。
