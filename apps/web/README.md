# 工作台前端

React 19 + TypeScript + Vite，桌面外壳为 Tauri 2。运行方式见[仓库说明](../../README.md)，接口见 [assistant-sse.md](../../docs/assistant-sse.md)。

- 会话保存在浏览器 `localStorage`，图片保存在 IndexedDB，支持搜索、重命名和删除。
- 回复过程可展开查看工具连接、技能读取和工具调用，点击引用打开右侧证据面板。
- 桌面版固定访问 `127.0.0.1:28766` 的智能体，允许的地址列在 `src-tauri/capabilities/main-workbench.json`。
