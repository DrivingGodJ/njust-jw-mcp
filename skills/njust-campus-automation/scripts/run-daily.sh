#!/bin/zsh
# 南理工课表日更 —— 纯脚本版（不依赖任何 AI / Agent 会话）
#
# 流程：抓「本周 + 下周」课表（纯 HTTP）→ 与 iCloud「学习」日历逐条比对。
#       完全相同则什么都不做；有差异才增 / 改 / 删。
#       认证失效时用密码静默重建 CASTGC 并注入 ego lite 后重试。
#
# 用法:
#   scripts/run-daily.sh            # 正常跑；本小时已成功过则直接跳过（幂等）
#   scripts/run-daily.sh --force    # 忽略「本小时已成功」标记，强制跑一次
#
# 由 launchd 定时调用（见 scripts/install-launchd.sh），也可手动跑。
# 退出码: 0 成功（含「学校维护，本轮跳过」）/ 2 需要人工登录 / 3 失败
# 日志:   ~/Library/Logs/njust-schedule-sync/sync-YYYY-MM-DD.log

set -u

source "$(cd "$(dirname "$0")" && pwd)/_common.sh"

LOG_DIR="$HOME/Library/Logs/njust-schedule-sync"
STATE_DIR="$HOME/Library/Application Support/njust-schedule-sync"
LAST_OK="$STATE_DIR/last_ok"
MAINT_UNTIL="$STATE_DIR/maintenance_until"   # 学校维护冷却截止（epoch 秒）
LOCK_DIR="$STATE_DIR/run.lock"
EGO_PROC="ego lite.app/Contents/MacOS/ego lite"

FORCE=0
[ "${1:-}" = "--force" ] && FORCE=1

/bin/mkdir -p "$LOG_DIR" "$STATE_DIR" 2>/dev/null

TODAY="$(/bin/date +%Y-%m-%d)"
HOUR_STAMP="$(/bin/date +%Y-%m-%d-%H)"   # 节流粒度：按小时（每小时检查一次）
LOG="$LOG_DIR/sync-$TODAY.log"

ts() { /bin/date "+%Y-%m-%d %H:%M:%S"; }
log() { printf '[%s] %s\n' "$(ts)" "$*" >> "$LOG"; }

notify() {  # $1=正文 $2=标题
  local body title
  body="$(printf '%s' "$1" | /usr/bin/tr -d '"\\')"
  title="$(printf '%s' "${2:-南理工课表日更}" | /usr/bin/tr -d '"\\')"
  /usr/bin/osascript -e "display notification \"$body\" with title \"$title\"" >/dev/null 2>&1 || true
}

# ---------- 幂等：本小时已经成功同步过就直接跳过 ----------
# （按小时节流，不按天：launchd 每小时触发一次，同一小时内只真正干活一次）
if [ "$FORCE" -eq 0 ] && [ -f "$LAST_OK" ] && [ "$(/bin/cat "$LAST_OK" 2>/dev/null)" = "$HOUR_STAMP" ]; then
  log "[skip] 本小时（${HOUR_STAMP}）已同步成功，跳过本次运行。"
  exit 0
fi

# ---------- 维护冷却：学校说在维护就别每小时去敲门 ----------
# 判过一次维护后写一个 2 小时的截止时间，期间直接跳过。
# 维护中的服务器本来就慢，每小时重试只会让它更慢，也刷不出数据。
if [ "$FORCE" -eq 0 ] && [ -f "$MAINT_UNTIL" ]; then
  now_epoch="$(/bin/date +%s)"
  until_epoch="$(/bin/cat "$MAINT_UNTIL" 2>/dev/null || echo 0)"
  if [ "${until_epoch:-0}" -gt "$now_epoch" ] 2>/dev/null; then
    left=$(( (until_epoch - now_epoch) / 60 ))
    log "[skip] 学校接口维护冷却中（剩余 ${left} 分钟），本次不请求。"
    exit 0
  fi
  /bin/rm -f "$MAINT_UNTIL"
fi

# ---------- 并发锁 ----------
if ! /bin/mkdir "$LOCK_DIR" 2>/dev/null; then
  if [ -n "$(/usr/bin/find "$LOCK_DIR" -maxdepth 0 -mmin +360 2>/dev/null)" ]; then
    log "[warn] 发现超过 6 小时的陈旧锁，清理后继续。"
    /bin/rmdir "$LOCK_DIR" 2>/dev/null
    /bin/mkdir "$LOCK_DIR" 2>/dev/null || { log "[skip] 抢锁失败，退出。"; exit 0; }
  else
    log "[skip] 已有一个同步实例在运行，本次跳过。"
    exit 0
  fi
fi
trap '/bin/rmdir "$LOCK_DIR" 2>/dev/null' EXIT

# ---------- 日志滚动（只清理自己生成的 sync-*.log） ----------
/usr/bin/find "$LOG_DIR" -maxdepth 1 -name 'sync-*.log' -mtime +60 -delete 2>/dev/null

log "=== 开始（第 1 周周一 = ${NJUST_TERM_START}，脚本自动算周次） ==="

# ---------- 0) 等网络就绪 ----------
# 开机 / 登录后 Wi-Fi 常常还没连上，此时直接抓取会误报失败。等最多 60 秒。
net_ok() {
  local url code
  for url in 'https://ids.njust.edu.cn/' 'https://bkjw.njust.edu.cn/' 'https://xg.njust.edu.cn/'; do
    code="$(/usr/bin/curl -s -m 4 -o /dev/null -w '%{http_code}' "$url" 2>/dev/null)"
    if [ -n "$code" ] && [ "$code" != "000" ]; then
      return 0
    fi
  done
  return 1
}
if ! net_ok; then
  log "网络尚未就绪，等待中…"
  i=0
  while [ $i -lt 20 ]; do
    /bin/sleep 3
    if net_ok; then break; fi
    i=$((i + 1))
  done
  if ! net_ok; then
    log "[fail] 等待 60 秒后网络仍不可用，本次跳过（不会写入当天成功标记，下次登录/定时会重试）。"
    exit 3
  fi
  log "网络已就绪。"
fi

# ---------- 1) ego lite：按需启动 ----------
# 正常路径（课表/考试都走纯 HTTP）**不需要浏览器**。
# 只有认证失效需要「用密码重建 CASTGC 再注入浏览器」时，才把 ego lite 拉起来。
ensure_ego() {
  if ! /usr/bin/pgrep -f "$EGO_PROC" >/dev/null 2>&1; then
    log "ego lite 未运行，正在启动（仅自愈时需要）…"
    /usr/bin/open -a "ego lite" >/dev/null 2>&1 || true
    local i=0
    while [ $i -lt 30 ]; do
      /bin/sleep 2
      /usr/bin/pgrep -f "$EGO_PROC" >/dev/null 2>&1 && break
      i=$((i + 1))
    done
    if ! /usr/bin/pgrep -f "$EGO_PROC" >/dev/null 2>&1; then
      log "[fail] 30 秒内未能启动 ego lite。"
      return 3
    fi
  fi

  if [ ! -x "$EGO" ]; then
    log "[fail] 找不到 ego-browser：$EGO"
    return 3
  fi

  local probe probe_out ready i
  probe="$(/usr/bin/mktemp /tmp/njust-probe-XXXXXX.js)"
  /bin/cat > "$probe" <<'JSEOF'
const run = async () => {
  try {
    const spaces = await listTaskSpaces();
    cliLog('READY ' + (spaces || []).length);
  } catch (e) {
    cliLog('NOTREADY ' + (e && e.message));
  }
};
run();
JSEOF
  ready=0
  i=0
  while [ $i -lt 10 ]; do
    probe_out="$("$EGO" nodejs < "$probe" 2>&1 || true)"
    if printf '%s' "$probe_out" | /usr/bin/grep -q '^READY '; then
      ready=1
      break
    fi
    i=$((i + 1))
    /bin/sleep 3
  done
  /bin/rm -f "$probe"
  if [ "$ready" -ne 1 ]; then
    log "[fail] ego lite 未就绪（CDP 无响应）：$probe_out"
    return 3
  fi
  log "ego lite 就绪。"
  return 0
}

SPACE="$NJUST_EGO_SPACE"
REPAIRED=0

# 判定维护后统一收尾：写 2 小时冷却 + 一条通知 + 按正常退出（维护不是我们的故障）。
mark_maintenance() {  # $1=说明
  log "[maintenance] $1；2 小时内不再请求。"
  if /bin/date -v+2H +%s > "$MAINT_UNTIL" 2>/dev/null; then :; else
    echo $(( $(/bin/date +%s) + 7200 )) > "$MAINT_UNTIL"
  fi
  notify "学校系统维护中，课表同步已暂停 2 小时，恢复后自动继续。" "南理工课表日更"
}

# 快速纯 HTTP 探测学工认证网关：仅记录状态，**不再整体退出**。
# 课表主源已改为教务（与学工独立部署），学工挂了课表照跑；考试部分
# 会自己判维护并跳过。这里只保留日志可见性。
# （旧逻辑「学工 503 → 写 2 小时冷却 → 整轮退出」会在学工宕机期间把
#   完全健康的教务课表一起冻住——2026-12-16 调课没进日历就是这个原因。）
if ! njust_probe_xg >/dev/null 2>&1; then
  xg_rc=$?
  if [ "$xg_rc" -eq 4 ]; then
    log "[maintenance] 学工网关 503/维护中（课表与考试均优先走教务，不受学工影响）。"
  elif [ "$xg_rc" -eq 5 ]; then
    log "[network] 学工网关网络层故障（课表与考试均优先走教务，不受学工影响）。"
  fi
fi

# 静默恢复学工 SSO：密码 → CASTGC → 注入浏览器
repair_sso() {
  if ! njust_probe_xg >/dev/null 2>&1; then
    local xg_rc=$?
    if [ "$xg_rc" -eq 4 ]; then
      log "[maintenance] 学工网关维护中，跳过 SSO 自愈与 ego lite 启动。"
      return 4
    fi
    if [ "$xg_rc" -eq 5 ]; then
      log "[network] 学工网关网络故障，跳过 SSO 自愈。"
      return 5
    fi
  fi
  # ① 纯 HTTP 自愈（首选，不启动浏览器）：mint-xg-token.py 会在 CASTGC 失效时
  #    自带 auto-login.py cas 重建，并同时刷新 auth-cache.json / exam-template.json。
  local mint_out mint_rc
  mint_out="$("$PY" "$SKILL_DIR/scripts/mint-xg-token.py" --json 2>&1)"
  mint_rc=$?
  if [ "$mint_rc" -eq 0 ]; then
    log "[ok] 纯 HTTP 自愈成功（已刷新 CAS 与学工令牌，未启动浏览器）。"
    REPAIRED=1
    return 0
  fi
  if [ "$mint_rc" -eq 4 ]; then
    log "[maintenance] 学工网关/CAS 异常，纯 HTTP 自愈中止。"
    return 4
  fi
  log "纯 HTTP 自愈失败（exit=${mint_rc}）。"

  # ② 浏览器兜底：仅在允许且 ego-browser 可用时才启动
  if ! njust_browser_allowed; then
    log "[fail] 纯 HTTP 自愈失败，且浏览器兜底未启用（NJUST_NO_BROWSER=1 或无 ego-browser），不启动浏览器。"
    return 3
  fi
  log "--- repair-sso.sh（浏览器兜底） ---"
  local out rc
  if ! ensure_ego; then
    log "[fail] ego lite 起不来，无法自愈。"
    notify "ego lite 启动失败，SSO 自动恢复未执行。"
    return 3
  fi
  out="$("$SKILL_DIR/scripts/repair-sso.sh" "$SPACE" 2>&1)"
  rc=$?
  printf '%s\n' "$out" | while IFS= read -r line; do log "  $line"; done
  log "--- 结束（退出码 ${rc}） ---"
  if [ "$rc" -ne 0 ]; then
    return "$rc"
  fi

  # ⚠️ SSO 会话恢复 ≠ 网关 token 有效。
  # repair-sso 只把 CASTGC 换成浏览器里的登录态，而网关的 H-Zove-Token 是独立下发的，
  # 必须真的请求一次接口才会刷新。所以这里必须补一步「重捕 token」，
  # 否则会陷入「SSO 一直成功、接口一直 401」的死循环（2026-11-23 全天就是这个状态）。
  log "--- 重捕网关 token ---"
  local cap
  cap="$("$SKILL_DIR/scripts/capture-exam.sh" "$SPACE" 2>&1)"
  log "  capture-exam: $(printf '%s' "$cap" | /usr/bin/tail -1)"
  cap="$("$SKILL_DIR/scripts/capture-auth.sh" "$SPACE" 2>&1)"
  log "  capture-auth: $(printf '%s' "$cap" | /usr/bin/tail -1)"

  REPAIRED=1
  return 0
}

# 考试同步：认证失效时先自愈再重试一次
sync_exams() {
  [ -x "$SKILL_DIR/scripts/sync-exams.py" ] || return 0
  local out rc attempt=1 counts n_created n_deleted
  while :; do
    log "--- sync-exams.py（第 $attempt 次）---"
    out="$("$SKILL_DIR/scripts/sync-exams.py" 2>&1)"
    rc=$?
    printf '%s\n' "$out" | while IFS= read -r line; do log "  $line"; done
    log "--- 结束（退出码 ${rc}） ---"
    if [ "$rc" -eq 0 ]; then
      counts="$(printf '%s\n' "$out" | "$PY" -c 'import json,sys
s=sys.stdin.read()
j=s.rfind("}")
d={}
i=j
while i!=-1 and j!=-1:
  i=s.rfind("{",0,i)
  if i==-1: break
  try:
    d=json.loads(s[i:j+1]); break
  except Exception:
    pass
print("%d %d" % (int(d.get("created") or 0), int(d.get("deleted") or 0)))' 2>/dev/null || echo "0 0")"
      n_created="${counts%% *}"
      n_deleted="${counts#* }"
      if [ "${n_created:-0}" -gt 0 ] 2>/dev/null && [ "${n_deleted:-0}" -gt 0 ] 2>/dev/null; then
        notify "日历新增 ${n_created} 场、删除 ${n_deleted} 场考试安排。"
      elif [ "${n_created:-0}" -gt 0 ] 2>/dev/null; then
        notify "日历新增 ${n_created} 场考试安排。"
      elif [ "${n_deleted:-0}" -gt 0 ] 2>/dev/null; then
        notify "日历删除 ${n_deleted} 场已取消/改期考试安排。"
      fi
      return 0
    fi
    if [ "$rc" -eq 4 ]; then
      # 维护：认证没坏，自愈和重试都是白费，直接把 4 往上抛由调用方决定。
      log "[exam] 接口处于维护/异常状态，不自愈、不重试。"
      return 4
    fi
    if [ "$rc" -eq 2 ] && [ "$attempt" -lt 2 ]; then
      log "[exam] 认证失效，尝试自愈…"
      repair_sso && { attempt=$((attempt + 1)); continue; }
    fi
    log "[exam] 本次跳过考试同步（不影响课表）。"
    return "$rc"
  done
}

# ---------- 1.5) 考试安排同步（纯 HTTP） ----------
# 课表与考试均以教务为主源、学工仅作回退：考试挂了只跳过考试部分，**不挡课表**。
# （旧逻辑「考试判维护 → 整轮退出 + 2 小时冷却」在学工宕机期间会把
#   教务课表一起冻住——2026-12-16 的调课就是这么没进日历的。）
sync_exams
exams_rc=$?
if [ "$exams_rc" -eq 4 ]; then
  log "[exam] 考试接口维护/异常，本轮跳过考试同步（课表照常走教务）。"
fi

# ---------- 2) 课表同步（纯 HTTP；失效才起浏览器自愈后重试） ----------
attempt=1
while :; do
  log "--- sync-week.sh 输出（第 $attempt 次） ---"
  # 第 1 轮禁止浏览器兜底：逼出 token 过期，交给 repair_sso 一并修复。
  # 第 2 轮（自愈已跑过）才允许回退浏览器，作为最后兜底。
  if [ "$attempt" -ge 2 ] && njust_browser_allowed; then export NJUST_ALLOW_BROWSER_FALLBACK=1; fi
  sync_out="$("$SKILL_DIR/scripts/sync-week.sh" 2>&1)"
  sync_rc=$?
  printf '%s\n' "$sync_out" | while IFS= read -r line; do log "  $line"; done
  log "--- 结束（退出码 ${sync_rc}） ---"

  result="$(printf '%s\n' "$sync_out" | /usr/bin/sed -n 's/^RESULT=\([a-z_]*\).*/\1/p' | /usr/bin/tail -1)"
  [ -z "$result" ] && result="error"

  case "$result" in
    nochange|updated)
      /bin/rm -f "$MAINT_UNTIL"   # 恢复正常，清掉维护冷却
      break ;;
    maintenance)
      # 学校在维护：不自愈（密码登录也没用）、不回退浏览器（会更慢更乱）、
      # 更不让空数据进同步逻辑（那会把日历删光）。写 2 小时冷却后退出。
      mark_maintenance "学校接口维护中，本轮放弃"
      break ;;
    network)
      # 网络抖动（TLS 中断 / 连接重置）：认证没坏，跑 repair_sso 只会白等 45 秒，
      # 还可能把本就不稳的链路压得更慢。什么都不修，下个整点自然重试。
      log "[network] 网络层故障（非认证问题），本轮不自愈、不重试，下个整点再来。"
      break ;;
  esac
  [ "$attempt" -ge 2 ] && break

  log "[$result] 尝试静默自愈（密码 → CASTGC → 注入浏览器）…"
  repair_sso
  repair_rc=$?
  if [ "$repair_rc" -eq 0 ]; then
    log "自愈成功，重试课表同步。"
    attempt=$((attempt + 1))
  elif [ "$repair_rc" -eq 4 ]; then
    result="maintenance"
    mark_maintenance "学工网关返回 503/维护中，本轮放弃"
    break
  elif [ "$repair_rc" -eq 5 ]; then
    result="network"
    log "[network] 学工网关网络故障，本轮不自愈、不重试，下个整点再来。"
    break
  else
    log "自愈失败，不再重试。"
    break
  fi
done

# 自愈过就再跑一次考试同步（先前可能因 401 跳过）
if [ "$REPAIRED" -eq 1 ]; then
  sync_exams || true
fi

case "$result" in
  nochange)
    printf '%s' "$HOUR_STAMP" > "$LAST_OK"
    log "[ok] 课表与日历一致，未做任何操作。"
    exit 0
    ;;
  updated)
    printf '%s' "$HOUR_STAMP" > "$LAST_OK"
    detail="$(printf '%s\n' "$sync_out" | /usr/bin/sed -n 's/^\[sync\] 检测到 \([0-9]*\) 处差异.*/\1/p' | /usr/bin/tail -1)"
    log "[ok] 已按最新课表对齐日历（${detail:-若干} 处差异）。"
    notify "已对齐日历：${detail:-若干} 处差异（本周+下周）。"
    exit 0
    ;;
  need_login)
    log "[need_login] SSO 过期且自动恢复失败，需要人工登录一次。"
    log "  处理：打开 ego lite → 任务空间「${SPACE}」→ 完成登录 → 重跑 scripts/run-daily.sh --force"
    notify "校园 SSO 已过期，自动恢复失败，请在 ego lite 里登录一次。"
    exit 2
    ;;
  maintenance)
    # 已经在循环里写了冷却并弹过通知，这里只补一条日志，按「正常跳过」退出，
    # 不要报成 error —— 维护不是我们的故障，也不该触发失败告警。
    log "[maintenance] 学校系统维护中，本轮正常跳过（日历与快照均未改动）。"
    exit 0
    ;;
  network)
    # 网络抖动同样不是故障：一次没连上不代表坏了，下个整点大概率就好。
    # 不写冷却（整点节流本身就是间隔），也不弹通知（半夜弹窗最烦人）。
    log "[network] 网络层故障，本轮正常跳过（日历与快照均未改动），下个整点自动重试。"
    exit 0
    ;;
  *)
    log "[error] 同步失败："
    printf '%s\n' "$sync_out" | /usr/bin/tail -8 >> "$LOG"
    notify "课表同步失败，详情见 $LOG"
    exit 3
    ;;
esac
