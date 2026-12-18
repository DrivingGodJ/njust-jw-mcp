#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""纯 HTTP 铸学工网关 token（浏览器捕获失败时的回退）。

链路（全程无需浏览器）：
    cas-jar.txt 的 CASTGC（auto-login.py 维护，30 天）
      → GET ids.njust.edu.cn/authserver/login?service=https://xg.njust.edu.cn/sso
          302 Location 里取 ST
      → POST /gateway/xg-agg-pc/cas/login?ticket=ST
          必须带 H-Zove-ClientType: 0、H-Zove-Source: 20100、H-Zove-TenantId: XG
          （旧的 H-Zove-ClientType: pc 会颁出 576 字符残缺 token，调用业务接口 302 跳错误页）
      → POST /gateway/xg-agg-pc/user/checkUserAndGetUserLevel
      → POST /gateway/xg-agg-pc/user/enterHall
          绑定用户身份作用域（userStateLevel / departNo / userType）
      → data.token（608 字符，课表/考试共用）写入 auth-cache.json 并同步刷新 exam-template.json

用法:
    python3 mint-xg-token.py            # 铸 token 并更新 auth-cache.json（及已存在的 exam-template.json）
    python3 mint-xg-token.py --json     # 机器可读结果（stdout，不含 token 明文）

退出码:
    0 成功；3 认证失败（CASTGC 缺失/失效，需先跑 auto-login.py cas）；
    4 学校服务端异常（网关不可达/返回错误）；1 参数或其他错误。

安全：token 只写入 600 权限文件，不打印、不进日志。
"""

import http.cookiejar
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import njust_config as cfg  # noqa: E402

CFG = os.path.expanduser(os.environ.get("NJUST_CFG_DIR") or "~/.config/njust")
JAR = os.path.join(CFG, "cas-jar.txt")
CACHE = os.path.join(CFG, "auth-cache.json")
EXAM_TPL = os.path.join(CFG, "exam-template.json")

CAS_LOGIN = os.environ.get("NJUST_CAS_LOGIN_URL") or "https://ids.njust.edu.cn/authserver/login"
SERVICE = os.environ.get("NJUST_XG_SERVICE") or "https://xg.njust.edu.cn/sso"
GW_BASE = (os.environ.get("NJUST_XG_GW_BASE") or "https://xg.njust.edu.cn/gateway/xg-agg-pc").rstrip("/")
GW_LOGIN = "%s/cas/login" % GW_BASE
GW_USER_LEVEL = "%s/user/checkUserAndGetUserLevel" % GW_BASE
GW_ENTER_HALL = "%s/user/enterHall" % GW_BASE
APP_KEY_SCHEDULE = "zovecenter-saip-xg-app-course-schedule"
SCHEDULE_URL = ("https://xg.njust.edu.cn/gateway/"
                "zovecenter-saip-xg-app-course-schedule/schedule/list-by-student")
EXAM_URL = ("https://xg.njust.edu.cn/gateway/"
            "zovecenter-saip-xg-app-course-schedule/examSchedule/list-by-student")

ST_PAT = re.compile(r"ticket=(ST-[A-Za-z0-9-]+)")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")


class AuthFail(Exception):
    pass


class ServiceDown(Exception):
    pass


def log(msg):
    sys.stderr.write("%s\n" % msg)


def load_jar():
    jar = http.cookiejar.MozillaCookieJar(JAR)
    if not os.path.exists(JAR):
        raise AuthFail("没有 cas-jar.txt（先跑 auto-login.py cas 建立 CASTGC）")
    jar.load(ignore_discard=True, ignore_expires=True)
    if not any(c.name == "CASTGC" for c in jar):
        raise AuthFail("cas-jar.txt 里没有有效 CASTGC（先跑 auto-login.py cas）")
    return jar


def no_redirect_opener(jar=None):
    ctx = ssl.create_default_context()
    # ProxyHandler({}) 显式清空代理：环境里的 http_proxy/透明代理会劫持校内
    # 请求，导致 CAS 对代理出口返回登录页（200）而不是 302，CASTGC 形同失效。
    handlers = [NoRedirect(), urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=ctx)]
    if jar is not None:
        # 不挂 HTTPCookieProcessor 的话 CASTGC 根本不会随请求发出（curl -b 的
        # 作用就在这里），CAS 会当未登录处理直接返回登录页 200。
        handlers.append(urllib.request.HTTPCookieProcessor(jar))
    return urllib.request.build_opener(*handlers)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_st(jar, timeout=20):
    """用 CASTGC 访问 CAS 登录页（service 指向 xg 网关），从 302 Location 取 ST。"""
    url = "%s?service=%s" % (CAS_LOGIN, urllib.parse.quote(SERVICE, safe=""))
    req = urllib.request.Request(url)  # GET
    opener = no_redirect_opener(jar)
    opener.addheaders = [("User-Agent", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)")]
    try:
        opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location") or ""
        m = ST_PAT.search(loc)
        if m:
            return m.group(1)
        if e.code in (401, 403):
            raise AuthFail("CAS 拒绝（HTTP %d），CASTGC 可能已失效" % e.code)
        raise ServiceDown("CAS 返回 HTTP %d" % e.code)
    raise AuthFail("CAS 未按预期 302（CASTGC 已失效，登录页直接 200 返回了）")


def _gw_post(url, headers, body_obj, timeout=20):
    body = json.dumps(body_obj, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with no_redirect_opener().open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise ServiceDown("网关 HTTP %d：%s"
                          % (e.code, e.read()[:160].decode("utf-8", "replace").replace("\n", " ")))
    except ValueError as e:
        raise ServiceDown("网关返回非 JSON：%s" % e)
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        raise ServiceDown("网络层故障：%s" % (getattr(e, "reason", None) or e))


def mint_token(st, timeout=20):
    """拿 ST 换 token，并完成 checkUserAndGetUserLevel + enterHall 绑定作用域。"""
    base_headers = {
        "H-Zove-ClientType": "0",
        "H-Zove-Source": "20100",
        "H-Zove-TenantId": "XG",
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json; charset=UTF-8",
        "User-Agent": UA,
    }
    payload = _gw_post("%s?ticket=%s" % (GW_LOGIN, st), base_headers, {}, timeout=timeout)
    if str(payload.get("code")) != "0":
        raise ServiceDown("网关拒绝铸 token：code=%s message=%s"
                          % (payload.get("code"), payload.get("message")))
    token = (payload.get("data") or {}).get("token")
    if not token:
        raise ServiceDown("网关返回成功但没有 data.token")

    authed_headers = dict(base_headers)
    authed_headers["H-Zove-Token"] = token

    level_resp = _gw_post(GW_USER_LEVEL, authed_headers, {}, timeout=timeout)
    if str(level_resp.get("code")) != "0":
        raise ServiceDown("获取用户身份级别失败：code=%s message=%s"
                          % (level_resp.get("code"), level_resp.get("message")))
    levels = (level_resp.get("data") or {}).get("loginLevels") or []
    level_no = "XS"
    unit_no = ""
    unit_type = ""
    if levels:
        chosen = next((lv for lv in levels if lv.get("levelNo") == "XS"), levels[0])
        level_no = chosen.get("levelNo") or "XS"
        units = chosen.get("units") or []
        if units:
            unit_no = units[0].get("unitNo") or ""
            unit_type = units[0].get("unitType") or ""

    enter_resp = _gw_post(
        GW_ENTER_HALL,
        authed_headers,
        {"userStateLevel": level_no, "departNo": unit_no, "userType": unit_type},
        timeout=timeout,
    )
    if str(enter_resp.get("code")) != "0":
        raise ServiceDown("enterHall 失败：code=%s message=%s"
                          % (enter_resp.get("code"), enter_resp.get("message")))
    return token, level_no


def _apply_xg_headers(headers, token, level_no):
    h = dict(headers or {})
    h.pop("H-Zove-ClientType", None)
    h["H-Zove-Token"] = token
    h["H-Zove-UserLevel"] = level_no or "XS"
    h["H-Zove-AppKey"] = APP_KEY_SCHEDULE
    h["H-Zove-Source"] = "20000"
    h["H-Zove-TenantId"] = "XG"
    return h


DEFAULT_STATIC_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Content-Type": "application/json; charset=UTF-8",
    "User-Agent": UA,
    "Referer": "",
    "sec-ch-ua": "\"Chromium\";v=\"158\", \"Not.A/Brand\";v=\"24\", \"Google Chrome\";v=\"158\"",
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": "\"macOS\"",
}


def _student_no():
    """从 credential.json 读学号（只在内存里用，不打印）。"""
    try:
        with open(os.path.join(CFG, "credential.json"), encoding="utf-8") as f:
            return str((json.load(f) or {}).get("studentNo") or "")
    except Exception:
        return ""


def _cold_start_cache():
    """auth-cache / exam-template 都缺时，用内置默认头 + credential.json 学号构造基底。"""
    sno = _student_no()
    if not sno:
        return None
    term = cfg.get_current_term()  # 如 2026-2027-1
    parts = term.split("-")
    if len(parts) != 3:
        return None
    return {
        "capturedAt": None,
        "space": "xg",
        "url": SCHEDULE_URL,
        "postData": json.dumps({"schoolTerm": term, "beginYear": parts[0],
                                "endYear": parts[1], "termNo": parts[2],
                                "studentNo": sno, "classWeek": 1},
                               ensure_ascii=False),
        "headers": dict(DEFAULT_STATIC_HEADERS),
        "cookies": [],
    }


def _cold_start_exam_tpl(sno_hint=""):
    sno = sno_hint or _student_no()
    term = cfg.get_current_term()
    parts = term.split("-")
    if not sno or len(parts) != 3:
        return None
    return {
        "capturedAt": None,
        "space": "xg",
        "url": EXAM_URL,
        "postData": json.dumps({"schoolTerm": term, "beginYear": parts[0],
                                "endYear": parts[1], "studentNo": sno,
                                "examDate": "", "key": "",
                                "examDateStart": "", "examDateEnd": ""},
                               ensure_ascii=False),
        "headers": dict(DEFAULT_STATIC_HEADERS),
        "cookies": [],
    }


def base_cache():
    """铸币的基底：优先复用旧 auth-cache 的静态头，其次考试模板，最后冷启动默认基底。"""
    if os.path.exists(CACHE):
        try:
            return json.load(open(CACHE, encoding="utf-8")), "existing-cache"
        except ValueError:
            pass
    if os.path.exists(EXAM_TPL):
        try:
            tpl = json.load(open(EXAM_TPL, encoding="utf-8"))
        except ValueError:
            return None, None
        try:
            sno = (json.loads(tpl.get("postData") or "{}") or {}).get("studentNo") or ""
        except ValueError:
            sno = ""
        return {
            "capturedAt": tpl.get("capturedAt"),
            "space": tpl.get("space"),
            "url": SCHEDULE_URL,
            "postData": json.dumps({"schoolTerm": "2026-2027-1", "beginYear": "2026",
                                    "endYear": "2027", "termNo": "1",
                                    "studentNo": sno, "classWeek": 1},
                                   ensure_ascii=False),
            "headers": tpl.get("headers") or {},
            "cookies": tpl.get("cookies") or [],
        }, "exam-template"
    cold = _cold_start_cache()
    if cold is not None:
        return cold, "default-cold-start"
    return None, None


def _run_auto_login_cas():
    """CASTGC 缺失/失效时纯 HTTP 重建（密码 → CASTGC），不依赖浏览器。"""
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "auto-login.py")
    if not os.path.exists(script):
        return False
    try:
        r = subprocess.run([sys.executable, script, "cas"],
                           capture_output=True, text=True, timeout=90)
    except Exception:
        return False
    return r.returncode == 0


def main():
    want_json = "--json" in sys.argv
    os.makedirs(CFG, exist_ok=True)
    def _attempt():
        jar = load_jar()
        st = get_st(jar)
        return mint_token(st)

    try:
        try:
            token, level_no = _attempt()
        except AuthFail:
            # CASTGC 缺失/失效：纯 HTTP 用密码重建一次再试（可用 --no-auto-login 关闭）
            if "--no-auto-login" in sys.argv or not _run_auto_login_cas():
                raise
            token, level_no = _attempt()
    except AuthFail as e:
        if want_json:
            print(json.dumps({"ok": False, "kind": "auth", "error": str(e)}, ensure_ascii=False))
        else:
            log("认证失败：%s" % e)
        return 3
    except ServiceDown as e:
        if want_json:
            print(json.dumps({"ok": False, "kind": "service", "error": str(e)}, ensure_ascii=False))
        else:
            log("服务端异常：%s" % e)
        return 4

    cache, base_src = base_cache()
    if cache is None:
        if want_json:
            print(json.dumps({"ok": False, "kind": "auth",
                              "error": "铸到 token 但没有可用的缓存基底（旧缓存和考试模板都缺）"},
                             ensure_ascii=False))
        else:
            log("铸到 token，但没有旧 auth-cache/考试模板可派生请求头，无法落盘")
        return 1

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + \
        "%03dZ" % (datetime.now(timezone.utc).microsecond // 1000)
    cache["capturedAt"] = now
    cache.setdefault("space", "xg")
    cache.setdefault("url", SCHEDULE_URL)
    cache["headers"] = _apply_xg_headers(cache.get("headers"), token, level_no)
    cache["source"] = "minted-via-gateway(%s)" % base_src

    cfg.atomic_write_json(CACHE, cache, mode=0o600, indent=2)

    exam_updated = False
    if not os.path.exists(EXAM_TPL):
        try:
            sno = str((json.loads(cache.get("postData") or "{}") or {}).get("studentNo") or "")
        except ValueError:
            sno = ""
        cold_exam = _cold_start_exam_tpl(sno)
        if cold_exam is not None:
            cfg.atomic_write_json(EXAM_TPL, cold_exam, mode=0o600, indent=2)
    if os.path.exists(EXAM_TPL):
        try:
            with open(EXAM_TPL, encoding="utf-8") as f:
                exam_tpl = json.load(f)
            if isinstance(exam_tpl, dict):
                exam_tpl["capturedAt"] = now
                exam_tpl["headers"] = _apply_xg_headers(exam_tpl.get("headers"), token, level_no)
                exam_tpl["source"] = "minted-via-gateway(exam-template)"
                cfg.atomic_write_json(EXAM_TPL, exam_tpl, mode=0o600, indent=2)
                exam_updated = True
        except Exception as e:
            log("同步更新 exam-template.json 失败：%s" % e)

    if want_json:
        print(json.dumps({"ok": True, "tokenLen": len(token),
                          "base": base_src, "capturedAt": now,
                          "examTemplateUpdated": exam_updated}, ensure_ascii=False))
    else:
        log("已铸新 token（%d 字符，基底 %s）→ %s" % (len(token), base_src, CACHE))
    return 0


if __name__ == "__main__":
    sys.exit(main())
