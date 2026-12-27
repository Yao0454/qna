#!/usr/bin/env bash
# 在 tmux 会话 qna 里启动全部服务并打开合并日志。每个服务一个窗口，logs 窗口显示全部日志。
#   ./scripts/start-all.sh                启动还没有运行的服务，已经在运行的不受影响
#   ./scripts/start-all.sh backend ...    重启指定的服务
# 离开页面按 Ctrl+B 再按 d，服务继续运行。
set -euo pipefail
. "$(dirname "$0")/env.sh"
S=qna
ALL=(qdrant mineru vllm search ingest speech backend frontend)
[ -z "$QNA_TLS_HOST" ] || ALL+=(tls)
for name in "$@"; do
  [[ " ${ALL[*]} " == *" $name "* ]] || { echo "没有这个服务：$name。可选：${ALL[*]}" >&2; exit 1; }
done
printf -v dir '%q' "$ROOT"
mkdir -p "$ROOT/data/logs"; chmod 700 "$ROOT/data/logs"
need_sudo=

command_for() {
  if [ "$1" = vllm ]; then
    # 密码只能在服务自己的窗口里输入，输完自动回到日志。
    [ -z "$need_sudo" ] || printf 'sudo -v && tmux select-window -t %s:logs; ' "$S"
    echo "cd $dir && ./scripts/start-vllm.sh --logs; exec bash"
  else
    echo "cd $dir && ./scripts/start-$1.sh; exec bash"
  fi
}
writer_for() { echo "exec python3 $dir/scripts/logs.py write $1"; }
exists() { tmux list-windows -t "=$S" -F '#{window_name}' 2>/dev/null | grep -qx "$1"; }
# 服务退出后窗口里只剩一个没有子进程的 shell。
idle() {
  local pid; pid=$(tmux display -p -t "$S:$1" '#{pane_pid}')
  [[ $(ps -o comm= -p "$pid") =~ ^-?(ba|z|da|fi)?sh$ ]] && ! pgrep -P "$pid" >/dev/null
}

start=()
for name in "${ALL[@]}"; do
  if [[ " $* " == *" $name "* ]] || { [ $# = 0 ] && { ! exists "$name" || idle "$name"; }; }; then
    start+=("$name")
  fi
done
if [[ " ${start[*]} " == *" vllm "* ]] && ! docker info >/dev/null 2>&1; then need_sudo=1; fi

viewer="cd $dir && ./scripts/logs.sh; exec bash"
if ! tmux has-session -t "=$S" 2>/dev/null; then
  tmux new-session -d -s "$S" -n logs "$viewer"
elif ! exists logs; then
  tmux new-window -d -t "$S:" -n logs "$viewer"
fi
for name in "${start[@]}"; do
  # 先切到要输密码的窗口再启动，免得盖掉它输完密码后的自动切换。
  show=-d; if [ "$name" = vllm ] && [ -n "$need_sudo" ]; then show=; fi
  if exists "$name"; then
    [ -n "$show" ] || tmux select-window -t "$S:$name"
    tmux respawn-window -k -t "$S:$name" "$(command_for "$name")"
  else
    # 同一步接上日志，避免漏掉最开头的几行。
    tmux new-window $show -t "$S:" -n "$name" "$(command_for "$name")" \; \
      pipe-pane -t "$S:$name" "$(writer_for "$name")"
  fi
done
for name in "${ALL[@]}"; do
  exists "$name" || continue
  tmux set -w -t "$S:$name" automatic-rename off
  [ "$(tmux display -p -t "$S:$name" '#{pane_pipe}')" = 1 ] ||
    tmux pipe-pane -t "$S:$name" "$(writer_for "$name")"
done

echo "已启动：${start[*]:-没有需要启动的服务}"
[ -n "$need_sudo" ] || tmux select-window -t "$S:logs"
if [ -n "${TMUX:-}" ]; then tmux switch-client -t "$S"
elif [ -t 0 ] && [ -t 1 ]; then exec tmux attach -t "$S"
else echo "查看日志：tmux attach -t $S"; fi
