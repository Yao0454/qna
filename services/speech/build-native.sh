#!/usr/bin/env bash
# 重新编译 qwentts.cpp 里和显卡无关的 libqwen.so，把每句话的缓存从 4096 步减到 1024 步，
# 朗读少占约 670 MB 显存。1024 步够念一分钟，而一次只念一句。只需要 git 和 g++。
# 用法：先运行过 uv sync，再运行本脚本。start-speech.sh 会自动使用 native/ 里的结果。
set -euo pipefail
cd "$(dirname "$0")"
# 要和 uv.lock 里 qwentts-cpp-python 0.5.0 用的版本一致。
REVISION=6fae92914045cd83364d2845ceaa0f7969727319
packaged=$(.venv/bin/python -c 'import importlib.util, pathlib; print(pathlib.Path(importlib.util.find_spec("qwentts_cpp").origin).parent / "lib")')
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT

git clone -q --filter=blob:none --no-checkout https://github.com/ServeurpersoCom/qwentts.cpp "$work/src"
git -C "$work/src" checkout -q "$REVISION"
ggml=$(git -C "$work/src" ls-tree HEAD ggml | awk '{print $3}')
git clone -q --filter=blob:none --no-checkout https://github.com/ServeurpersoCom/ggml "$work/ggml"
git -C "$work/ggml" checkout -q "$ggml" -- include

old='pt->talker.head_dim, 4096, pt->max_batch'
grep -qF "$old" "$work/src/src/pipeline-tts.cpp" || { echo "源码和预期不同，没有修改" >&2; exit 1; }
sed -i "s/$old/${old/4096/1024}/" "$work/src/src/pipeline-tts.cpp"
echo "#define QWEN_VERSION \"${REVISION:0:7}\"" > "$work/version.h"

rm -rf native; mkdir native
g++ -std=c++17 -O3 -fPIC -shared -fvisibility=hidden -DQWEN_BUILD -DQWEN_SHARED \
  -I"$work" -I"$work/src/src" -I"$work/ggml/include" \
  "$work"/src/src/{qwen,pipeline-tts,pipeline-codec}.cpp -o native/libqwen.so \
  "$packaged"/libggml.so.0 "$packaged"/libggml-base.so.0 -Wl,--allow-shlib-undefined -lpthread
echo "已编译：$PWD/native/libqwen.so"
