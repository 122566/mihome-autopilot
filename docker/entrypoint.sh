#!/bin/sh
# 容器入口：修好挂载目录的属主，再降权到 autopilot 跑应用。
#
# 为什么要降权：容器默认以 root 启动（才能 chown 挂载卷），但应用本身
# 不该跑在 root 下。setpriv 是 util-linux 自带的，debian-slim 一定有，
# 不用额外装 gosu / su-exec。
#
# ⚠️ setpriv 的 --reuid 传**用户名**在容器启动上下文里解析不稳定
# （实测传 autopilot 时仍以 uid 0 运行，传 10001 就正常），
# 所以这里统一先查 id 拿数字 uid 再用。
set -e

DATA_DIR="${AUTOPILOT_DATA_DIR:-/app/data}"
KNOW_DIR="${AUTOPILOT_KNOWLEDGE_DIR:-/app/knowledge}"

APP_USER="${APP_USER:-autopilot}"

if [ "$(id -u)" = "0" ]; then
  mkdir -p "$DATA_DIR/backups" "$DATA_DIR/miot_spec" "$KNOW_DIR/learned"

  # 可选：用 PUID/PGID 对齐宿主用户（Linux NAS 常见需求）
  if [ -n "$PUID" ] && [ -n "$PGID" ]; then
    usermod -o -u "$PUID" "$APP_USER" 2>/dev/null || true
    groupmod -o -g "$PGID" "$APP_USER" 2>/dev/null || true
  fi

  UID_N="$(id -u "$APP_USER")"
  GID_N="$(id -g "$APP_USER")"

  # 只改这两个目录，不递归改整个 /app（避免拖慢启动）
  chown -R "$UID_N:$GID_N" "$DATA_DIR" "$KNOW_DIR" 2>/dev/null || true

  echo "[entrypoint] 以 $APP_USER($UID_N:$GID_N) 启动：$*"
  exec setpriv --reuid="$UID_N" --regid="$GID_N" --clear-groups -- "$@"
fi

echo "[entrypoint] 已有非 root 用户（$(id -u)），直接启动"
exec "$@"
