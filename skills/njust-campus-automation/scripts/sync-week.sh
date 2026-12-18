#!/bin/zsh
# 南理工课表日更：抓「本周 + 下周」课表，与 iCloud 日历逐条比对，
# 完全相同则不做任何操作；有差异才增/改/删。
#
# 用法:
#   scripts/sync-week.sh
#
# 可覆盖的环境变量:
#   NJUST_SYNC_SPACE     任务空间名（默认「南理工课表同步」）
#   NJUST_SYNC_CALENDAR  日历集合（默认 work = 「学习」）
#   NJUST_PYTHON         指定 python3
#
# 退出码: 0 = 正常（含「有差异并已对齐」）/ 2 = 校园 SSO 过期需人工登录 / 3 = 其他失败
#         4 = 学校维护（数据不可信，不做同步）/ 5 = 网络层故障（非认证问题，稍后重试）

set -u

source "$(cd "$(dirname "$0")" && pwd)/_common.sh"

SPACE="$NJUST_EGO_SPACE"
CAL="$NJUST_CALENDAR"            # 日历显示名（EventKit 后端按名字定位）

# 1) 算出本周与下周（第 1 周周一 = NJUST_TERM_START）
WEEKS="$("$PY" - "$NJUST_TERM_START" "$NJUST_MAX_WEEK" <<'PYEOF'
import sys
from datetime import date, datetime
W1 = datetime.strptime(sys.argv[1], "%Y-%m-%d").date()
TOTAL_WEEKS = int(sys.argv[2])
w = (date.today() - W1).days // 7 + 1
w = max(1, min(w, TOTAL_WEEKS))
ws = [w] + ([w + 1] if w + 1 <= TOTAL_WEEKS else [])
print(",".join(str(x) for x in ws))
PYEOF
)"

if [ -z "$WEEKS" ]; then
  echo "RESULT=error 无法计算周次"
  exit 3
fi
echo "周次: $WEEKS  （今天 $(date +%Y-%m-%d)）"

TMPDIR_SYNC="$(mktemp -d /tmp/njust-sync-XXXXXX)"
trap 'rm -rf "$TMPDIR_SYNC"' EXIT
OUT="$TMPDIR_SYNC/schedule.json"

# 教务课表（纯 HTTP，无需浏览器）：调课的权威源，**优先使用**。
# 链路：fetch-jw-schedule.py 抓教务课表（cookie 失效时先 auto-login.py
# bkjw 纯 HTTP 重建，CASTGC → MOD_AUTH_CAS，无需浏览器）
# → convert-jw-schedule.py 把 classWeek 数组展开成学工逐周记录格式
#   （下游 sync-schedule-eventkit 直接可用）。
# 任何一步失败返回 1，调用方走学工回退。
jw_fetch() {
  local out_path="$1" weeks="$2"
  local jw_json="$TMPDIR_SYNC/jw-schedule.json"
  local log="$TMPDIR_SYNC/jw.log"
  local rc=0
  "$PY" "$SKILL_DIR/scripts/fetch-jw-schedule.py" --out "$jw_json" > "$log" 2>&1
  rc=$?
  if [ "$rc" -ne 0 ]; then
    # cookie 失效/其他认证问题：纯 HTTP 重建后再试一次
    "$PY" "$SKILL_DIR/scripts/auto-login.py" bkjw > /dev/null 2>&1 || true
    "$PY" "$SKILL_DIR/scripts/fetch-jw-schedule.py" --out "$jw_json" >> "$log" 2>&1 || {
      tail -3 "$log" | sed 's/^/  /'
      return 1
    }
  fi
  "$PY" "$SKILL_DIR/scripts/convert-jw-schedule.py" \
    --in "$jw_json" --weeks "$weeks" --out "$out_path" || return 1
  return 0
}

# 2) 教务优先；教务不可用再回退学工（fetch-schedule-http，可自愈重捕）
SOURCE=""
if jw_fetch "$OUT" "$WEEKS"; then
  SOURCE="jw"
  echo "获取: 教务课表（纯 HTTP，无浏览器）"
else
  echo "教务课表不可用，回退学工接口…"
  HTTP_OUT="$TMPDIR_SYNC/http.log"
  http_rc=0
  "$PY" "$SKILL_DIR/scripts/fetch-schedule-http.py" --weeks "$WEEKS" --auto-recapture \
    --out "$OUT" > "$HTTP_OUT" 2>&1 || http_rc=$?

  if [ "$http_rc" -eq 0 ] && [ -s "$OUT" ]; then
    SOURCE="xg"
    echo "获取: 学工回退（教务不可用，改以学工课表为准）"
  elif [ "$http_rc" -eq 4 ]; then
    # 学工也维护/异常（网关回维护页、5xx、或整批 0 条）。浏览器路径也没用：
    # 登录得进去、数据还是空的。放弃本轮，不动日历。
    tail -3 "$HTTP_OUT" | sed 's/^/  /'
    echo "RESULT=maintenance 学校接口在维护/异常（教务与学工均不可用），本次跳过（不动日历、不重试）"
    exit 4
  else
    # 退出码 5 = 网络层故障（TLS 握手被掐断、连接重置、超时）。
    # 这类错误和认证无关：CASTGC 往往还在有效期内，跑 repair-sso 纯属浪费 45 秒，
    # 还可能把本就不稳的链路压得更慢（2026-12-01 20:00、12-02 00:00 各一次）。
    # 直接让上游「等一会儿再试」，什么都别修。
    if [ "$http_rc" -eq 5 ]; then
      tail -3 "$HTTP_OUT" | sed 's/^/  /'
      echo "RESULT=network 网络层故障（非认证问题），本次跳过，稍后自动重试"
      exit 5
    fi
  if [ "$http_rc" -eq 2 ]; then
    echo "HTTP 认证失效（网关 token 过期）"
  else
    echo "HTTP 路径失败（退出码 ${http_rc}）"
    tail -3 "$HTTP_OUT" | sed 's/^/  /'
  fi

  # 探针确认学工网关是否 503/维护，避免把上游 503 当成认证问题去跑 repair-sso / 浏览器
  if ! njust_probe_xg >/dev/null 2>&1; then
    xg_rc=$?
    if [ "$xg_rc" -eq 4 ]; then
      echo "RESULT=maintenance 学工网关返回 503/维护中，本次跳过（不动日历、不重试）"
      exit 4
    fi
    if [ "$xg_rc" -eq 5 ]; then
      echo "RESULT=network 学工网关网络故障（非认证问题），本次跳过，稍后自动重试"
      exit 5
    fi
  fi

  # ⚠️ 不要在这里直接回退浏览器。
  # 浏览器路径「能成功」会掩盖 token 过期，导致 token 永远不刷新、
  # 于是一直走浏览器（2026-11-23 全天就是这种隐性降级）。
  # 正确做法：先让上游自愈（repair-sso + 重捕 token）再重试 HTTP；
  # 只有上游重试时显式允许（NJUST_ALLOW_BROWSER_FALLBACK=1）才走浏览器兜底。
  if [ "${NJUST_ALLOW_BROWSER_FALLBACK:-0}" != "1" ]; then
    echo "RESULT=need_repair 认证失效，交由上游自愈后重试"
    exit 2
  fi

  echo "回退浏览器路径（兜底）"

  if [ ! -x "$EGO" ]; then
    echo "RESULT=error 找不到 ego-browser: $EGO"
    exit 3
  fi

  open_res="$("$SKILL_DIR/scripts/open-campus-app.sh" "$SPACE" '南理学工+' 'https://xg.njust.edu.cn/courseSchedule/course/list' 2>&1)"

  if printf '%s' "$open_res" | grep -q 'needs_user_login'; then
    echo "RESULT=need_login 南理工统一身份认证已过期，需要人工登录一次校园门户。"
    echo "处理：打开 ego lite，在任务空间「${SPACE}」里完成登录后，重跑本脚本即可。"
    exit 2
  fi
  if ! printf '%s' "$open_res" | grep -q '"status":"ok"'; then
    echo "RESULT=error 打开课表页失败："
    printf '%s\n' "$open_res" | tail -5
    exit 3
  fi

  open_route="$(printf '%s' "$open_res" | sed -n 's/.*"route":"\([a-z]*\)".*/\1/p')"
  open_closed="$(printf '%s' "$open_res" | sed -n 's/.*"closedTabs":\([0-9]*\).*/\1/p')"
  echo "打开课表页：route=${open_route:-?} 回收冗余标签=${open_closed:-0}"

  fetch_res="$("$SKILL_DIR/scripts/fetch-schedule.sh" "$SPACE" "$OUT" "$WEEKS" 2>&1)"
  if [ ! -s "$OUT" ]; then
    echo "RESULT=error 抓取课表失败："
    printf '%s\n' "$fetch_res" | tail -5
    exit 3
  fi
  SOURCE="browser"
  echo "获取: 浏览器（${SPACE}）"
fi
fi

# 4) 与日历比对：相同不动，有差异才替换
#    --extra 是「特定源抓不到但日历里应该有」的事件：
#      data/extra_courses.json  仅学工/浏览器回退时需要（教务主源已包含体育/英语等全部课程）
#      data/study_hall.json     晚自习（自定义时段，任何源都要带上）
#    不带的话它们会被同步逻辑当成多余事件删掉。
EXTRA_ARGS=()
if [ "$SOURCE" != "jw" ] && [ -f "$NJUST_DATA_DIR/extra_courses.json" ]; then
  EXTRA_ARGS+=(--extra "$NJUST_DATA_DIR/extra_courses.json")
fi
if [ -f "$NJUST_DATA_DIR/study_hall.json" ]; then
  EXTRA_ARGS+=(--extra "$NJUST_DATA_DIR/study_hall.json")
fi

# 排除规则（已调课/取消的课，如「工业设计概论 周五」）：必须带上，
# 否则这些课会被同步逻辑按课表数据重新写回日历。
EXCLUDE_ARGS=()
for f in "$NJUST_DATA_DIR/exclusions.json"; do
  [ -f "$f" ] && EXCLUDE_ARGS+=(--exclude "$f")
done

sync_res="$("$PY" "$SKILL_DIR/scripts/sync-schedule-eventkit.py" \
  --sync --json "$OUT" --weeks "$WEEKS" --calendar "$CAL" "${EXTRA_ARGS[@]}" "${EXCLUDE_ARGS[@]}" 2>&1)"
rc=$?

case "$rc" in
  0)
    printf '%s\n' "$sync_res"
    echo "RESULT=nochange 课表与日历一致，未做任何操作。"
    ;;
  10)
    printf '%s\n' "$sync_res"
    echo "RESULT=updated 已按最新课表对齐日历。"
    ;;
  4)
    printf '%s\n' "$sync_res"
    echo "RESULT=maintenance 同步被判为数据不可信，已放弃（未改动日历）"
    exit 4
    ;;
  *)
    printf '%s\n' "$sync_res"
    echo "RESULT=error 同步失败（退出码 ${rc}）"
    exit 3
    ;;
esac
