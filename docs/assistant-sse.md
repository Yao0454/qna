# 工作台与智能体接口

网页请求同源路径，桌面端通过原生 HTTP 请求本机回环地址，两者使用同一组接口。

## 发送对话

`POST /api/assistant` 接收 JSON：

```json
{"run_id":"<32 位十六进制>","thread_id":"<32 位十六进制>","mode":"default","auto_route":false,"messages":[{"role":"user","content":"知识库里有哪些资料？"}]}
```

- `run_id` 标识一轮请求，重复提交同一请求会重放已有事件。省略时只能使用默认模式，且不支持重放。
- `mode` 为 `default` 或 `qa`。`auto_route` 为 `true` 时直接采用识别出的模式，不再询问。`retry_mode` 用于重试时沿用上一次的执行模式。
- 续聊提交同一个 `thread_id`、上一次成功回复的 `checkpoint_id`，以及仅包含本轮提问的 `messages`。
- 没有 `checkpoint_id` 时，`messages` 可包含最多六轮已完成的问答和本轮提问。单条最多 4000 个字符，历史合计最多 8000 个字符。
- 可额外传 `image: {name, data_url}`，支持 10 MiB 以内的 PNG、JPEG 和 WebP。

响应为 `text/event-stream`，每个事件有类型和 JSON `data`，同一条流共用 `trace_id`。

| 事件 | 含义 |
|---|---|
| `message_start` | 一轮开始。带图片时包含 `image_input`，值为 `text_only` 或 `vision`。重放时客户端先清空本轮内容。 |
| `route_offer` | 建议切换到 `mode`，在 `deadline` 之前等待用户选择。 |
| `mode_selected` | 本轮实际执行的模式。 |
| `activity` | MCP 连接、技能读取或思考阶段的 `start`、`end`、`error`，以 `id` 配对。 |
| `step` | 工具的开始、结束和耗时。 |
| `tool_call`、`tool_result` | 工具参数和结果，以 `call_id` 配对。 |
| `citation` | 引用来源 `ref_id`，以及 `target` 中的标题、工具、来源和字段。 |
| `progress_text` | 思考阶段的公开短摘要。同一 `id` 再次到达时原位更新。 |
| `token` | 追加正文。正文中的 `[n](#ref_id)` 可打开对应引用。 |
| `token_reset` | 撤回此前的临时正文，保留进度和引用。 |
| `done` | 正常结束。带 `thread_id` 时返回 `checkpoint_id`。 |
| `error` | 显示 `message` 并终止本轮。 |

模型的原始思考文本不会写入事件、历史消息或检查点。

## 重放与选择

- `GET /api/assistant/runs/{run_id}/events`：从头重放并继续接收该轮事件。
- `POST /api/assistant/runs/{run_id}/decision`：提交 `{"choice": "continue" | "stay" | "stop"}`，分别表示切换模式、留在默认模式、停止本轮。
