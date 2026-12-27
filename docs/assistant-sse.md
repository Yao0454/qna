# 工作台与智能体接口

网页请求同源路径，桌面端通过原生 HTTP 请求本机回环地址，两者使用同一组接口。

## 发送对话

`POST /api/assistant` 接收 JSON：

```json
{"run_id":"<32 位十六进制>","thread_id":"<32 位十六进制>","messages":[{"role":"user","content":"知识库里有哪些资料？"}]}
```

- `run_id` 标识一轮请求，重复提交同一请求会重放已有事件。省略时不支持重放和停止。
- 续聊提交同一个 `thread_id`、上一次成功回复的 `checkpoint_id`，以及仅包含本轮提问的 `messages`。
- 没有 `checkpoint_id` 时，`messages` 可包含最多六轮已完成的问答和本轮提问。单条最多 4000 个字符，历史合计最多 8000 个字符。
- 语音对话传 `mode: "voice"`，回答会更短、不用列表。这项要求只对本轮有效，不写入会话历史。
- 可额外传 `image: {name, data_url}`，支持 10 MiB 以内的 PNG、JPEG 和 WebP。

响应为 `text/event-stream`，每个事件有类型和 JSON `data`，同一条流共用 `trace_id`。

| 事件 | 含义 |
|---|---|
| `message_start` | 一轮开始。带图片时包含 `image_input`，值为 `text_only` 或 `vision`。重放时客户端先清空本轮内容。 |
| `activity` | MCP 连接、技能读取或思考阶段的 `start`、`end`、`error`，以 `id` 配对。 |
| `step` | 工具的开始、结束和耗时。 |
| `tool_call`、`tool_result` | 工具参数和结果，以 `call_id` 配对。 |
| `citation` | 引用来源 `ref_id`，以及 `target` 中的标题、工具、来源和字段。检索结果每个片段一条，编号各不相同。 |
| `progress_text` | 思考阶段的公开短摘要。同一 `id` 再次到达时原位更新。 |
| `token` | 追加正文。正文中的 `[ref_id]` 或 `[n](#ref_id)` 可打开对应引用，界面按引用到达的顺序重新编号。 |
| `token_reset` | 撤回此前的临时正文，保留进度和引用。 |
| `done` | 正常结束。带 `thread_id` 时返回 `checkpoint_id`。 |
| `error` | 显示 `message` 并终止本轮。 |

模型的原始思考文本不会写入事件、历史消息或检查点。

## 重放与停止

- `GET /api/assistant/runs/{run_id}/events`：从头重放并继续接收该轮事件。
- `POST /api/assistant/runs/{run_id}/stop`：停止该轮。已经结束的不受影响。

## 对话标题

`POST /api/assistant/title` 接收 `{"messages": [{"role": "user", "content": "…"}, …]}`，最多 6 条，返回 `{"title": "校园卡补办流程"}`。只有寒暄、看不出主题或模型不可用时 `title` 为 `null`，界面继续显示第一句提问。用户改过的名字不会被替换。
