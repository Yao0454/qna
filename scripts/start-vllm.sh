#!/usr/bin/env bash
# 用 Docker 启动两个 vLLM：对话模型和 embedding 模型。容器在后台运行。
#   停止：sudo docker stop qna-chat qna-embed
#   日志：sudo docker logs -f qna-chat
# 加 --logs 时，就绪后继续显示两个容器的日志，Ctrl+C 只退出日志。
# 改过配置后先删除旧容器再运行：sudo docker rm -f qna-chat qna-embed
set -euo pipefail
. "$(dirname "$0")/env.sh"
docker=(docker); docker info >/dev/null 2>&1 || docker=(sudo docker)

# 用法：serve 容器名 端口 模型目录 模型名 vLLM 参数...
serve() {
  local name=$1 port=$2 path=$3 model=$4; shift 4
  if "${docker[@]}" container inspect "$name" >/dev/null 2>&1; then
    "${docker[@]}" start "$name" >/dev/null
  else
    [ -f "$path/config.json" ] || { echo "找不到模型：$path" >&2; exit 1; }
    "${docker[@]}" run -d --name "$name" --device nvidia.com/gpu=all --ipc=host \
      -p "127.0.0.1:$port:8000" -v "$path:/model:ro" \
      -e HF_HUB_OFFLINE=1 -e VLLM_NO_USAGE_STATS=1 -e VLLM_DO_NOT_TRACK=1 \
      "$QNA_VLLM_IMAGE" --model /model --served-model-name "$model" "$@" >/dev/null
  fi
  echo "等待 $name 就绪（首次启动要几分钟）..."
  until curl -sf -o /dev/null "http://127.0.0.1:$port/health"; do
    if [ "$("${docker[@]}" inspect -f '{{.State.Running}}' "$name")" != true ]; then
      "${docker[@]}" logs --tail 40 "$name" >&2; echo "$name 启动失败" >&2; exit 1
    fi
    sleep 3
  done
  echo "$name 已就绪：http://127.0.0.1:$port/v1  模型名 $model"
}

# 两个模型共用一张 24G 显卡，其余显存留作余量。MinerU 默认用 CPU，不占显存。
# 上下文长度减去后端单次回复上限（8192）就是留给提问和资料的长度。
# 对话模型用自带的 MTP 权重一次多预测几个字，1 个时生成快三成左右，显存够放的上下文相应变短。
# QNA_CHAT_DRAFT=0 关闭，这时上下文可以设到 65536。
#!   显存上限不要调高，语音朗读加载时还要约 1.7 GB，不够就会朗读失败。
#!   重建对话模型前先运行 ./scripts/start-all.sh speech 释放朗读占的显存，否则可能启动失败。
draft=(); [ "${QNA_CHAT_DRAFT:-1}" = 0 ] || draft=(--speculative-config "{\"method\":\"mtp\",\"num_speculative_tokens\":${QNA_CHAT_DRAFT:-1}}")
serve qna-chat "$QNA_CHAT_PORT" "$QNA_LLM_PATH" "$QNA_LLM_MODEL" \
  --max-model-len "${QNA_CHAT_CONTEXT:-36864}" --gpu-memory-utilization "${QNA_CHAT_GPU:-0.64}" --max-num-seqs 4 \
  --language-model-only --reasoning-parser qwen3 --enable-auto-tool-choice --tool-call-parser qwen3_coder "${draft[@]}"
serve qna-embed "$QNA_EMBED_PORT" "$QNA_EMBED_PATH" "$QNA_EMBED_MODEL" \
  --runner pooling --max-model-len 4096 --gpu-memory-utilization "${QNA_EMBED_GPU:-0.09}" --max-num-seqs 16

if [ "${1:-}" = --logs ]; then
  "${docker[@]}" logs -f --tail 20 qna-embed 2>&1 </dev/null | sed -u 's/^/[embed] /' &
  "${docker[@]}" logs -f --tail 20 qna-chat 2>&1
fi
