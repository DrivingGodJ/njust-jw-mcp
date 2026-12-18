#!/usr/bin/env bash
# 从浏览器捕获学工「考试信息」接口的认证头模板，供 sync-exams.py 纯 HTTP 复用
#
# 用法:
#   scripts/capture-exam.sh ['任务空间名'] ['输出路径']
#
# 前置：ego lite 在跑，任务空间里有一个学工（xg.njust.edu.cn）已登录的标签页；
#       未指定时默认用「南理工课程表-查变」。脚本会自己跳到考试页触发请求。
# 输出：默认 ~/.config/njust/exam-template.json（权限 600）
#
# 安全：token 只写入 600 权限文件，不打印、不进日志。

set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/_common.sh"

SPACE="${1:-南理工课程表-查变}"
OUT="$(njust_abs_path "${2:-$HOME/.config/njust/exam-template.json}")"

SCRIPT_DIR="$NJUST_SCRIPTS_DIR"
mkdir -p "$(dirname "$OUT")"
chmod 700 "$(dirname "$OUT")" 2>/dev/null || true

TMP="$(mktemp /tmp/njust-exam-cap-XXXXXX.js)"
trap 'rm -f "$TMP"' EXIT

json_str() { njust_json_str; }

# 纯 HTTP 优先（无需浏览器）：成功即结束；维护返回 4；网络返回 5
if ! njust_probe_xg >/dev/null 2>&1; then
  xg_rc=$?
  [ "$xg_rc" -eq 4 ] && { echo "学工网关处于维护/503 状态，跳过捕获" >&2; exit 4; }
  [ "$xg_rc" -eq 5 ] && { echo "学工网关网络故障，跳过捕获" >&2; exit 5; }
fi
mint_rc=0
njust_mint_http exam-template.json "$OUT" || mint_rc=$?
if [ "$mint_rc" -eq 0 ]; then
  echo "已写入: $OUT"
  exit 0
fi
if [ "$mint_rc" -eq 4 ]; then
  echo "学工网关/CAS 异常，HTTP 铸 token 失败" >&2
  exit 4
fi
if ! njust_browser_allowed; then
  echo "纯 HTTP 铸 token 失败（exit=$mint_rc），且浏览器兜底未启用/不可用" >&2
  exit 1
fi
echo "纯 HTTP 铸 token 失败（exit=$mint_rc），回退浏览器捕获…" >&2

BEFORE=0
[ -f "$OUT" ] && BEFORE=$(stat -f %m "$OUT" 2>/dev/null || echo 0)

{
  echo "const config = {"
  echo "  space: $(printf '%s' "$SPACE" | json_str),"
  echo "  out: $(printf '%s' "$OUT" | json_str)"
  echo "};"
  cat "$SCRIPT_DIR/capture-exam.js"
} > "$TMP"

run_capture() { "$EGO" nodejs < "$TMP" >/dev/null 2>&1 || true; }

ensure_page() {
  # 任务空间里没有可用标签页时，先用 open-campus-app.sh 打开课表页
  "$SCRIPT_DIR/open-campus-app.sh" "$SPACE" '南理学工+' \
    'https://xg.njust.edu.cn/courseSchedule/course/list' >/dev/null 2>&1 || true
}

mtime() { [ -f "$1" ] && /usr/bin/stat -f %m "$1" 2>/dev/null || echo 0; }

run_capture
AFTER=$(mtime "$OUT")

if [ "$AFTER" = "$BEFORE" ]; then
  if ! njust_probe_xg; then
    xg_rc=$?
    if [ "$xg_rc" -eq 4 ]; then
      echo "学工网关处于维护/503 状态，跳过浏览器捕获" >&2
      exit 4
    fi
  fi
  # 第一次很可能是因为任务空间里没有已登录的标签页（ego lite 重启/关标签都会这样）。
  # 先用门户卡片把课表页打开，再重试一次。
  echo "首次捕获未成功，打开课表页后重试…" >&2
  ensure_page
  /bin/sleep 3
  run_capture
  AFTER=$(mtime "$OUT")
fi

if [ "$AFTER" = "$BEFORE" ]; then
  echo "捕获失败：模板文件未刷新（页面可能不在登录态）" >&2
  exit 1
fi

chmod 600 "$OUT"
echo "已写入: $OUT"
