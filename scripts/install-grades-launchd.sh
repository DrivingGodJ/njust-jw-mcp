#!/bin/zsh
# 安装/更新「成绩巡检」定时任务：每天早上 08:00 检查一次教务成绩，
# 有新成绩就写 Apple 备忘录 + 弹通知。
#
# 用法:
#   scripts/install-grades-launchd.sh        # 默认每天 08:00
#   scripts/install-grades-launchd.sh 7 30   # 改成 07:30
#
# 说明:
#   - 与课程表任务（com.drivinggodj.njust-schedule-sync）是两个独立任务，互不影响
#   - 纯 HTTP + auto-login，不需要浏览器；只有备忘录写入走 osascript
#   - RunAtLoad=true：每次登录补跑一次（当天已成功会由快照判断，不会重复弹通知）

set -u

LABEL="com.drivinggodj.njust-grades-sync"
SKILL_DIR="$(cd "$(dirname "$0")/.." && pwd)"
RUNNER="$SKILL_DIR/scripts/run-grades.sh"
PLIST_DIR="$HOME/Library/LaunchAgents"
PLIST="$PLIST_DIR/$LABEL.plist"
LOG_DIR="$HOME/Library/Logs/njust-schedule-sync"

HOUR="${1:-8}"
MINUTE="${2:-0}"
HOUR="${HOUR#0}"; MINUTE="${MINUTE#0}"
HOUR="${HOUR:-0}"; MINUTE="${MINUTE:-0}"

if [ ! -x "$RUNNER" ]; then
  echo "找不到可执行的 $RUNNER" >&2
  exit 1
fi

/bin/mkdir -p "$PLIST_DIR" "$LOG_DIR"

/bin/cat > "$PLIST" <<PLISTEOF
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
        <string>$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
        <key>HOME</key>
        <string>$HOME</string>
        <key>LANG</key>
        <string>zh_CN.UTF-8</string>
        <key>NJUST_PYTHON</key>
        <string>/usr/bin/python3</string>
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

/usr/bin/plutil -lint "$PLIST" >/dev/null || { echo "plist 格式校验失败" >&2; exit 1; }

UID_NUM="$(/usr/bin/id -u)"

PROBE_LABEL="com.drivinggodj.launchd-probe"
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
  /bin/launchctl print "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 && LOADED=1
fi

printf '%-8s %s\n' "任务名" "$LABEL"
printf '%-8s %s\n' "执行" "$RUNNER"
printf '%-8s %02d:%02d 每天，另加「每次登录后」补跑一次\n' "触发" "$((10#$HOUR))" "$((10#$MINUTE))"
printf '%-8s %s\n' "日志" "$LOG_DIR/grades-*.log"
printf '%-8s %s\n' "plist" "$PLIST"
echo

if [ "$LOADED" -eq 1 ]; then
  printf '%-8s %s\n' "状态" "已载入并生效"
else
  printf '%-8s %s\n' "状态" "plist 已就位，但当前环境无权写入 launchd 域"
  echo
  echo "在「终端」里跑一次让它立刻生效（不跑也行：下次登录会自动载入）："
  echo "     launchctl bootstrap gui/$UID_NUM \"$PLIST\""
  echo
  echo "  立刻试跑："
  echo "     launchctl kickstart -k gui/$UID_NUM/$LABEL"
fi
