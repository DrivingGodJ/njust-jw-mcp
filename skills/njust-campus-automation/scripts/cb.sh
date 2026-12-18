#!/usr/bin/env bash
# CalendarBridge 调用封装：写请求 → open app → 轮询响应
# 用法: cb.sh <command> '<json args>'
set -euo pipefail

APP="${CB_APP:-$HOME/Applications/CalendarBridge.app}"
DIR="$HOME/Library/Application Support/CalendarBridge"
CMD="${1:-calendars}"
ARGS="${2:-}"
[ -n "$ARGS" ] || ARGS='{}'

PY="${NJUST_PYTHON:-/usr/bin/python3}"
if [ ! -x "$PY" ]; then
  PY="$(command -v python3 || true)"
fi
if [ -z "$PY" ]; then
  echo '{"ok":false,"error":"未找到可用的 python3"}' >&2
  exit 1
fi

mkdir -p "$DIR"
ID="$(uuidgen)"
REQ="$DIR/request.json"
RES="$DIR/response.json"

"$PY" - "$ID" "$CMD" "$ARGS" "$REQ" <<'PY'
import json
import sys

rid, cmd, args, path = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
try:
    parsed = json.loads(args)
except Exception:
    parsed = {}
with open(path, "w", encoding="utf-8") as f:
    json.dump({"id": rid, "command": cmd, "args": parsed}, f, ensure_ascii=False)
PY

rm -f "$RES"
open "$APP"

for _ in $(seq 1 150); do
  sleep 0.1
  if [ -f "$RES" ]; then
    if "$PY" -c 'import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    d = json.load(f)
sys.exit(0 if d.get("id") == sys.argv[2] else 1)' "$RES" "$ID" 2>/dev/null; then
      cat "$RES"
      echo
      exit 0
    fi
  fi
done

echo '{"ok":false,"error":"超时：未收到响应"}' >&2
exit 1
