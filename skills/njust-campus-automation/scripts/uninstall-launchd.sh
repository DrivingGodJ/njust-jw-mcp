#!/bin/zsh
# 卸载 launchd 定时任务（默认卸载课表日更，可选 --grades 或 --all；不动脚本与日历数据）。
#
# 用法:
#   scripts/uninstall-launchd.sh            # 卸载课表定时任务，保留 plist 备份
#   scripts/uninstall-launchd.sh --grades   # 卸载成绩巡检定时任务
#   scripts/uninstall-launchd.sh --all      # 卸载全部（课表 + 成绩）
#   scripts/uninstall-launchd.sh --purge    # 连同 plist 一起删掉（可与 --grades/--all 组合）
#   scripts/uninstall-launchd.sh --dry-run  # 仅打印将要卸载/备份/删除的对象，不做任何修改
#   scripts/uninstall-launchd.sh --status   # 查看目标任务的 launchd 载入状态与 plist 存在性（只读）
#   scripts/uninstall-launchd.sh -h|--help  # 显示帮助

set -u

for arg in "$@"; do
  case "$arg" in
    -h|--help)
      sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    --purge|--grades|--all|--dry-run|--status) ;;
    *)
      echo "未知参数: ${arg}（可用 --grades / --all / --purge / --dry-run / --status / --help）" >&2
      exit 2
      ;;
  esac
done

source "$(cd "$(dirname "$0")" && pwd)/_common.sh"

NJUST_LAUNCHD_PREFIX="${NJUST_LAUNCHD_PREFIX:-com.$(id -un)}"
UID_NUM="$(/usr/bin/id -u)"

PURGE=0
DRY_RUN=0
STATUS_ONLY=0
TARGETS=("${NJUST_LAUNCHD_PREFIX}.njust-schedule-sync")
for arg in "$@"; do
  case "$arg" in
    --purge) PURGE=1 ;;
    --dry-run) DRY_RUN=1 ;;
    --status) STATUS_ONLY=1 ;;
    --grades) TARGETS=("${NJUST_LAUNCHD_PREFIX}.njust-grades-sync") ;;
    --all) TARGETS=("${NJUST_LAUNCHD_PREFIX}.njust-schedule-sync" "${NJUST_LAUNCHD_PREFIX}.njust-grades-sync") ;;
  esac
done

if [ "$STATUS_ONLY" -eq 1 ]; then
  for LABEL in "${TARGETS[@]}"; do
    PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
    if /bin/launchctl print "gui/$UID_NUM/$LABEL" >/dev/null 2>&1; then
      LOADED_STATE="已载入"
    else
      LOADED_STATE="未载入"
    fi
    if [ -f "$PLIST" ]; then
      PLIST_STATE="存在 ($PLIST)"
    elif [ -f "$PLIST.disabled" ]; then
      PLIST_STATE="缺失（存在备份 $PLIST.disabled）"
    else
      PLIST_STATE="缺失 ($PLIST)"
    fi
    printf '%-38s 状态=%s  plist=%s\n' "$LABEL" "$LOADED_STATE" "$PLIST_STATE"
  done
  exit 0
fi

if [ "$DRY_RUN" -eq 1 ]; then
  for LABEL in "${TARGETS[@]}"; do
    PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
    if /bin/launchctl print "gui/$UID_NUM/$LABEL" >/dev/null 2>&1; then
      LOAD_NOTE="当前已载入"
    else
      LOAD_NOTE="当前未载入"
    fi
    echo "[dry-run] 将卸载 launchd 任务：$LABEL（$LOAD_NOTE）"
    if [ "$PURGE" -eq 1 ]; then
      if [ -f "$PLIST" ]; then
        echo "[dry-run] 将删除 plist：$PLIST"
      else
        echo "[dry-run] plist 不存在，无需删除：$PLIST"
      fi
    else
      if [ -f "$PLIST" ]; then
        echo "[dry-run] 将备份 plist：$PLIST -> $PLIST.disabled"
      else
        echo "[dry-run] plist 不存在，无需备份：$PLIST"
      fi
    fi
  done
  exit 0
fi

for LABEL in "${TARGETS[@]}"; do
  PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
  /bin/launchctl bootout "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 \
    || /bin/launchctl unload "$PLIST" >/dev/null 2>&1 \
    || true

  if [ "$PURGE" -eq 1 ]; then
    [ -f "$PLIST" ] && /bin/rm -f "$PLIST" && echo "已删除 $PLIST"
  else
    [ -f "$PLIST" ] && /bin/mv "$PLIST" "$PLIST.disabled" && echo "已停用，plist 备份在 $PLIST.disabled"
  fi
  echo "定时任务已卸载：$LABEL"
done

echo "（日志仍保留在 ~/Library/Logs/njust-schedule-sync/，日历事件不受影响。）"
