#!/usr/bin/env bash
# 抓取南理工教务系统（师生端）学期理论课表 -> JSON（含分组名/教师/教室）
#
# 用法:
#   scripts/fetch-schedule-jw.sh '<任务空间名>' '<输出 json 绝对路径>'
#
# 例:
#   scripts/fetch-schedule-jw.sh '南理工教务读课表' "$PWD/jw_detail.json"
#
# 前置：已用 open-campus-app.sh 打开「教务系统（师生端）」。

set -euo pipefail

SPACE="${1:-南理工教务读课表}"
OUT="${2:-$PWD/jw_detail.json}"
JW_URL="${JW_SCHEDULE_URL:-http://bkjw.njust.edu.cn/njlgdx/xskb/xskb_list.do?Ves632DSdyV=NEW_XSD_PYGL}"

EGO="${EGO_BROWSER_BIN:-}"
if [ -z "$EGO" ] || [ ! -x "$EGO" ]; then
  if command -v ego-browser >/dev/null 2>&1; then EGO="$(command -v ego-browser)"
  elif [ -x "$HOME/.local/bin/ego-browser" ]; then EGO="$HOME/.local/bin/ego-browser"
  else echo "找不到 ego-browser（可设 EGO_BROWSER_BIN 覆盖）" >&2; exit 1
  fi
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TMP="$(mktemp /tmp/njust-jw-XXXXXX.js)"
trap 'rm -f "$TMP"' EXIT

json_str() { /usr/bin/python3 -c 'import json,sys;print(json.dumps(sys.stdin.read()))'; }

{
  echo "const config = {"
  echo "  space: $(printf '%s' "$SPACE" | json_str),"
  echo "  out: $(printf '%s' "$OUT" | json_str),"
  echo "  pageUrlPart: \"bkjw.njust.edu.cn\","
  echo "  url: $(printf '%s' "$JW_URL" | json_str)"
  echo "};"
  cat "$SCRIPT_DIR/fetch-schedule-jw.js"
} > "$TMP"

"$EGO" nodejs < "$TMP"

if [ -f "$OUT" ]; then
  echo "已写入: $OUT"
else
  echo "未生成输出文件，请检查上面的错误信息" >&2
  exit 1
fi
