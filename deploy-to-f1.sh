#!/usr/bin/env bash
# 一条命令：构建前后端分离版本 → 以 service 模式发布到 https://keopenday.com/f1/
set -euo pipefail
cd "$(dirname "$0")"

echo '[1/4] 构建 release…'
# Never overwrite an approved local release just to upload a new candidate.
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
umask 022
if (( $# == 0 )); then
  set -- release/backend/data/content.json
  export F1_KEEP_CONTENT=1
elif (( $# != 1 )) || [[ -z "$1" ]]; then
  echo '用法：bash deploy-to-f1.sh [已验收的动态库路径]' >&2
  exit 64
fi
export F1_HEALTH_PATH=/api/health
python3 deploy/build_release.py --content "$1" --output "$work/candidate"

echo '[2/4] 上传并切换版本（service 模式）…'
OUT=$(bash deploy/deploy-f1.sh service "$work/candidate" 2>&1) || { printf '%s\n' "$OUT"; exit 1; }
printf '%s\n' "$OUT" | tail -8
CUR=$(printf '%s\n' "$OUT" | sed -n 's/^current=//p' | tail -1)

echo '[3/4] 验证 API…'
curl -fsS --max-time 30 https://keopenday.com/f1/api/health -o "$work/health.json"
cat "$work/health.json"; echo

echo '[4/4] 验证页面…'
curl -fsS --max-time 30 -o "$work/index.html" -w 'https /f1/ %{http_code} size=%{size_download}\n' https://keopenday.com/f1/

printf '%s\t%s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "${CUR}" >> deploy/history.log
echo "发布完成：https://keopenday.com/f1/  version=${CUR}"
