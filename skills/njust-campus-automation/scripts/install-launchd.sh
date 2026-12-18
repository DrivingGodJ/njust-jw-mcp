#!/bin/zsh
# 安装/更新 launchd 定时任务：按小时检查课表 + 考试，写「学习」日历（纯脚本，不经 AI），
# 并在每次登录 / 开机后补跑一次。
#
# 用法:
#   scripts/install-launchd.sh            # 默认：每小时整点一次（推荐）
#   scripts/install-launchd.sh hourly     # 同上，显式写法
#   scripts/install-launchd.sh 8 30       # 改成每天 08:30 一次（旧行为）
#   scripts/install-launchd.sh --dry-run  # 只打印 plist 与摘要，不写文件、不载入
#   scripts/install-launchd.sh --status   # 查看任务是否已载入（只读）
#
# 说明:
#   - 写入 ~/Library/LaunchAgents/<prefix>.njust-schedule-sync.plist
#     （默认 prefix = com.$(id -un)，可用 NJUST_LAUNCHD_PREFIX 覆盖）
#   - 载入到当前用户的 GUI 会话（gui/<uid>），因此可以启动/驱动 ego lite
#   - 若计划时刻 Mac 正在睡眠，launchd 会在唤醒后补跑（StartCalendarInterval 语义）
#   - RunAtLoad=true：每次登录（含开机后首次登录）也跑一次，补上关机期间漏掉的那次
#   - 同一个小时内只会真正干活一次（run-daily.sh 按小时节流），sleep/wake 反复触发不会重复折腾日历
#   - 真正干活的是 scripts/run-daily.sh；本脚本只负责登记定时
#   - 注意：必须放在 ~/Library/LaunchAgents（登录时启动）。要驱动 ego lite 就需要有图形会话，
#     所以用不到开机即跑（登录前）的 LaunchDaemon——那个环境里 open -a 起不来浏览器。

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
LABEL="${NJUST_LAUNCHD_PREFIX}.njust-schedule-sync"
RUNNER="$SKILL_DIR/scripts/run-daily.sh"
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
      sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    --hourly|hourly) POS_ARGS+=("hourly"); shift ;;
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

# ---------- 解析模式 ----------
MODE="hourly"
HOUR=7
MINUTE=0
if [ ${#POS_ARGS[@]} -ge 2 ] && [ "${POS_ARGS[1]:-}" != "hourly" ] && [ "${POS_ARGS[1]:-}" != "--hourly" ]; then
  MODE="daily"
  HOUR="${POS_ARGS[1]#0}"; MINUTE="${POS_ARGS[2]#0}"
  HOUR="${HOUR:-0}"; MINUTE="${MINUTE:-0}"
fi

if [ ! -x "$RUNNER" ]; then
  echo "找不到可执行的 $RUNNER" >&2
  exit 1
fi

if [ "$MODE" = "hourly" ]; then
  # 只给 Minute、不给 Hour → launchd 语义为「每小时的第 Minute 分钟」
  SCHEDULE_XML='    <key>StartCalendarInterval</key>
    <dict>
        <key>Minute</key>
        <integer>0</integer>
    </dict>'
  SCHEDULE_HUMAN="每小时整点"
else
  SCHEDULE_XML="    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key>
        <integer>$HOUR</integer>
        <key>Minute</key>
        <integer>$MINUTE</integer>
    </dict>"
  SCHEDULE_HUMAN="$(printf '%02d:%02d 每天' "$((10#$HOUR))" "$((10#$MINUTE))")"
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
$SCHEDULE_XML
    <key>RunAtLoad</key>
    <true/>
    <key>StandardOutPath</key>
    <string>$LOG_DIR/launchd.out.log</string>
    <key>StandardErrorPath</key>
    <string>$LOG_DIR/launchd.err.log</string>
</dict>
</plist>
PLISTEOF
)"

if [ "$DRY_RUN" -eq 1 ]; then
  printf '[dry-run] 任务名: %s\n' "$LABEL"
  printf '[dry-run] 触发:   %s\n' "$SCHEDULE_HUMAN"
  printf '[dry-run] plist:  %s\n\n' "$PLIST"
  printf '%s\n' "$PLIST_CONTENT"
  exit 0
fi

/bin/mkdir -p "$PLIST_DIR" "$LOG_DIR"
printf '%s\n' "$PLIST_CONTENT" > "$PLIST"
/usr/bin/plutil -lint "$PLIST" >/dev/null || { echo "plist 格式校验失败" >&2; exit 1; }

# 先探测：当前环境到底能不能往 launchd 域里写。
# 受限环境（Agent 沙箱等）里 bootstrap 一定返回 EIO 5，但 bootout 却能成功——
# 所以绝不能在探测之前先 bootout，否则会把已经生效的任务卸掉且装不回去（踩过）。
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
  # 正常路径：替换旧版本
  /bin/launchctl bootout "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 || true
  if /bin/launchctl bootstrap "gui/$UID_NUM" "$PLIST" >/dev/null 2>&1; then
    LOADED=1
  elif /bin/launchctl load -w "$PLIST" >/dev/null 2>&1; then
    LOADED=1
  fi
  # 上面两个命令可能"看起来成功"其实没载入，用 print 复核
  if [ "$LOADED" -eq 1 ] && ! /bin/launchctl print "gui/$UID_NUM/$LABEL" >/dev/null 2>&1; then
    LOADED=0
  fi
else
  # 无权写入 launchd 域：只落 plist，不动任何已载入的任务
  if /bin/launchctl print "gui/$UID_NUM/$LABEL" >/dev/null 2>&1; then
    LOADED=1   # 之前已载入，仍在生效
    STALE=1    # 但用的是旧配置，本次改动没生效
  fi
fi

printf '%-8s %s\n' "任务名" "$LABEL"
printf '%-8s %s\n' "执行" "$RUNNER"
printf '%-8s %s，另加「每次登录/开机后」补跑一次\n' "触发" "$SCHEDULE_HUMAN"
printf '%-8s %s\n' "日志" "$LOG_DIR"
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
