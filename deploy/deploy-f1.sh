#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 2 ]]; then
  echo '用法：bash deploy-f1.sh static ./dist 或 bash deploy-f1.sh service ./release' >&2
  exit 64
fi
MODE=$1
WEB_DIR=$(cd "$2" && pwd)
ssh -o BatchMode=yes -o ConnectTimeout=8 jd-openclaw 'echo SSH_OK'
set -euo pipefail
: "${WEB_DIR:?先完成第 2 步}" "${MODE:?先选择 static 或 service}"
case "$MODE" in static) test -f "$WEB_DIR/index.html";; service) test -f "$WEB_DIR/start.sh";; *) exit 2;; esac
ssh jd-openclaw 'set -eu
  conf=/etc/nginx/snippets/codex-project-routes/f1.conf
  if test -e "$conf"; then grep -qxF "# managed: jd-f1-site" "$conf" || { echo "f1.conf 已有其他用途"; exit 1; }
  else
    dump=$(nginx -T 2>/dev/null)
    if printf "%s\n" "$dump" | grep -Eq "location[[:space:]]+([^ {]+[[:space:]]+)?/f1(/|[[:space:]{])"; then echo "/f1 路由已占用"; exit 1; fi
    test ! -e /srv/f1-site/current || { echo "已有版本指针，请确认归属"; exit 1; }
  fi'
if [[ -n "${F1_RELEASE_NAME:-}" ]]; then
  [[ "$F1_RELEASE_NAME" =~ ^rel-[A-Za-z0-9]{8}$ ]]
  REL="/srv/f1-site/releases/$F1_RELEASE_NAME"
  ssh jd-openclaw "test ! -e '/srv/f1-site/.aborted-$F1_RELEASE_NAME' && mkdir -m 755 '$REL'"
else
  REL=$(ssh jd-openclaw 'set -eu; install -d -m 755 /srv/f1-site/releases; mktemp -d /srv/f1-site/releases/rel-XXXXXXXX')
fi
[[ "$REL" =~ ^/srv/f1-site/releases/rel-[A-Za-z0-9]{8}$ ]]
( cd "$WEB_DIR" && COPYFILE_DISABLE=1 tar --no-xattrs -cf - . ) | ssh -o BatchMode=yes jd-openclaw "tar -C '$REL' -xf -"
ssh jd-openclaw "chmod 755 '$REL'"
printf '已上传版本 %s\n' "$REL"

HEALTH_PATH=${F1_HEALTH_PATH:-/}
[[ "$HEALTH_PATH" =~ ^/[a-zA-Z0-9/_-]*$ ]]
expected=${F1_EXPECTED_CONTENT_SHA256:-}
[[ -z "$expected" || "$expected" =~ ^[a-f0-9]{64}$ ]]
previous=${F1_PREVIOUS:-none}
[[ "$previous" == none || "$previous" =~ ^/srv/f1-site/releases/rel-[A-Za-z0-9]{8}$ ]]
ssh jd-openclaw bash -s -- "$MODE" "$REL" "$HEALTH_PATH" "${F1_KEEP_CONTENT:-0}" "${expected:-none}" "$previous" <<'REMOTE'
set -euo pipefail
mode=$1; rel=$2; health=$3
base=/srv/f1-site; conf=/etc/nginx/snippets/codex-project-routes/f1.conf
exec 9>"$base/deploy.lock"; flock -x -w 30 9
[[ "$rel" =~ ^/srv/f1-site/releases/rel-[A-Za-z0-9]{8}$ ]] && test -d "$rel"
[[ ! -e "$base/.aborted-${rel##*/}" ]] || { echo "版本已放弃，停止切换" >&2; exit 1; }
if [[ "$6" != none && "$(readlink -f "$base/current")" != "$6" ]]; then
  echo "线上版本已改变，停止切换" >&2
  exit 1
fi
old=$(readlink "$base/current" || true)
if [[ "$mode" == service && "$5" != none ]]; then
  printf '%s  %s\n' "$5" /var/lib/f1-site/data/content.json | sha256sum --check --status || {
    echo '线上动态库已更新，停止切换。' >&2
    exit 1
  }
fi
# 在发布锁内比对，避免代码发布覆盖刚更新的动态。
if [[ "$mode" == service && "$4" == 1 ]]; then
  cmp -s "$rel/backend/data/content.json" /var/lib/f1-site/data/content.json || {
    echo '候选动态库与线上不一致，已停止切换。请先同步验收版本。' >&2
    exit 1
  }
fi
if [[ -e "$conf" ]]; then
  grep -qxF "# managed: jd-f1-site" "$conf"
  grep -qxF "# mode: $mode" "$conf" || { echo "部署模式改变，先核对已有服务"; exit 1; }
fi
case "$mode" in
  static) test -f "$rel/index.html";;
  service) test -f "$rel/start.sh";;
  *) exit 2;;
esac
work=$(mktemp -d)
newroute=0; switched=0; newunit=0
undo() {
  rc=$?
  if (( rc != 0 )); then
    if (( switched )); then
      if [[ -n "$old" ]]; then ln -sfn "$old" "$base/.restore" && mv -Tf "$base/.restore" "$base/current"; else rm -f "$base/current"; fi
      if [[ "$mode" = service ]]; then
        if [[ -n "$old" ]]; then systemctl restart f1-site; else systemctl stop f1-site; fi
      fi
    fi
    if (( newroute )); then rm -f "$conf"; nginx -t && systemctl reload nginx; fi
    if (( newunit )); then systemctl disable --now f1-site 2>/dev/null || true; rm -f /etc/systemd/system/f1-site.service; systemctl daemon-reload; fi
  fi
  rm -rf "$work"
  exit "$rc"
}
trap undo EXIT
if [[ "$mode" = service ]]; then
  unit=/etc/systemd/system/f1-site.service
  if [[ ! -f "$unit" ]]; then
    if systemctl cat f1-site.service >/dev/null 2>&1 || [[ -n "$(ss -H -ltn 'sport = :18941')" ]]; then echo "服务名或端口已占用"; exit 1; fi
    cat >"$work/unit" <<'UNIT'
# managed: jd-f1-site
[Unit]
Description=F1 project
After=network.target
[Service]
DynamicUser=yes
WorkingDirectory=/srv/f1-site/current
Environment=HOST=127.0.0.1
Environment=PORT=18941
EnvironmentFile=-/etc/f1-site.env
StateDirectory=f1-site
ExecStart=/bin/sh /srv/f1-site/current/start.sh
Restart=on-failure
RestartSec=2
NoNewPrivileges=true
[Install]
WantedBy=multi-user.target
UNIT
    install -m 644 "$work/unit" "$unit"; newunit=1; systemctl daemon-reload
  else grep -qxF '# managed: jd-f1-site' "$unit"; fi
fi
ln -s "$rel" "$base/.next-$(basename "$rel")"
mv -Tf "$base/.next-$(basename "$rel")" "$base/current"; switched=1
if [[ "$mode" = service ]]; then
  systemctl restart f1-site
  curl --retry 12 --retry-delay 1 --retry-connrefused -fsS --max-time 5 "http://127.0.0.1:18941$health" -o /dev/null
fi
if [[ ! -e "$conf" ]]; then
  {
    printf '# managed: jd-f1-site\n# mode: %s\n' "$mode"
    echo 'location = /f1 { return 308 /f1/; }'
    if [[ "$mode" = static ]]; then
      echo 'location ^~ /f1/ { alias /srv/f1-site/current/; index index.html; autoindex off; }'
    else
      echo 'location ^~ /f1/ { proxy_pass http://127.0.0.1:18941/; proxy_set_header Host $host; proxy_set_header X-Forwarded-Proto $scheme; proxy_set_header X-Forwarded-Prefix /f1; }'
    fi
  } > "$work/route"
  install -m 644 "$work/route" "$conf"; newroute=1
  nginx -t; systemctl reload nginx
fi
if [[ "$mode" = static ]]; then
  curl -fsS --retry 4 --retry-all-errors -H 'Host: keopenday.com' http://127.0.0.1/f1/ | cmp - "$rel/index.html"
else
  curl -fsS --retry 4 --retry-all-errors -H 'Host: keopenday.com' "http://127.0.0.1/f1$health" -o /dev/null
  systemctl enable f1-site
fi
printf 'previous=%s\ncurrent=%s\n' "${old:-首次上线}" "$rel"
REMOTE

if [[ "$MODE" == static ]]; then
  curl --max-time 20 -fsS http://keopenday.com/f1/ | cmp - "$WEB_DIR/index.html"
else
  curl --max-time 20 -fsS "http://keopenday.com/f1$HEALTH_PATH" -o /dev/null
fi
echo '公网回读通过。打开 http://keopenday.com/f1/ 完成业务操作验收。'
