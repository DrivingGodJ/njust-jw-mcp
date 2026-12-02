#!/bin/zsh
# 卸载课表日更的 launchd 定时任务（不动脚本本身，也不动日历数据）。
#
# 用法:
#   scripts/uninstall-launchd.sh          # 卸载定时任务，保留 plist 备份
#   scripts/uninstall-launchd.sh --purge  # 连同 plist 一起删掉

set -u

LABEL="com.drivinggodj.njust-schedule-sync"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
UID_NUM="$(/usr/bin/id -u)"

/bin/launchctl bootout "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 \
  || /bin/launchctl unload "$PLIST" >/dev/null 2>&1 \
  || true

if [ "${1:-}" = "--purge" ]; then
  [ -f "$PLIST" ] && /bin/rm -f "$PLIST" && echo "已删除 $PLIST"
else
  [ -f "$PLIST" ] && /bin/mv "$PLIST" "$PLIST.disabled" && echo "已停用，plist 备份在 $PLIST.disabled"
fi

echo "定时任务已卸载：$LABEL"
echo "（日志仍保留在 ~/Library/Logs/njust-schedule-sync/，日历事件不受影响。）"
