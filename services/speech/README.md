# 本地语音服务

给网页的语音对话提供流式识别和流式朗读。录音和文字只在内存里处理，不保存，也不发给第三方。

| 功能 | 模型 | 运行位置 |
|---|---|---|
| 识别 | [X-ASR](https://github.com/Gilgamesh-J/X-ASR) 中英流式模型，自带标点，约 130 MB | CPU |
| 朗读 | [Qwen3-TTS 1.7B CustomVoice](https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice) 的 4 比特量化版，约 1.4 GB，默认声音 `serena`（温柔女声） | NVIDIA 显卡 |

朗读用 [qwentts.cpp](https://github.com/ServeurpersoCom/qwentts.cpp)，不需要 PyTorch。CUDA 运行库体积较大，所以本服务有自己的虚拟环境，不在根目录的 uv workspace 里。预编译包要求 x86_64 和 glibc 2.39 以上（Ubuntu 24.04）。

## 准备模型

默认放在 `~/models/` 下，位置可以用 `QNA_ASR_PATH`、`QNA_TTS_PATH` 改。

```bash
cd ~/models
uvx modelscope download tardigrade4ai/Qwen3-TTS-GGUF --local_dir Qwen3-TTS-GGUF \
  qwen-talker-1.7b-customvoice-Q4_K_M.gguf qwen-tokenizer-12hz-Q8_0.gguf

n=sherpa-onnx-x-asr-480ms-streaming-zipformer-transducer-zh-en-punct-int8-2026-06-05
curl -LO https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/$n.tar.bz2
tar xjf $n.tar.bz2 && mv $n x-asr-480ms-streaming-zh-en-punct-int8
```

显卡和其他程序共用时，建议再编译一次合成库，朗读的显存从约 2.9 GB 降到约 2.2 GB（只需要 git 和 g++）：

```bash
cd services/speech && uv sync --no-dev && ./build-native.sh
```

朗读模型在有人打开语音对话时才加载（约 2 秒），5 分钟没人用就释放显存。

然后在仓库根目录运行 `./scripts/start-all.sh speech`。

## 接口

只监听 `127.0.0.1:8767`，由网页服务转发 `/api/speech`。

- `WebSocket /api/speech/listen`：持续发送 16 kHz、16 位、单声道录音，每包不超过 2 秒。服务返回 `{"type": "partial", "text"}`（会变化的中间结果）和 `{"type": "final", "text"}`（一句说完）。发送文本 `reset` 会丢弃当前这句。
- `POST /api/speech/speak`，正文 `{"text": "一段话"}`，最多 200 字：边合成边返回 24 kHz、16 位、单声道声音，过长的停顿会缩短。几句话放在一起合成，语气比逐句合成连贯。断开连接就停止合成。
- `GET /api/speech/status`：模型加载完后才会响应。

## 配置

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `QNA_SPEECH_PORT` | `8767` | 监听端口 |
| `QNA_TTS_SPEAKER` | `serena` | 朗读的声音，`vivian` 是更明亮的女声 |
| `QNA_TTS_STYLE` | 轻快自然的口语 | 用一句话描述说话的语气 |
| `QNA_ASR_SILENCE` | `0.8` | 停顿多少秒算说完一句 |

## 测试

```bash
uv run --with pytest --with httpx pytest -q
```
