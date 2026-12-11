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

source "$(cd "$(dirname "$0")" && pwd)/_common.sh"

SPACE="${1:-$NJUST_JW_SPACE}"
OUT="$(njust_abs_path "${2:-$PWD/jw_detail.json}")"
JW_URL="${JW_SCHEDULE_URL:-http://bkjw.njust.edu.cn/njlgdx/xskb/xskb_list.do?Ves632DSdyV=NEW_XSD_PYGL}"

if [ ! -x "$EGO" ]; then
  echo "找不到 ego-browser（可设 EGO_BROWSER_BIN 覆盖）" >&2; exit 1
fi

SCRIPT_DIR="$NJUST_SCRIPTS_DIR"
TMP="$(mktemp /tmp/njust-jw-XXXXXX.js)"
trap 'rm -f "$TMP"' EXIT

json_str() { njust_json_str; }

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
