#!/bin/zsh
# 非破坏性只读诊断：检查依赖、~/.config/njust/* 权限与新鲜度、学校服务连通性、
# launchd 状态、最新同步/成绩日志（含隐性浏览器降级检测）、以及 data/*.json 合法性。
#
# 用法:
#   scripts/doctor.sh              # 人类可读报告（含线上连通性探测）
#   scripts/doctor.sh --offline    # 跳过网络探测（适合离线 / CI）
#   scripts/doctor.sh --json       # 输出结构化 JSON 报告
#   scripts/doctor.sh --offline --json
#
# 安全: 只检查文件存在性、权限与时间戳，绝不读取或打印密码、cookie、token 或学号。

set -u

source "$(cd "$(dirname "$0")" && pwd)/_common.sh"

JSON_MODE=0
OFFLINE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --json) JSON_MODE=1; shift ;;
    --offline) OFFLINE=1; shift ;;
    -h|--help)
      sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "未知参数: $1" >&2
      exit 1
      ;;
  esac
done

exec "$PY" - "$NJUST_SCRIPTS_DIR" "$SKILL_DIR" "$NJUST_DATA_DIR" "$NJUST_LAUNCHD_PREFIX" "$EGO" "$NJUST_CB_SH" "$JSON_MODE" "$OFFLINE" <<'PYEOF'
import datetime
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

scripts_dir, skill_dir, data_dir, launchd_prefix, ego_bin, cb_sh, json_flag, offline_flag = sys.argv[1:9]
json_mode = json_flag == "1"
offline = offline_flag == "1"

sys.path.insert(0, scripts_dir)
import njust_config as cfg  # noqa: E402

HOME = os.path.expanduser("~")
CFG_DIR = os.path.expanduser("~/.config/njust")
LOG_DIR = os.path.expanduser("~/Library/Logs/njust-schedule-sync")
STATE_DIR = os.path.expanduser("~/Library/Application Support/njust-schedule-sync")
CB_APP = os.path.expanduser("~/Applications/CalendarBridge.app")


def cmd_version(bin_path, args):
    if not bin_path or not os.path.exists(bin_path):
        return None
    try:
        r = subprocess.run([bin_path] + args, capture_output=True, text=True, timeout=5)
        out = (r.stdout or r.stderr or "").strip().splitlines()
        return out[0] if out else ""
    except Exception:
        return None


node_bin = shutil.which("node") or ""
openssl_bin = shutil.which("openssl") or ""
py_bin = sys.executable

deps = {
    "node": {"ok": bool(node_bin), "path": node_bin, "version": cmd_version(node_bin, ["-v"])},
    "python3": {"ok": bool(py_bin), "path": py_bin, "version": sys.version.split()[0]},
    "openssl": {"ok": bool(openssl_bin), "path": openssl_bin},
    "egoBrowser": {"ok": bool(ego_bin and os.access(ego_bin, os.X_OK)), "path": ego_bin},
    "calendarBridge": {
        "ok": os.path.isdir(CB_APP) and os.access(cb_sh, os.X_OK),
        "appExists": os.path.isdir(CB_APP),
        "cbShExists": os.access(cb_sh, os.X_OK),
        "appPath": CB_APP,
        "cbShPath": cb_sh,
    },
}

TRACKED_CFG_FILES = [
    ("credential.json", True),
    ("config.json", True),
    ("cas-jar.txt", True),
    ("jw-cookie.json", True),
    ("auth-cache.json", True),
    ("exam-template.json", True),
    ("plan-cache.json", True),
    ("grades-snapshot.json", False),
    ("grades-state.json", False),
    ("schedule-event-map.json", False),
    ("zhtw-menu.json", True),
]

config_files = {}
now = time.time()
for fname, must_be_secret in TRACKED_CFG_FILES:
    p = os.path.join(CFG_DIR, fname)
    if not os.path.exists(p):
        config_files[fname] = {"exists": False}
        continue
    st = os.stat(p)
    mode_oct = oct(st.st_mode & 0o777)[2:].zfill(4)
    perm_int = st.st_mode & 0o777
    secure = (perm_int & 0o077) == 0
    mtime_iso = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    config_files[fname] = {
        "exists": True,
        "mode": mode_oct,
        "securePerms": secure if must_be_secret else True,
        "size": st.st_size,
        "mtime": mtime_iso,
        "ageHours": round((now - st.st_mtime) / 3600.0, 2),
    }


def probe_url(url, timeout=6):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}, method="GET")
    ctx = ssl.create_default_context()
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            code = r.status
            body = r.read(4096).decode("utf-8", "replace")
            hit = cfg.match_maintenance(body)
            st = "maintenance" if hit else "ok"
            return {"status": st, "httpCode": code, "ms": round((time.time() - t0) * 1000), "detail": hit or ""}
    except urllib.error.HTTPError as e:
        body = e.read(4096).decode("utf-8", "replace")
        hit = cfg.match_maintenance(body)
        st = "maintenance" if (e.code >= 500 or e.code == 429 or hit) else "ok"
        return {"status": st, "httpCode": e.code, "ms": round((time.time() - t0) * 1000), "detail": hit or ""}
    except Exception as e:
        return {"status": "network", "httpCode": 0, "ms": round((time.time() - t0) * 1000), "detail": str(e)[:120]}


if offline:
    connectivity = {"skipped": True}
else:
    xg_kind, xg_code, xg_detail = cfg.probe_xg_gateway()
    connectivity = {
        "skipped": False,
        "cas": probe_url("https://ids.njust.edu.cn/authserver/login"),
        "bkjw": probe_url("https://bkjw.njust.edu.cn/njlgdx/framework/main.jsp"),
        "xgGateway": {"status": xg_kind, "httpCode": xg_code, "detail": xg_detail},
        "zhtw": probe_url("https://zhtw.njust.edu.cn/"),
    }


def check_launchd(suffix):
    label = "%s.%s" % (launchd_prefix, suffix)
    plist = os.path.join(HOME, "Library", "LaunchAgents", label + ".plist")
    uid = os.getuid()
    loaded = False
    try:
        r = subprocess.run(
            ["/bin/launchctl", "print", "gui/%d/%s" % (uid, label)],
            capture_output=True, text=True, timeout=5,
        )
        loaded = r.returncode == 0
    except Exception:
        loaded = False
    return {"label": label, "plistExists": os.path.exists(plist), "loaded": loaded}


launchd_status = {
    "prefix": launchd_prefix,
    "schedule": check_launchd("njust-schedule-sync"),
    "grades": check_launchd("njust-grades-sync"),
}


def inspect_latest_log(prefix_name):
    if not os.path.isdir(LOG_DIR):
        return {"exists": False}
    pat = re.compile(r"^%s\d{4}-\d{2}-\d{2}\.log$" % re.escape(prefix_name))
    files = sorted(f for f in os.listdir(LOG_DIR) if pat.match(f))
    if not files:
        return {"exists": False}
    latest = os.path.join(LOG_DIR, files[-1])
    try:
        lines = open(latest, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        return {"exists": False}
    result_lines = [ln for ln in lines if "RESULT=" in ln]
    last_result = result_lines[-1].strip() if result_lines else ""
    status_tags = [
        ln for ln in lines
        if any(tag in ln for tag in ("[ok]", "[maintenance]", "[network]", "[need_login]", "[error]", "[skip]", "结束（退出码"))
    ]
    browser_fallbacks = sum(1 for ln in lines if "获取: 浏览器" in ln)
    return {
        "exists": True,
        "file": latest,
        "lastResultLine": last_result,
        "lastSummaryLine": status_tags[-1].strip() if status_tags else "",
        "browserFallbackCount": browser_fallbacks,
    }


maint_left = 0
maint_file = os.path.join(STATE_DIR, "maintenance_until")
if os.path.exists(maint_file):
    try:
        until = int(open(maint_file).read().strip() or "0")
        if until > now:
            maint_left = round((until - now) / 60)
    except Exception:
        pass

logs_info = {
    "logDir": LOG_DIR,
    "sync": inspect_latest_log("sync-"),
    "grades": inspect_latest_log("grades-"),
    "maintenanceCooldownMinutes": maint_left,
}

data_files = {}
for fname in ("extra_courses.json", "study_hall.json", "exclusions.json"):
    p = os.path.join(data_dir, fname)
    if not os.path.exists(p):
        data_files[fname] = {"exists": False, "path": p}
        continue
    try:
        obj = json.load(open(p, encoding="utf-8"))
        data_files[fname] = {
            "exists": True,
            "path": p,
            "validJson": True,
            "count": len(obj) if isinstance(obj, (list, dict)) else None,
        }
    except Exception as e:
        data_files[fname] = {"exists": True, "path": p, "validJson": False, "error": str(e)}

overall = "ok"
if (not offline and connectivity.get("xgGateway", {}).get("status") == "maintenance") or maint_left > 0:
    overall = "maintenance"
elif (
    not deps["python3"]["ok"]
    or not config_files["credential.json"]["exists"]
    or any(v.get("exists") and not v.get("securePerms", True) for v in config_files.values())
    or any(v.get("exists") and not v.get("validJson", True) for v in data_files.values())
    or logs_info["sync"].get("browserFallbackCount", 0) > 0
):
    overall = "warn"

report = {
    "overall": overall,
    "mode": "offline" if offline else "online",
    "paths": {
        "skillDir": skill_dir,
        "scriptsDir": scripts_dir,
        "dataDir": data_dir,
        "configDir": CFG_DIR,
    },
    "dependencies": deps,
    "configFiles": config_files,
    "connectivity": connectivity,
    "launchd": launchd_status,
    "logs": logs_info,
    "dataFiles": data_files,
}

if json_mode:
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0)

print("=== 南理工自动化诊断 (doctor) [%s] overall=%s ===" % (report["mode"], overall))
print("路径: skill=%s | data=%s" % (skill_dir, data_dir))
print("\n[依赖]")
for k, v in deps.items():
    print("  %-15s %s %s" % (k, "OK" if v["ok"] else "MISS", v.get("version") or v.get("path") or ""))

print("\n[~/.config/njust 文件]")
for fname, info in config_files.items():
    if not info["exists"]:
        print("  %-24s 缺失" % fname)
    else:
        perm_warn = "" if info["securePerms"] else " [权限过宽! 建议 0600]"
        print("  %-24s 存在 mode=%s age=%.1fh%s" % (fname, info["mode"], info["ageHours"], perm_warn))

print("\n[连通性]")
if offline:
    print("  已跳过（--offline）")
else:
    for name in ("cas", "bkjw", "xgGateway", "zhtw"):
        r = connectivity[name]
        print("  %-12s %-11s HTTP=%s %s" % (name, r["status"], r["httpCode"], r["detail"]))

print("\n[launchd]")
for k in ("schedule", "grades"):
    j = launchd_status[k]
    print("  %-10s %-36s plist=%s loaded=%s" % (k, j["label"], j["plistExists"], j["loaded"]))

print("\n[日志与降级检测]")
if logs_info["sync"].get("exists"):
    s = logs_info["sync"]
    print("  最新课表日志: %s" % s["file"])
    if s["lastResultLine"]:
        print("    RESULT: %s" % s["lastResultLine"])
    elif s["lastSummaryLine"]:
        print("    摘要:   %s" % s["lastSummaryLine"])
    if s["browserFallbackCount"] > 0:
        print("    [WARN] 检测到 %d 次隐性浏览器降级（「获取: 浏览器」）" % s["browserFallbackCount"])
else:
    print("  最新课表日志: 无")
if logs_info["grades"].get("exists"):
    g = logs_info["grades"]
    print("  最新成绩日志: %s (%s)" % (g["file"], g["lastSummaryLine"] or "-"))
else:
    print("  最新成绩日志: 无")
if maint_left > 0:
    print("  维护冷却剩余: %d 分钟" % maint_left)

print("\n[data/*.json]")
for fname, info in data_files.items():
    if not info["exists"]:
        print("  %-20s 缺失（%s）" % (fname, info["path"]))
    elif info["validJson"]:
        print("  %-20s 有效（%s 条）" % (fname, info["count"]))
    else:
        print("  %-20s 无效 JSON: %s" % (fname, info["error"]))
PYEOF
