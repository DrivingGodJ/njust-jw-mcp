#!/bin/zsh
# 初始化或检查南理工自动化环境（凭据、config.json、data/*.json、CalendarBridge、launchd、MCP 配置）。
#
# 用法:
#   scripts/setup.sh                      # 交互式配置
#   scripts/setup.sh --check              # 只检查状态，不修改任何文件
#   scripts/setup.sh --non-interactive    # 非交互模式（读取 flags / NJUST_* 环境变量）
#
# 选项:
#   --check                  只读检查配置是否完整
#   --non-interactive        不交互提示
#   --student-no <学号>      设置学号（也可用 NJUST_STUDENT_NO）
#   --term-start <YYYY-MM-DD> 学期第 1 周周一（默认 2026-08-24）
#   --calendar <名称>        目标日历名（默认 学习）
#   --ego-space <名称>       ego lite 任务空间名（默认 南理工课表同步）
#   --data-dir <路径>        自定义 data 目录
#   --install-launchd        安装课表与成绩定时任务
#   --skip-launchd           跳过定时任务安装
#   -h, --help               显示帮助
#
# 安全: 密码仅从交互输入或 NJUST_PASSWORD 环境变量读取，绝不作为 CLI 参数、绝不回显或打印。

set -u

source "$(cd "$(dirname "$0")" && pwd)/_common.sh"

CHECK_ONLY=0
NON_INTERACTIVE=0
ARG_STUDENT_NO="${NJUST_STUDENT_NO:-}"
ARG_PASSWORD="${NJUST_PASSWORD:-}"
ARG_TERM_START=""
ARG_CALENDAR=""
ARG_EGO_SPACE=""
ARG_DATA_DIR=""
INSTALL_LAUNCHD=""

while [ $# -gt 0 ]; do
  case "$1" in
    --check) CHECK_ONLY=1; shift ;;
    --non-interactive) NON_INTERACTIVE=1; shift ;;
    --student-no) ARG_STUDENT_NO="${2:-}"; shift 2 ;;
    --term-start) ARG_TERM_START="${2:-}"; shift 2 ;;
    --calendar) ARG_CALENDAR="${2:-}"; shift 2 ;;
    --ego-space) ARG_EGO_SPACE="${2:-}"; shift 2 ;;
    --data-dir) ARG_DATA_DIR="${2:-}"; shift 2 ;;
    --install-launchd) INSTALL_LAUNCHD=1; shift ;;
    --skip-launchd) INSTALL_LAUNCHD=0; shift ;;
    -h|--help)
      sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "未知参数: $1" >&2
      exit 1
      ;;
  esac
done

CFG_DIR="$HOME/.config/njust"
CRED_FILE="$CFG_DIR/credential.json"
CFG_FILE="${NJUST_CONFIG_FILE:-$CFG_DIR/config.json}"
CB_APP="$HOME/Applications/CalendarBridge.app"
CB_SH_PATH="$NJUST_CB_SH"

# 确定 data 初始化目标目录
TARGET_DATA_DIR="$NJUST_DATA_DIR"
if [ -n "$ARG_DATA_DIR" ]; then
  TARGET_DATA_DIR="$ARG_DATA_DIR"
elif [ -z "${NJUST_DATA_DIR:-}" ]; then
  if [ -n "${NJUST_REPO_ROOT:-}" ] && [ -d "$NJUST_REPO_ROOT/data" ]; then
    TARGET_DATA_DIR="$NJUST_REPO_ROOT/data"
  else
    TARGET_DATA_DIR="$CFG_DIR/data"
  fi
fi

if [ "$CHECK_ONLY" -eq 1 ]; then
  ok=1
  echo "=== 南理工自动化环境检查（只读）==="
  if [ -f "$CRED_FILE" ]; then
    perm="$(/usr/bin/stat -f '%Lp' "$CRED_FILE" 2>/dev/null || echo '?')"
    echo "[OK]   credential.json 存在（权限 ${perm}）"
  else
    echo "[MISS] credential.json 缺失（${CRED_FILE}）"
    ok=0
  fi
  if [ -f "$CFG_FILE" ]; then
    echo "[OK]   config.json 存在（${CFG_FILE}）"
  else
    echo "[INFO] config.json 未创建（当前使用环境变量或默认值）"
  fi
  for f in extra_courses.json study_hall.json exclusions.json; do
    if [ -f "$TARGET_DATA_DIR/$f" ]; then
      echo "[OK]   data/$f 存在（$TARGET_DATA_DIR/${f}）"
    else
      echo "[MISS] data/$f 缺失（$TARGET_DATA_DIR/${f}）"
      ok=0
    fi
  done
  if [ -d "$CB_APP" ] && [ -x "$CB_SH_PATH" ]; then
    echo "[OK]   CalendarBridge.app 与 cb.sh 就绪"
  else
    echo "[WARN] CalendarBridge.app 或 cb.sh 未就绪（${CB_APP}）"
  fi
  [ "$ok" -eq 1 ] && exit 0 || exit 1
fi

/bin/mkdir -p "$CFG_DIR" "$TARGET_DATA_DIR"
chmod 700 "$CFG_DIR" 2>/dev/null || true

# 1) 配置 credential.json（不回显、不打印任何密钥或学号）
if [ -z "$ARG_STUDENT_NO" ] && [ -z "$ARG_PASSWORD" ] && [ ! -f "$CRED_FILE" ] && [ "$NON_INTERACTIVE" -eq 0 ]; then
  printf '请输入南理工学号（留空则跳过凭据写入）: '
  IFS= read -r ARG_STUDENT_NO
  if [ -n "$ARG_STUDENT_NO" ]; then
    printf '请输入统一身份认证密码（输入不回显）: '
    IFS= read -rs ARG_PASSWORD
    echo
  fi
elif [ -n "$ARG_STUDENT_NO" ] && [ -z "$ARG_PASSWORD" ] && [ ! -f "$CRED_FILE" ] && [ "$NON_INTERACTIVE" -eq 0 ]; then
  printf '请输入统一身份认证密码（输入不回显）: '
  IFS= read -rs ARG_PASSWORD
  echo
fi

if [ -n "$ARG_STUDENT_NO" ] || [ -n "$ARG_PASSWORD" ]; then
  "$PY" - "$CRED_FILE" "$NJUST_SCRIPTS_DIR" "$ARG_STUDENT_NO" "$ARG_PASSWORD" <<'PYEOF'
import json, os, sys
sys.path.insert(0, sys.argv[2])
import njust_config as cfg

cred_path, stu, pwd = sys.argv[1], sys.argv[3], sys.argv[4]
cur = {}
if os.path.exists(cred_path):
    try:
        cur = json.load(open(cred_path, encoding="utf-8"))
    except Exception:
        cur = {}
if stu:
    cur["studentNo"] = stu
if pwd:
    cur["password"] = pwd
if cur.get("studentNo") and cur.get("password"):
    cfg.atomic_write_json(cred_path, cur, mode=0o600, indent=2)
    print("[OK] 已写入 credential.json（权限 0600）")
else:
    print("[WARN] 学号或密码为空，未写入 credential.json", file=sys.stderr)
PYEOF
elif [ -f "$CRED_FILE" ]; then
  chmod 600 "$CRED_FILE" 2>/dev/null || true
  echo "[OK] 保留现有 credential.json（权限 0600）"
else
  echo "[INFO] 跳过 credential.json（可稍后运行 setup.sh 写入）"
fi

# 2) 配置 config.json
TERM_START_VAL="${ARG_TERM_START:-$NJUST_TERM_START}"
CALENDAR_VAL="${ARG_CALENDAR:-$NJUST_CALENDAR}"
EGO_SPACE_VAL="${ARG_EGO_SPACE:-$NJUST_EGO_SPACE}"

if [ "$NON_INTERACTIVE" -eq 0 ] && [ -z "$ARG_TERM_START" ] && [ -z "$ARG_CALENDAR" ] && [ -z "$ARG_EGO_SPACE" ] && [ ! -f "$CFG_FILE" ]; then
  printf '学期第 1 周周一 [%s]: ' "$TERM_START_VAL"
  IFS= read -r inp
  [ -n "$inp" ] && TERM_START_VAL="$inp"
  printf '目标 iCloud 日历名称 [%s]: ' "$CALENDAR_VAL"
  IFS= read -r inp
  [ -n "$inp" ] && CALENDAR_VAL="$inp"
  printf 'ego lite 任务空间名 [%s]: ' "$EGO_SPACE_VAL"
  IFS= read -r inp
  [ -n "$inp" ] && EGO_SPACE_VAL="$inp"
fi

"$PY" - "$CFG_FILE" "$NJUST_SCRIPTS_DIR" "$TERM_START_VAL" "$CALENDAR_VAL" "$EGO_SPACE_VAL" "$ARG_DATA_DIR" "$NJUST_LAUNCHD_PREFIX" <<'PYEOF'
import json, os, sys
sys.path.insert(0, sys.argv[2])
import njust_config as cfg

cfg_path, term_start, cal, space, data_dir, prefix = sys.argv[1], sys.argv[3], sys.argv[4], sys.argv[5], sys.argv[6], sys.argv[7]
cur = {}
if os.path.exists(cfg_path):
    try:
        cur = json.load(open(cfg_path, encoding="utf-8"))
        if not isinstance(cur, dict):
            cur = {}
    except Exception:
        cur = {}

cur["termStart"] = term_start
cur["calendar"] = cal
cur["egoSpace"] = space
if data_dir:
    cur["dataDir"] = data_dir
if prefix:
    cur["launchdPrefix"] = prefix

cfg.atomic_write_json(cfg_path, cur, mode=0o600, indent=2)
print("[OK] 已更新 config.json: %s" % cfg_path)
PYEOF

# 3) 从 *.json.example 初始化缺失的 data/*.json（绝不覆盖已有数据）
for name in extra_courses.json study_hall.json exclusions.json; do
  dst="$TARGET_DATA_DIR/$name"
  src="$SKILL_DIR/data/$name.example"
  if [ -f "$dst" ]; then
    echo "[OK] 保留现有 $dst"
  elif [ -f "$src" ]; then
    /bin/cp "$src" "$dst"
    echo "[OK] 已从模板初始化 $dst"
  else
    printf '[]\n' > "$dst"
    echo "[OK] 已创建空文件 $dst"
  fi
done

# 4) 检查 CalendarBridge.app
if [ -d "$CB_APP" ] && [ -x "$CB_SH_PATH" ]; then
  echo "[OK] CalendarBridge.app 就绪（${CB_APP}）"
else
  echo "[WARN] 未检测到 CalendarBridge.app 或 cb.sh（预期：$CB_APP / ${CB_SH_PATH}），日历同步暂不可用。"
fi

# 5) 可选安装 launchd 定时任务
if [ -z "$INSTALL_LAUNCHD" ] && [ "$NON_INTERACTIVE" -eq 0 ]; then
  printf '是否现在安装/更新 launchd 定时任务（课表+成绩）? [y/N]: '
  IFS= read -r ans
  case "$ans" in
    y|Y|yes|YES) INSTALL_LAUNCHD=1 ;;
    *) INSTALL_LAUNCHD=0 ;;
  esac
fi

if [ "${INSTALL_LAUNCHD:-0}" -eq 1 ]; then
  echo "--- 安装课表日更任务 ---"
  /bin/zsh "$NJUST_SCRIPTS_DIR/install-launchd.sh" || true
  echo "--- 安装成绩巡检任务 ---"
  /bin/zsh "$NJUST_SCRIPTS_DIR/install-grades-launchd.sh" || true
fi

# 6) 输出即插即用的 MCP 客户端配置片段
MCP_ENTRY=""
if [ -n "${NJUST_REPO_ROOT:-}" ] && [ -f "$NJUST_REPO_ROOT/mcp/index.mjs" ]; then
  MCP_ENTRY="$NJUST_REPO_ROOT/mcp/index.mjs"
elif [ -n "${NJUST_REPO_ROOT:-}" ] && [ -f "$NJUST_REPO_ROOT/index.mjs" ]; then
  MCP_ENTRY="$NJUST_REPO_ROOT/index.mjs"
else
  MCP_ENTRY="/path/to/njust-jw-mcp/mcp/index.mjs"
fi

echo
echo "=== MCP 客户端配置片段（可直接粘贴到 mcpServers） ==="
"$PY" - "$MCP_ENTRY" "$NJUST_SCRIPTS_DIR" <<'PYEOF'
import json, sys
snippet = {
    "njust-jw": {
        "command": "node",
        "args": [sys.argv[1]],
        "env": {
            "NJUST_JW_SCRIPTS": sys.argv[2],
        },
    }
}
print(json.dumps(snippet, ensure_ascii=False, indent=2))
PYEOF
