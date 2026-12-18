#!/usr/bin/env bash
# 从已登录的浏览器标签页捕获南理工网关认证头，落盘复用
#
# 用法:
#   scripts/capture-auth.sh ['任务空间名'] ['输出路径']
#
# 前置：已用 open-campus-app.sh 打开「课程与考试信息」页（页面处于登录态）
# 输出：默认 ~/.config/njust/auth-cache.json（权限 600）
#
# 安全：token 只写入 600 权限文件，不打印、不进日志。

set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/_common.sh"

SPACE="${1:-南理工课程表}"
OUT="$(njust_abs_path "${2:-$HOME/.config/njust/auth-cache.json}")"

SCRIPT_DIR="$NJUST_SCRIPTS_DIR"
mkdir -p "$(dirname "$OUT")"
chmod 700 "$(dirname "$OUT")" 2>/dev/null || true

TMP="$(mktemp /tmp/njust-cap-XXXXXX.js)"
trap 'rm -f "$TMP"' EXIT

json_str() { njust_json_str; }

# 纯 HTTP 优先（无需浏览器）：成功即结束；维护返回 4；网络返回 5
if ! njust_probe_xg >/dev/null 2>&1; then
  xg_rc=$?
  [ "$xg_rc" -eq 4 ] && { echo "学工网关处于维护/503 状态，跳过捕获" >&2; exit 4; }
  [ "$xg_rc" -eq 5 ] && { echo "学工网关网络故障，跳过捕获" >&2; exit 5; }
fi
mint_rc=0
njust_mint_http auth-cache.json "$OUT" || mint_rc=$?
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

# ego-browser 的退出码不可靠（JS 内报错也返回 0），改用「文件是否刷新」判断成败
BEFORE=0
[ -f "$OUT" ] && BEFORE=$(stat -f %m "$OUT" 2>/dev/null || echo 0)

{
  echo "const config = {"
  echo "  space: $(printf '%s' "$SPACE" | json_str),"
  echo "  out: $(printf '%s' "$OUT" | json_str)"
  echo "};"
  cat "$SCRIPT_DIR/capture-auth.js"
} > "$TMP"

run_capture() { "$EGO" nodejs < "$TMP" >/dev/null 2>&1 || true; }
mtime() { [ -f "$1" ] && /usr/bin/stat -f %m "$1" 2>/dev/null || echo 0; }

run_capture
AFTER=$(mtime "$OUT")

if [ "$AFTER" = "$BEFORE" ]; then
  # 门户/学工网关维护（503）时，打开浏览器也拿不到 token，直接报 4 退出
  if ! njust_probe_xg; then
    xg_rc=$?
    if [ "$xg_rc" -eq 4 ]; then
      echo "学工网关处于维护/503 状态，跳过浏览器捕获" >&2
      exit 4
    fi
  fi
  # 最常见原因：任务空间里没有课表页标签（ego lite 重启会清空标签）。
  # 先用门户卡片打开课表页，再重试一次。
  echo "首次捕获未成功，打开课表页后重试…" >&2
  "$SCRIPT_DIR/open-campus-app.sh" "$SPACE" '南理学工+' \
    'https://xg.njust.edu.cn/courseSchedule/course/list' >/dev/null 2>&1 || true
  /bin/sleep 4
  run_capture
  AFTER=$(mtime "$OUT")
fi

if [ "$AFTER" = "$BEFORE" ]; then
  # 回退 2：纯 HTTP 铸 token（无需浏览器）。链路：cas-jar.txt 的 CASTGC
  # → CAS 领 ST → 网关 /gateway/xg-agg-pc/cas/login 换 token。
  # 学工 token 是会话级共用的（课表/考试同一个 H-Zove-Token），CASTGC 有效
  # 时这条路总能铸出新 token，比下面的考试模板派生更可靠（模板会过期）。
  mint_rc=0
  python3 "$SCRIPT_DIR/mint-xg-token.py" || mint_rc=$?
  if [ "$mint_rc" -eq 0 ]; then
    echo "已写入: $OUT"
    exit 0
  fi
  if [ "$mint_rc" -eq 4 ]; then
    # 学校侧网关/CAS 异常：不硬重试，交给上层按维护处理
    echo "学工网关/CAS 异常，HTTP 铸 token 失败" >&2
    exit 4
  fi
  echo "HTTP 铸 token 失败（exit=$mint_rc），尝试考试模板派生…" >&2
  # 回退 3：学工网关上 token 是**会话级共用**的，课表与考试用同一个 H-Zove-Token。
  # 只要考试模板是新鲜的，就能直接改写成课表模板，不必再点一次页面。
  EXAM_TPL="$HOME/.config/njust/exam-template.json"
  if [ -f "$EXAM_TPL" ]; then
    EXAM_AGE=$(( $(/bin/date +%s) - $(/usr/bin/stat -f %m "$EXAM_TPL" 2>/dev/null || echo 0) ))
    if [ "$EXAM_AGE" -lt 3600 ]; then
      /usr/bin/python3 - "$EXAM_TPL" "$OUT" <<'PYEOF'
import json, sys

def _sno(raw):
    try:
        return json.loads(raw).get('studentNo') or ''
    except Exception:
        return ''

tpl = json.load(open(sys.argv[1], encoding='utf-8'))
out = {
    'capturedAt': tpl.get('capturedAt'),
    'space': tpl.get('space'),
    'url': 'https://xg.njust.edu.cn/gateway/zovecenter-saip-xg-app-course-schedule/schedule/list-by-student',
    'postData': json.dumps({"schoolTerm": "2026-2027-1", "beginYear": "2026", "endYear": "2027",
                            "termNo": "1",
                            "studentNo": _sno(tpl.get('postData') or '{}'),
                            "classWeek": 1}, ensure_ascii=False),
    'headers': tpl.get('headers') or {},
    'cookies': tpl.get('cookies') or [],
    'source': 'derived-from-exam-template',
}
json.dump(out, open(sys.argv[2], 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
PYEOF
      chmod 600 "$OUT"
      echo "已用考试模板的 token 派生课表认证头: $OUT" >&2
      echo "已写入: $OUT"
      exit 0
    fi
  fi
  echo "捕获失败：缓存文件未刷新（页面可能不在登录态或不在课表页）" >&2
  exit 1
fi

chmod 600 "$OUT"
echo "已写入: $OUT"
