#!/usr/bin/env bash
# 抓取南理工课表 -> JSON（供 njust_schedule_to_ics.py 使用）
#
# 用法:
#   scripts/fetch-schedule.sh '<任务空间名>' '<输出 json 绝对路径>' [周次规格]
#
# 周次规格: '1-21'（默认，全学期）/ '4,5' / '5' / '4-6'
#
# 例:
#   scripts/fetch-schedule.sh '南理工课程表' "$PWD/schedule_raw.json"
#   scripts/fetch-schedule.sh '南理工课表同步' "$TMPDIR/sync.json" '4,5'
#
# 前置：已用 open-campus-app.sh 打开「课程与考试信息」页。
# 认证头只在此进程内存里用于重放，不落盘、不打印。

set -euo pipefail

SPACE="${1:-南理工课程表}"
OUT="${2:-$PWD/schedule_raw.json}"
WEEKS="${3:-1-21}"

EGO="${EGO_BROWSER_BIN:-$HOME/.local/bin/ego-browser}"
if [ ! -x "$EGO" ]; then
  echo "找不到 ego-browser：$EGO（可设 EGO_BROWSER_BIN 覆盖）" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TMP="$(mktemp /tmp/njust-fetch-XXXXXX.js)"
trap 'rm -f "$TMP"' EXIT

json_str() { /usr/bin/python3 -c 'import json,sys;print(json.dumps(sys.stdin.read()))'; }

weeks_json="$(/usr/bin/python3 -c '
import json, sys
out = []
for part in sys.argv[1].split(","):
    part = part.strip()
    if not part:
        continue
    if "-" in part:
        a, b = part.split("-", 1)
        out.extend(range(int(a), int(b) + 1))
    else:
        out.append(int(part))
print(json.dumps(sorted(set(out))))
' "$WEEKS")"

{
  echo "const config = {"
  echo "  space: $(printf '%s' "$SPACE" | json_str),"
  echo "  out: $(printf '%s' "$OUT" | json_str),"
  echo "  weeks: $weeks_json,"
  echo "  pageUrlPart: \"courseSchedule\""
  echo "};"
  cat "$SCRIPT_DIR/fetch-schedule.js"
} > "$TMP"

"$EGO" nodejs < "$TMP"

if [ -f "$OUT" ]; then
  echo "已写入: $OUT"
else
  echo "未生成输出文件，请检查上面的错误信息" >&2
  exit 1
fi
