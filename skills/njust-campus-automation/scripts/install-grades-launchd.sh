#!/bin/zsh
# 安装/更新「成绩巡检」定时任务：每天早上 08:00 检查一次教务成绩，
# 有新成绩就写 Apple 备忘录 + 弹通知。
#
# 用法:
#   scripts/install-grades-launchd.sh            # 默认每天 08:00
#   scripts/install-grades-launchd.sh 7 30       # 改成 07:30
#   scripts/install-grades-launchd.sh --dry-run  # 只打印 plist 与摘要，不写文件、不载入
#   scripts/install-grades-launchd.sh --status   # 查看任务是否已载入（只读）
#
# 说明:
#   - 与课程表任务（<prefix>.njust-schedule-sync）是两个独立任务，互不影响
#   - 默认 prefix = com.$(id -un)，可用 NJUST_LAUNCHD_PREFIX 覆盖
#   - 纯 HTTP + auto-login，不需要浏览器；只有备忘录写入走 osascript
#   - RunAtLoad=true：每次登录补跑一次（当天已成功会由快照判断，不会重复弹通知）

set -u

_EXPLICIT_NJUST_PYTHON="${NJUST_PYTHON:-}"
source "$(cd "$(dirname "$0")" && pwd)/_common.sh"

PLIST_PY="$PY"
if [ -z "$_EXPLICIT_NJUST_PYTHON" ]; then
  PLIST_PY="/usr/bin/python3"
else
  case "$PY" in
    */.workbuddy/binaries/*) PLIST_PY="/usr/bin/python3" ;;
  esac
fi

NJUST_LAUNCHD_PREFIX="${NJUST_LAUNCHD_PREFIX:-com.$(id -un)}"
LABEL="${NJUST_LAUNCHD_PREFIX}.njust-grades-sync"
RUNNER="$SKILL_DIR/scripts/run-grades.sh"
PLIST_DIR="$HOME/Library/LaunchAgents"
PLIST="$PLIST_DIR/$LABEL.plist"
LOG_DIR="$HOME/Library/Logs/njust-schedule-sync"
UID_NUM="$(/usr/bin/id -u)"

DRY_RUN=0
STATUS_ONLY=0
POS_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --status) STATUS_ONLY=1; shift ;;
    -h|--help)
      sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    -*)
      echo "未知参数: $1" >&2
      exit 2
      ;;
    *) POS_ARGS+=("$1"); shift ;;
  esac
done

if [ "$STATUS_ONLY" -eq 1 ]; then
  printf '%-8s %s\n' "任务名" "$LABEL"
  printf '%-8s %s (%s)\n' "plist" "$PLIST" "$([ -f "$PLIST" ] && echo 存在 || echo 缺失)"
  if /bin/launchctl print "gui/$UID_NUM/$LABEL" >/dev/null 2>&1; then
    printf '%-8s %s\n' "状态" "已载入"
    /bin/launchctl print "gui/$UID_NUM/$LABEL" 2>/dev/null | /usr/bin/grep -E 'state|program|runs|last exit' | /usr/bin/head -8 || true
  else
    printf '%-8s %s\n' "状态" "未载入"
  fi
  exit 0
fi

HOUR="${POS_ARGS[1]:-8}"
MINUTE="${POS_ARGS[2]:-0}"
HOUR="${HOUR#0}"; MINUTE="${MINUTE#0}"
HOUR="${HOUR:-0}"; MINUTE="${MINUTE:-0}"

if [ ! -x "$RUNNER" ]; then
  echo "找不到可执行的 $RUNNER" >&2
  exit 1
fi

PLIST_CONTENT="$(/bin/cat <<PLISTEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/zsh</string>
        <string>$RUNNER</string>
    </array>
    <key>WorkingDirectory</key>
    <string>$HOME</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
        <key>HOME</key>
        <string>$HOME</string>
        <key>LANG</key>
        <string>zh_CN.UTF-8</string>
        <key>NJUST_PYTHON</key>
        <string>$PLIST_PY</string>
    </dict>
    <key>LimitLoadToSessionType</key>
    <string>Aqua</string>
    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key>
        <integer>$HOUR</integer>
        <key>Minute</key>
        <integer>$MINUTE</integer>
    </dict>
    <key>RunAtLoad</key>
    <true/>
    <key>StandardOutPath</key>
    <string>$LOG_DIR/grades-launchd.out.log</string>
    <key>StandardErrorPath</key>
    <string>$LOG_DIR/grades-launchd.err.log</string>
</dict>
</plist>
PLISTEOF
)"

if [ "$DRY_RUN" -eq 1 ]; then
  printf '[dry-run] 任务名: %s\n' "$LABEL"
  printf '[dry-run] 触发:   %02d:%02d 每天\n' "$((10#$HOUR))" "$((10#$MINUTE))"
  printf '[dry-run] plist:  %s\n\n' "$PLIST"
  printf '%s\n' "$PLIST_CONTENT"
  exit 0
fi

/bin/mkdir -p "$PLIST_DIR" "$LOG_DIR"
printf '%s\n' "$PLIST_CONTENT" > "$PLIST"
/usr/bin/plutil -lint "$PLIST" >/dev/null || { echo "plist 格式校验失败" >&2; exit 1; }

# 先探测：当前环境到底能不能往 launchd 域里写。
# 受限环境（Agent 沙箱等）里 bootstrap 一定返回 EIO 5，但 bootout 却能成功——
# 所以绝不能在探测之前先 bootout，否则会把已经生效的任务卸掉且装不回去。
PROBE_LABEL="${NJUST_LAUNCHD_PREFIX}.launchd-probe"
PROBE_PLIST="$(/usr/bin/mktemp /tmp/launchd-probe-XXXXXX.plist)"
cat > "$PROBE_PLIST" <<PROBEEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>$PROBE_LABEL</string>
    <key>ProgramArguments</key><array><string>/usr/bin/true</string></array>
</dict>
</plist>
PROBEEOF

CAN_LOAD=0
if /bin/launchctl bootstrap "gui/$UID_NUM" "$PROBE_PLIST" >/dev/null 2>&1; then
  CAN_LOAD=1
  /bin/launchctl bootout "gui/$UID_NUM/$PROBE_LABEL" >/dev/null 2>&1 || true
fi
/bin/rm -f "$PROBE_PLIST"

LOADED=0
STALE=0
if [ "$CAN_LOAD" -eq 1 ]; then
  /bin/launchctl bootout "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 || true
  if /bin/launchctl bootstrap "gui/$UID_NUM" "$PLIST" >/dev/null 2>&1; then
    LOADED=1
  elif /bin/launchctl load -w "$PLIST" >/dev/null 2>&1; then
    LOADED=1
  fi
  if [ "$LOADED" -eq 1 ] && ! /bin/launchctl print "gui/$UID_NUM/$LABEL" >/dev/null 2>&1; then
    LOADED=0
  fi
else
  # 无权写入 launchd 域：只落 plist，不动任何已载入的任务
  if /bin/launchctl print "gui/$UID_NUM/$LABEL" >/dev/null 2>&1; then
    LOADED=1
    STALE=1
  fi
fi

printf '%-8s %s\n' "任务名" "$LABEL"
printf '%-8s %s\n' "执行" "$RUNNER"
printf '%-8s %02d:%02d 每天，另加「每次登录后」补跑一次\n' "触发" "$((10#$HOUR))" "$((10#$MINUTE))"
printf '%-8s %s\n' "日志" "$LOG_DIR/grades-*.log"
printf '%-8s %s\n' "plist" "$PLIST"
echo

if [ "$LOADED" -eq 1 ] && [ "$STALE" -eq 0 ]; then
  printf '%-8s %s\n' "状态" "已载入并生效"
  echo
  /bin/launchctl print "gui/$UID_NUM/$LABEL" 2>/dev/null | /usr/bin/grep -E 'state|program|runs|last exit' | /usr/bin/head -8 || true
elif [ "$LOADED" -eq 1 ] && [ "$STALE" -eq 1 ]; then
  printf '%-8s %s\n' "状态" "任务在跑，但仍是旧配置——新 plist 需要重载才生效"
  echo
  echo "当前环境无权写入 launchd 域，请在「终端」里跑这几条重载："
  echo "     launchctl bootout gui/$UID_NUM/$LABEL"
  echo "     launchctl bootstrap gui/$UID_NUM \"$PLIST\""
else
  printf '%-8s %s\n' "状态" "plist 已就位，但当前环境无权写入 launchd 域（bootstrap 返回 EIO）"
  echo
  echo "任务暂时不会自动生效。二选一激活："
  echo
  echo "  a) 在本机「终端」里跑一次这条命令，立刻生效："
  echo "     launchctl bootstrap gui/$UID_NUM \"$PLIST\""
  echo
  echo "  b) 不着急的话：~/Library/LaunchAgents 里的任务会在下次登录 / 重启时由 launchd 自动载入。"
  echo
  echo "  验证是否生效："
  echo "     launchctl print gui/$UID_NUM/$LABEL | head -20"
  echo
  echo "  想立刻试跑一次："
  echo "     launchctl kickstart -k gui/$UID_NUM/$LABEL"
fi
