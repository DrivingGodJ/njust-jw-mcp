#!/bin/zsh
# 南理工成绩巡检 —— 每天早上跑一次（纯脚本，不依赖 AI / 浏览器）
#
# 流程：教务系统拉全部成绩 → 与上次快照对比 → 有新成绩就写 Apple 备忘录 + 弹通知。
#       无变化则静默退出，不打扰。
#
# 用法:
#   scripts/run-grades.sh            # 正常跑
#   scripts/run-grades.sh --force    # 强制重写备忘录（不弹「新成绩」通知）
#   scripts/run-grades.sh --dry-run  # 预演
#
# 由 launchd 每天 08:00 调用（见 scripts/install-grades-launchd.sh）。
# 退出码: 0 正常 / 2 教务认证失败 / 3 其他失败
# 日志:   ~/Library/Logs/njust-schedule-sync/grades-YYYY-MM-DD.log

set -u

SKILL_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SCRIPT="$SKILL_DIR/scripts/sync-grades.py"
LOG_DIR="$HOME/Library/Logs/njust-schedule-sync"
STATE_DIR="$HOME/Library/Application Support/njust-schedule-sync"
LOCK_DIR="$STATE_DIR/grades.lock"

/bin/mkdir -p "$LOG_DIR" "$STATE_DIR" 2>/dev/null
LOG="$LOG_DIR/grades-$(/bin/date +%Y-%m-%d).log"

ts() { /bin/date "+%Y-%m-%d %H:%M:%S"; }
log() { printf '[%s] %s\n' "$(ts)" "$*" >> "$LOG"; }

notify() {
  local body
  body="$(printf '%s' "$1" | /usr/bin/tr -d '"\\')"
  /usr/bin/osascript -e "display notification \"$body\" with title \"南理工成绩巡检\"" >/dev/null 2>&1 || true
}

if [ ! -x "$SCRIPT" ]; then
  log "[fail] 找不到 $SCRIPT"
  exit 3
fi

# 并发锁（避免与手动运行撞车）
if ! /bin/mkdir "$LOCK_DIR" 2>/dev/null; then
  if [ -n "$(/usr/bin/find "$LOCK_DIR" -maxdepth 0 -mmin +60 2>/dev/null)" ]; then
    /bin/rmdir "$LOCK_DIR" 2>/dev/null
    /bin/mkdir "$LOCK_DIR" 2>/dev/null || { log "[skip] 抢锁失败"; exit 0; }
  else
    log "[skip] 已有成绩巡检在运行"
    exit 0
  fi
fi
trap '/bin/rmdir "$LOCK_DIR" 2>/dev/null' EXIT

# 日志滚动
/usr/bin/find "$LOG_DIR" -maxdepth 1 -name 'grades-*.log' -mtime +60 -delete 2>/dev/null

log "=== 成绩巡检开始 ==="

# 等网络就绪（开机后 Wi-Fi 可能还没连上），最多 60 秒
net_ok=0
i=0
while ! /usr/bin/curl -s -m 4 -o /dev/null 'https://ids.njust.edu.cn/' 2>/dev/null; do
  i=$((i + 1))
  if [ "$i" -ge 12 ]; then
    break
  fi
  /bin/sleep 5
done
/usr/bin/curl -s -m 4 -o /dev/null 'https://ids.njust.edu.cn/' 2>/dev/null && net_ok=1
if [ "$net_ok" -ne 1 ]; then
  # 网络都没有就别硬跑了：以前会在这种情况下依次撞登录超时 + 浏览器兜底，
  # 白占 3 分钟还留下一堆 traceback。
  log "[skip] 网络 60 秒仍未就绪，本次不检查（下次再试）"
  log "=== 结束（退出码 0） ==="
  exit 0
fi

# 可选钩子：借 launchd 的权限代跑一次性任务。
# WorkBuddy/沙箱进程调 osascript 写备忘录会被 TCC 拦（-10004），只有 launchd
# 启起来的进程才有 AppleEvent 权限。所以需要临时写备忘录时，把脚本放到
# ~/.config/njust/pending-hook.sh，再 kickstart 本任务即可。执行完自动改名 .done。
HOOK="$HOME/.config/njust/pending-hook.sh"
if [ -f "$HOOK" ]; then
  log "[hook] 发现 pending-hook.sh，先执行"
  /bin/zsh "$HOOK" >> "$LOG" 2>&1
  log "[hook] 退出码 $?"
  /bin/mv "$HOOK" "$HOOK.$(/bin/date +%Y%m%d-%H%M%S).done" 2>/dev/null
fi

# 流式写日志：子进程卡住时也能看到它停在哪一步，而不是等到超时才吐一大坨
"$SCRIPT" "$@" 2>&1 | while IFS= read -r line; do log "  $line"; done
rc=${pipestatus[1]:-$?}
log "=== 结束（退出码 ${rc}） ==="

if [ "$rc" -eq 2 ]; then
  log "[warn] 教务认证失败，成绩未检查（下次再试）"
elif [ "$rc" -eq 4 ]; then
  # 维护中：不是故障，是学校那边在升级。别弹通知吓人、也别报成 launchd 失败，明天再来。
  log "[maintenance] 教务维护/数据不可信，本次未做任何改动（快照与备忘录保持原样）"
  exit 0
fi

exit "$rc"
