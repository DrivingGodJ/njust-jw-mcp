#!/bin/zsh
# 学工（xg）SSO 会话自愈 —— 用密码链路重建 CASTGC，再注入浏览器
#
# 场景：课表/考试的浏览器会话过期（run-daily.sh 报 need_login）时自动跑，
#       避免每天都要人工在 ego lite 里点一次登录。
#
# 链路：credential.json 密码 → auto-login.py cas → 新 CASTGC
#       → CDP Network.setCookie 注入 .njust.edu.cn → 访问 xg/sso → 会话恢复
#
# 用法: scripts/repair-sso.sh ['任务空间名']
# 退出码: 0 修好了 / 2 需要人工介入（密码变更、CAS 改版）/ 3 其他失败
#
# 安全：CASTGC 只写 /tmp 下 600 临时文件，用完即删；不打印任何 token。

set -u

source "$(cd "$(dirname "$0")" && pwd)/_common.sh"

SPACE="${1:-$NJUST_EGO_SPACE}"
CASTGC_FILE="$(mktemp /tmp/njust-castgc-XXXXXX)"
chmod 600 "$CASTGC_FILE"
trap 'rm -f "$CASTGC_FILE"' EXIT

log() { printf '[repair-sso] %s\n' "$*"; }

# 快速纯 HTTP 探针：若学工网关本身 503/维护，SSO 自愈与浏览器重捕均无效，直接返回 4
if ! njust_probe_xg >/dev/null 2>&1; then
  xg_rc=$?
  if [ "$xg_rc" -eq 4 ]; then
    log "学工网关返回 503/维护中，跳过 SSO 自愈（退出码 4）"
    exit 4
  fi
  if [ "$xg_rc" -eq 5 ]; then
    log "学工网关网络故障，跳过 SSO 自愈（退出码 5）"
    exit 5
  fi
fi

[ -x "$EGO" ] || { log "找不到 ego-browser：$EGO"; exit 3; }
[ -f "$SKILL_DIR/scripts/credential.json" ] || [ -f "$HOME/.config/njust/credential.json" ] \
  || { log "缺少凭据 credential.json，无法自愈"; exit 2; }

# ---------- 1) 重建 CASTGC ----------
log "重建 CASTGC…"
cas_out="$("$PY" "$SKILL_DIR/scripts/auto-login.py" cas 2>&1)"
cas_rc=$?
printf '%s\n' "$cas_out" | /usr/bin/sed 's/^/  /'
if [ "$cas_rc" -ne 0 ]; then
  case "$cas_rc" in
    2) log "需要人工介入（密码可能已变更 / CAS 改版）"; exit 2 ;;
    *) log "auto-login 失败（退出码 ${cas_rc}）"; exit 3 ;;
  esac
fi

# ---------- 2) 取出 CASTGC ----------
/usr/bin/python3 - "$CASTGC_FILE" <<'PY' || { log "未能从租约里解析出 CASTGC"; exit 3; }
import os, re, sys
p = os.path.expanduser('~/.config/njust/cas-jar.txt')
raw = open(p, encoding='utf-8', errors='replace').read()
m = re.search(r'CASTGC\s+(\S+)', raw)
if not m:
    sys.exit(1)
open(sys.argv[1], 'w').write(m.group(1))
PY

# ---------- 3) 注入浏览器并验证 ----------
log "注入浏览器（任务空间：${SPACE}）…"
JS="$(mktemp /tmp/njust-repair-XXXXXX.js)"
trap 'rm -f "$CASTGC_FILE" "$JS"' EXIT
{
  echo "const config = {"
  echo "  space: $(printf '%s' "$SPACE" | /usr/bin/python3 -c 'import json,sys;print(json.dumps(sys.stdin.read()))'),"
  echo "  castgcFile: $(printf '%s' "$CASTGC_FILE" | /usr/bin/python3 -c 'import json,sys;print(json.dumps(sys.stdin.read()))')"
  echo "};"
  cat "$SKILL_DIR/scripts/repair-sso.js"
} > "$JS"

out="$("$EGO" nodejs < "$JS" 2>&1)"
printf '%s\n' "$out" | /usr/bin/sed 's/^/  /'

if printf '%s' "$out" | /usr/bin/grep -q "ERR_STILL_LOGGED_OUT"; then
  log "注入后仍是未登录状态"; exit 2
fi
if ! printf '%s' "$out" | /usr/bin/grep -q '"loggedIn":true'; then
  log "未确认登录成功"; exit 3
fi

log "SSO 会话已恢复"
exit 0
