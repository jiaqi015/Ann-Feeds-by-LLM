#!/bin/sh
set -eu
DIR=$(cd "$(dirname "$0")" && pwd)
DATA_DIR="${ANZU_DATA:-/var/lib/f1-site/data}"
mkdir -p "$DATA_DIR" 2>/dev/null || DATA_DIR="$DIR/backend/data"
if [ -d "$DATA_DIR" ]; then
  # 内容随版本更新；状态（任务/画像）持久化，首次才初始化
  cp "$DIR/backend/data/content.json" "$DATA_DIR/content.json"
  [ -f "$DATA_DIR/state.json" ] || cp "$DIR/backend/data/state.json" "$DATA_DIR/state.json"
fi
export ANZU_DATA="$DATA_DIR"
if [ "$DATA_DIR" = /var/lib/f1-site/data ]; then
  export ANZU_PUBLIC_ORIGIN="${ANZU_PUBLIC_ORIGIN:-https://keopenday.com}"
fi
# 同步 DSH 知识包（数据 + SKILL.md），保留人工维护的 KB 文档
KB_DIR=/var/lib/f1-site/kb
if [ -d "$DIR/backend/data/kb" ] && [ -d "$KB_DIR" ]; then
  cp -f "$DIR"/backend/data/kb/SKILL.md "$KB_DIR"/ 2>/dev/null || true
  for guide in '07_业主与房源上下文.md' '08_业主与房源情景库.md'; do
    if ! cp -f "$DIR/backend/data/kb/$guide" "$KB_DIR"/; then
      echo "Could not sync $guide to the DSH knowledge directory" >&2
    fi
  done
  mkdir -p "$KB_DIR/data"
  cp -f "$DIR"/backend/data/kb/data/*.json "$KB_DIR"/data/ 2>/dev/null || true
fi
export PYTHONPATH="$DIR/backend/src"
exec /usr/bin/python3 -m anzhu.api.server --host "${HOST:-127.0.0.1}" --port "${PORT:-18941}" --static "$DIR/frontend" --data "$DATA_DIR"
