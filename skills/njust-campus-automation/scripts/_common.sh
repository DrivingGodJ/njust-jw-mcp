# Shared shell helper for njust-campus-automation (compatible with zsh and bash).
# Source from any script in skills/njust-campus-automation/scripts/:
#   source "$(cd "$(dirname "$0")" && pwd)/_common.sh"

if [ -n "${BASH_VERSION:-}" ]; then
  _NJUST_COMMON_FILE="${BASH_SOURCE[0]}"
elif [ -n "${ZSH_VERSION:-}" ]; then
  _NJUST_COMMON_FILE="${(%):-%x}"
else
  _NJUST_COMMON_FILE="$0"
fi

NJUST_SCRIPTS_DIR="$(cd "$(dirname "$_NJUST_COMMON_FILE")" && pwd)"
SKILL_DIR="$(cd "$NJUST_SCRIPTS_DIR/.." && pwd)"

if [ -z "${NJUST_PYTHON:-}" ]; then
  if command -v python3 >/dev/null 2>&1; then
    NJUST_PYTHON="$(command -v python3)"
  else
    NJUST_PYTHON="/usr/bin/python3"
  fi
fi
PY="$NJUST_PYTHON"

if [ -z "${EGO_BROWSER_BIN:-}" ] || [ ! -x "${EGO_BROWSER_BIN:-}" ]; then
  if command -v ego-browser >/dev/null 2>&1; then
    EGO_BROWSER_BIN="$(command -v ego-browser)"
  elif [ -x "$HOME/.local/bin/ego-browser" ]; then
    EGO_BROWSER_BIN="$HOME/.local/bin/ego-browser"
  else
    EGO_BROWSER_BIN="$HOME/.local/bin/ego-browser"
  fi
fi
EGO="$EGO_BROWSER_BIN"
export EGO_BROWSER_BIN

# Resolve settings from env -> ~/.config/njust/config.json -> defaults.
_njust_load_env() {
  local line key val
  while IFS= read -r line; do
    key="${line%%=*}"
    val="${line#*=}"
    case "$key" in
      NJUST_TERM_START) NJUST_TERM_START="$val" ;;
      NJUST_MAX_WEEK) NJUST_MAX_WEEK="$val" ;;
      NJUST_CALENDAR) NJUST_CALENDAR="$val" ;;
      NJUST_EGO_SPACE) NJUST_EGO_SPACE="$val" ;;
      NJUST_JW_SPACE) NJUST_JW_SPACE="$val" ;;
      NJUST_DATA_DIR) NJUST_DATA_DIR="$val" ;;
      NJUST_LAUNCHD_PREFIX) NJUST_LAUNCHD_PREFIX="$val" ;;
      NJUST_CB_SH) NJUST_CB_SH="$val" ;;
      NJUST_REPO_ROOT) NJUST_REPO_ROOT="$val" ;;
    esac
  done < <("$PY" - "$NJUST_SCRIPTS_DIR" <<'PYEOF'
import os, sys
sys.path.insert(0, sys.argv[1])
import njust_config as cfg
vals = [
    ("NJUST_TERM_START", cfg.get_term_start()),
    ("NJUST_MAX_WEEK", str(cfg.get_max_week())),
    ("NJUST_CALENDAR", cfg.get_calendar()),
    ("NJUST_EGO_SPACE", cfg.get_ego_space()),
    ("NJUST_JW_SPACE", cfg.get_jw_space()),
    ("NJUST_DATA_DIR", cfg.resolve_data_dir()),
    ("NJUST_LAUNCHD_PREFIX", cfg.get_launchd_prefix()),
    ("NJUST_CB_SH", cfg.get_cb_sh()),
    ("NJUST_REPO_ROOT", cfg.get_repo_root()),
]
for k, v in vals:
    print("%s=%s" % (k, str(v).replace("\n", " ")))
PYEOF
)
}

_njust_load_env

export NJUST_TERM_START="${NJUST_TERM_START:-2026-08-24}"
export NJUST_MAX_WEEK="${NJUST_MAX_WEEK:-21}"
export NJUST_CALENDAR="${NJUST_CALENDAR:-学习}"
export NJUST_EGO_SPACE="${NJUST_EGO_SPACE:-南理工课表同步}"
export NJUST_JW_SPACE="${NJUST_JW_SPACE:-南理工教务读课表}"
export NJUST_DATA_DIR="${NJUST_DATA_DIR:-$HOME/.config/njust/data}"
export NJUST_LAUNCHD_PREFIX="${NJUST_LAUNCHD_PREFIX:-com.$(id -un)}"
if [ -z "${NJUST_CB_SH:-}" ]; then
  if [ -x "$NJUST_SCRIPTS_DIR/cb.sh" ]; then
    NJUST_CB_SH="$NJUST_SCRIPTS_DIR/cb.sh"
  else
    NJUST_CB_SH="$HOME/.workbuddy/mcp-servers/local-calendar/cb.sh"
  fi
fi
export NJUST_CB_SH

njust_abs_path() {
  case "$1" in
    /*) printf '%s' "$1" ;;
    *) printf '%s/%s' "$(pwd)" "$1" ;;
  esac
}

njust_json_str() {
  "$PY" -c 'import json,sys;print(json.dumps(sys.stdin.read()))'
}

njust_probe_xg() {
  "$PY" "$NJUST_SCRIPTS_DIR/njust_config.py" probe-xg
}

# 纯 HTTP 铸学工 token（无需浏览器）：mint-xg-token.py 会同时刷新 auth-cache.json
# 与 exam-template.json（CASTGC 失效时自带 auto-login.py cas 重建）。
# 用法: njust_mint_http <默认缓存文件名> <目标输出路径>；返回 mint 的退出码（0 成功 / 3 认证 / 4 维护）。
njust_mint_http() {
  local name="$1" out="$2" rc=0
  local src="$HOME/.config/njust/$name"
  "$PY" "$NJUST_SCRIPTS_DIR/mint-xg-token.py" >/dev/null 2>&1 || rc=$?
  if [ "$rc" -ne 0 ]; then
    return "$rc"
  fi
  if [ "$out" != "$src" ] && [ -f "$src" ]; then
    cp "$src" "$out" && chmod 600 "$out"
  fi
  return 0
}

# 是否允许启动浏览器兜底：NJUST_NO_BROWSER=1 或没有 ego-browser 时一律不启。
njust_browser_allowed() {
  [ "${NJUST_NO_BROWSER:-0}" != "1" ] && [ -x "${EGO:-}" ]
}
