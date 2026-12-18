#!/usr/bin/env python3
"""Shared configuration, data-dir resolution, maintenance detection, and atomic I/O
for njust-campus-automation scripts.
"""

from datetime import date, datetime
import getpass
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

CONFIG_DIR = os.path.expanduser("~/.config/njust")
DEFAULT_TERM_START = "2026-08-24"
DEFAULT_MAX_WEEK = 21
DEFAULT_CALENDAR = "学习"
DEFAULT_EGO_SPACE = "南理工课表同步"
DEFAULT_JW_SPACE = "南理工教务读课表"
DEFAULT_ENROLL_YEAR = 2026
DEFAULT_CURRENT_TERM = "2026-2027-1"
DEFAULT_CB_SH = os.path.expanduser("~/.workbuddy/mcp-servers/local-calendar/cb.sh")

XG_GATEWAY_PROBE_URL = "https://xg.njust.edu.cn/gateway/xg-agg-pc/cas/login"

HTTP_TIMEOUT = 25
PROBE_TIMEOUT = 8
AUTO_LOGIN_TIMEOUT = 90
BROWSER_CAPTURE_TIMEOUT = 60
SUBPROCESS_TIMEOUT = 180

# Shared maintenance / outage pattern across xg, bkjw, and gateway HTTP probes.
# Avoid matching bare "502"/"503"/"504" so classroom numbers (e.g. B503) in HTML
# never trigger false maintenance positives.
MAINT_PAT = re.compile(
    r"系统维护|维护中|系统升级|正在维护|暂停服务|暂停访问|暂时无法|无法访问|"
    r"服务不可用|系统繁忙|数据库(?:连接|维护)|请稍后(?:再)?(?:试|访问)|"
    r"Service\s+(?:Temporarily\s+)?Unavailable|Bad\s*Gateway|Gateway\s*Time-?out|"
    r"Internal\s*Server\s*Error|An\s+error\s+occurred|currently\s+unavailable|"
    r"<title>[^<]*\b(?:502|503|504)\b|\b(?:502|503|504)\s+(?:Bad|Service|Gateway|Error)\b|"
    r"maintenance|upgrading",
    re.I,
)


class AuthFail(Exception):
    """Authentication / session / token failure (exit code 2)."""


class ServiceDown(Exception):
    """Upstream maintenance or unreliable data (exit code 4)."""


class NetworkDown(Exception):
    """Transport-layer / TLS / timeout failure (exit code 5)."""


def get_config_file():
    return os.path.expanduser(
        os.environ.get("NJUST_CONFIG_FILE") or os.path.join(CONFIG_DIR, "config.json")
    )


def load_config():
    path = get_config_file()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_setting(env_names, config_keys=(), default=""):
    for name in env_names:
        val = os.environ.get(name)
        if val is not None and val != "":
            return val
    cfg = load_config()
    for key in config_keys:
        val = cfg.get(key)
        if val is not None and val != "":
            return str(val)
    return default


def get_term_start():
    return get_setting(("NJUST_TERM_START",), ("termStart", "term_start"), DEFAULT_TERM_START)


def get_term_start_date():
    raw = get_term_start()
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        return date(2026, 8, 24)


def get_max_week():
    raw = get_setting(("NJUST_MAX_WEEK",), ("maxWeek", "max_week"), str(DEFAULT_MAX_WEEK))
    try:
        return max(1, int(raw))
    except ValueError:
        return DEFAULT_MAX_WEEK


def get_calendar():
    return get_setting(
        ("NJUST_CALENDAR", "NJUST_SYNC_CALENDAR"),
        ("calendar",),
        DEFAULT_CALENDAR,
    )


def get_ego_space():
    return get_setting(
        ("NJUST_EGO_SPACE", "NJUST_SYNC_SPACE"),
        ("egoSpace", "ego_space"),
        DEFAULT_EGO_SPACE,
    )


def get_jw_space():
    return get_setting(
        ("NJUST_JW_SPACE",),
        ("jwSpace", "jw_space"),
        DEFAULT_JW_SPACE,
    )


def get_launchd_prefix():
    # 用真实 uid 反查用户名，而不是 getpass.getuser()：
    # getpass 优先读环境变量 LOGNAME/USER，在 Agent 沙箱里 USER 可能是 root，
    # 导致算出 com.root.<label> 与真实安装的 com.<uid名>.<label> 对不上。
    try:
        import pwd
        default_prefix = "com.%s" % pwd.getpwuid(os.getuid()).pw_name
    except Exception:
        default_prefix = "com.%s" % getpass.getuser()
    return get_setting(
        ("NJUST_LAUNCHD_PREFIX",),
        ("launchdPrefix", "launchd_prefix"),
        default_prefix,
    )


def get_cb_sh():
    configured = get_setting(("NJUST_CB_SH", "CB_SH"), ("cbSh", "cb_sh"), "")
    if configured:
        return os.path.expanduser(configured)
    local_cb = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cb.sh")
    if os.path.isfile(local_cb) and os.access(local_cb, os.X_OK):
        return local_cb
    return os.path.expanduser(DEFAULT_CB_SH)


def get_enroll_year():
    raw = get_setting(
        ("NJUST_ENROLL_YEAR",),
        ("enrollYear", "enroll_year"),
        str(DEFAULT_ENROLL_YEAR),
    )
    try:
        return int(raw)
    except ValueError:
        return DEFAULT_ENROLL_YEAR


def get_current_term():
    return get_setting(
        ("NJUST_CURRENT_TERM",),
        ("currentTerm", "current_term"),
        DEFAULT_CURRENT_TERM,
    )


def _has_real_json(directory):
    if not directory or not os.path.isdir(directory):
        return False
    try:
        for name in os.listdir(directory):
            if name.endswith(".json") and not name.endswith(".example.json"):
                if os.path.isfile(os.path.join(directory, name)):
                    return True
    except OSError:
        return False
    return False


def get_repo_root(skill_dir=None):
    if skill_dir is None:
        skill_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    skill_dir = os.path.abspath(skill_dir)
    parent = os.path.dirname(skill_dir)
    if (
        os.path.basename(skill_dir) == "njust-campus-automation"
        and os.path.basename(parent) == "skills"
    ):
        return os.path.dirname(parent)
    return ""


def resolve_data_dir(skill_dir=None):
    """Resolve data directory with fallback order:
    1. $NJUST_DATA_DIR (or config.json dataDir)
    2. $SKILL_DIR/data (only if populated with real .json, not just *.example.json)
    3. $REPO_ROOT/data (when inside skills/njust-campus-automation/scripts/)
    4. ~/.config/njust/data
    """
    env_dir = get_setting(("NJUST_DATA_DIR",), ("dataDir", "data_dir"), "")
    if env_dir:
        return os.path.expanduser(env_dir)

    if skill_dir is None:
        skill_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    skill_dir = os.path.abspath(skill_dir)

    skill_data = os.path.join(skill_dir, "data")
    if _has_real_json(skill_data):
        return skill_data

    user_data = os.path.expanduser(os.path.join(CONFIG_DIR, "data"))
    repo_root = get_repo_root(skill_dir)
    if repo_root:
        repo_data = os.path.join(repo_root, "data")
        if _has_real_json(repo_data):
            return repo_data
        if _has_real_json(user_data):
            return user_data
        if os.path.isdir(repo_data):
            return repo_data

    return user_data


def atomic_write_text(path, content, mode=0o600):
    path = os.path.expanduser(path)
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    if os.path.abspath(parent).startswith(os.path.abspath(os.path.expanduser(CONFIG_DIR))):
        try:
            os.chmod(os.path.expanduser(CONFIG_DIR), 0o700)
        except OSError:
            pass
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


def atomic_write_json(path, data, mode=0o600, indent=1):
    atomic_write_text(
        path,
        json.dumps(data, ensure_ascii=False, indent=indent),
        mode=mode,
    )


def match_maintenance(text):
    if not text:
        return None
    m = MAINT_PAT.search(text)
    return m.group(0) if m else None


def classify_http_response(status, body=""):
    """Classify an HTTP response into 'ok', 'auth', or 'maintenance'."""
    if status in (401, 403):
        return "auth"
    if status >= 500 or status == 429:
        return "maintenance"
    if match_maintenance(body):
        return "maintenance"
    return "ok"


def probe_xg_gateway(url=XG_GATEWAY_PROBE_URL, timeout=PROBE_TIMEOUT):
    """Fast pure-HTTP probe against xg auth gateway to catch nginx 503 before ego-lite.

    Returns (status_kind, http_code, detail) where status_kind is
    'ok', 'maintenance', or 'network'.
    """
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json,text/html,*/*"},
        method="GET",
    )
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            status = resp.status
            body = resp.read(8192).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        status = e.code
        body = e.read(8192).decode("utf-8", "replace")
        if status in (502, 503, 504, 429):
            return "maintenance", status, "HTTP %d" % status
        try:
            payload = json.loads(body)
            msg = str(payload.get("message") or payload.get("msg") or "")
            hit = match_maintenance(msg)
            if hit:
                return "maintenance", status, hit
            if status >= 500:
                return "ok", status, "json-error"
        except ValueError:
            hit = match_maintenance(body)
            if hit or status >= 500:
                return "maintenance", status, hit or ("HTTP %d" % status)
        return "ok", status, ""
    except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError, OSError) as e:
        return "network", 0, str(getattr(e, "reason", None) or e)

    try:
        payload = json.loads(body)
        msg = str(payload.get("message") or payload.get("msg") or "")
        hit = match_maintenance(msg)
        if hit:
            return "maintenance", status, hit
    except ValueError:
        hit = match_maintenance(body)
        if hit:
            return "maintenance", status, hit
    return "ok", status, ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def no_redirect_opener():
    """不跟随重定向：学工网关 token 失效时会 302 到 error.njust.edu.cn 统一错误页，
    跟随过去只会拿到一张看似「维护」的 200 页面，误导成维护。"""
    return urllib.request.build_opener(
        _NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))


def no_browser():
    """NJUST_NO_BROWSER=1 时一律不启动浏览器兜底。"""
    return os.environ.get("NJUST_NO_BROWSER", "0") == "1"


def mint_xg_http(copy_default_to=None, default_name="auth-cache.json"):
    """纯 HTTP 铸学工 token（mint-xg-token.py；CASTGC 失效时它自带 auto-login 重建）。

    返回退出码：0 成功 / 3 认证失败 / 4 学校侧异常 / 其他失败。
    copy_default_to：自定义缓存路径与默认不同时，把刷新后的默认缓存复制过去（0600）。
    """
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mint-xg-token.py")
    if not os.path.exists(script):
        return 1
    try:
        r = subprocess.run([sys.executable, script], capture_output=True, text=True, timeout=180)
    except Exception:
        return 1
    if r.returncode == 0 and copy_default_to:
        src = os.path.join(CONFIG_DIR, default_name)
        dst = os.path.expanduser(copy_default_to)
        if os.path.abspath(src) != os.path.abspath(dst) and os.path.exists(src):
            shutil.copyfile(src, dst)
            os.chmod(dst, 0o600)
    return r.returncode


def _cli():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "env"
    if cmd == "data-dir":
        print(resolve_data_dir())
        return 0
    if cmd == "probe-xg":
        kind, code, detail = probe_xg_gateway()
        if kind == "maintenance":
            sys.stderr.write("xg gateway maintenance (%s %s)\n" % (code, detail))
            return 4
        if kind == "network":
            sys.stderr.write("xg gateway network error (%s)\n" % detail)
            return 5
        return 0
    if cmd == "env":
        out = {
            "NJUST_TERM_START": get_term_start(),
            "NJUST_MAX_WEEK": get_max_week(),
            "NJUST_CALENDAR": get_calendar(),
            "NJUST_EGO_SPACE": get_ego_space(),
            "NJUST_JW_SPACE": get_jw_space(),
            "NJUST_DATA_DIR": resolve_data_dir(),
            "NJUST_LAUNCHD_PREFIX": get_launchd_prefix(),
            "NJUST_CB_SH": get_cb_sh(),
            "REPO_ROOT": get_repo_root(),
        }
        print(json.dumps(out, ensure_ascii=False))
        return 0
    sys.stderr.write("Unknown command: %s\n" % cmd)
    return 1


if __name__ == "__main__":
    sys.exit(_cli())
