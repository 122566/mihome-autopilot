#!/bin/bash
# ============================================================
# MiHome AutoPilot · macOS 一键启动器（Finder 里双击即可运行）
#
# 用法：
#   ./scripts/start-mac.command              # 默认客户档案
#   ./scripts/start-mac.command 张先生        # 每个客户一个独立档案
#   AUTOPILOT_PORT=8789 ./scripts/start-mac.command 客户A
#
# 为什么 Mac 上不推荐 Docker（重要）：
#   macOS 的 Docker 跑在虚拟机里，容器访问不到客户家的 192.168.x 局域网
#   （中枢网关就在那个网段），host 网络模式在 Mac 上也不生效。
#   本脚本直接用本机 Python 运行：零网络隔离，到客户家连上 WiFi 即开即用。
#
# 每个客户档案的数据完全隔离（SQLite/配置/备份/聊天记录分开存），
# 换客户 = 换个参数重启，互不污染。
# ============================================================
set -euo pipefail

# Finder 双击启动时 PATH 可能只有系统路径（/usr/bin 等），
# 装好的 Homebrew / python.org Python 会"找不到"。先补齐常见安装位置。
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
for _p in /Library/Frameworks/Python.framework/Versions/3.12/bin /Library/Frameworks/Python.framework/Versions/3.13/bin; do
  if [ -d "$_p" ]; then export PATH="$PATH:$_p"; fi
done

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
CLIENT="${1:-default}"
BASE_DIR="$HOME/.mihome-autopilot"
DATA_DIR="$BASE_DIR/data-$CLIENT"
TOKEN_FILE="$BASE_DIR/token-$CLIENT"
PORT="${AUTOPILOT_PORT:-8788}"
PIP_INDEX="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"

echo "============================================================"
echo " MiHome AutoPilot 启动中…"
echo " 客户档案：$CLIENT"
echo " 数据目录：$DATA_DIR"
echo " 访问地址：http://localhost:$PORT"
echo "============================================================"

# ---- 1) 找 Python 3.12+ ----
PY=""
for c in python3.13 python3.12 python3 \
         "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12" \
         "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13"; do
  if command -v "$c" >/dev/null 2>&1; then
    v="$("$c" -c 'import sys;print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo 0)"
    major="${v%%.*}"; minor="${v##*.}"
    if [ "$major" -eq 3 ] 2>/dev/null && [ "$minor" -ge 12 ] 2>/dev/null; then PY="$c"; break; fi
  fi
done
if [ -z "$PY" ]; then
  echo ""
  echo "❌ 没找到 Python 3.12+。请先安装（二选一）："
  echo "   brew install python@3.12"
  echo "   或从 https://www.python.org/downloads/macos/ 下载安装包双击安装"
  echo "   （装完新开一个终端窗口，运行 python3.12 --version 确认）"
  echo ""
  read -r -p "按回车退出…" _
  exit 1
fi
echo "✔ 使用 $PY ($("$PY" --version))"

# ---- 2) 虚拟环境与依赖（requirements 变了才重装）----
VENV="$ROOT/.venv"
if [ ! -x "$VENV/bin/python" ]; then
  echo "→ 首次运行：创建虚拟环境…"
  "$PY" -m venv "$VENV"
fi
MARK="$VENV/.ap_deps_ok"
REQ_HASH="$("$VENV/bin/python" -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$ROOT/requirements.txt")"
if [ ! -f "$MARK" ] || [ "$(cat "$MARK" 2>/dev/null)" != "$REQ_HASH" ]; then
  echo "→ 安装依赖（首次较慢，请耐心等待）…"
  "$VENV/bin/python" -m pip install --upgrade pip -q -i "$PIP_INDEX"
  "$VENV/bin/python" -m pip install -r "$ROOT/requirements.txt" -q -i "$PIP_INDEX"
  echo "$REQ_HASH" > "$MARK"
fi
echo "✔ 依赖就绪"

# ---- 3) 客户档案目录与访问口令 ----
mkdir -p "$DATA_DIR" "$BASE_DIR"
TOKEN=""
if [ -f "$TOKEN_FILE" ]; then
  TOKEN="$(tr -d '[:space:]' < "$TOKEN_FILE")"
fi
if [ -z "$TOKEN" ]; then
  TOKEN="$("$VENV/bin/python" -c 'import secrets;print(secrets.token_urlsafe(24))')"
  echo "$TOKEN" > "$TOKEN_FILE"
  chmod 600 "$TOKEN_FILE"
  echo "→ 已为「$CLIENT」生成访问口令（存在 $TOKEN_FILE）。"
  echo "  同一个 WiFi 下的人没有这个口令就打不开控制台。"
fi

# ---- 4) 端口占用检查 ----
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "❌ 端口 $PORT 已被占用（可能已经开着一个 AutoPilot？）"
  echo "   换一个端口重试：AUTOPILOT_PORT=8789 $0 $CLIENT"
  read -r -p "按回车退出…" _
  exit 1
fi

# ---- 5) 打开浏览器并启动服务（Ctrl+C 停止）----
( sleep 2; open "http://localhost:$PORT/?k=$TOKEN" ) &
echo "✔ 即将在浏览器打开控制台。要停服务就回到这个窗口按 Ctrl+C。"
echo ""
exec env AUTOPILOT_DATA_DIR="$DATA_DIR" \
         AUTOPILOT_KNOWLEDGE_DIR="$ROOT/knowledge" \
         AUTOPILOT_PORT="$PORT" \
         AUTOPILOT_TOKEN="$TOKEN" \
         "$VENV/bin/python" -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
