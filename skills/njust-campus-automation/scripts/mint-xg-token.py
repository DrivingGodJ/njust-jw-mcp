#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""纯 HTTP 铸学工网关 token（浏览器捕获失败时的回退）。

链路（全程无需浏览器）：
    cas-jar.txt 的 CASTGC（auto-login.py 维护，30 天）
      → GET ids.njust.edu.cn/authserver/login?service=<xg网关回调>
          302 Location 里取 ST
      → POST /gateway/xg-agg-pc/cas/login?ticket=ST&clientType=pc
          必须带 H-Zove-ClientType: pc 头，缺了会报
          {"code":"10000","message":"客户端类型不能够为空"}
      → data.token（会话级，课表/考试共用）写入 auth-cache.json

用法:
    python3 mint-xg-token.py            # 铸 token 并更新 auth-cache.json
    python3 mint-xg-token.py --json     # 机器可读结果（stdout，不含 token 明文）

退出码:
    0 成功；3 认证失败（CASTGC 缺失/失效，需先跑 auto-login.py cas）；
    4 学校服务端异常（网关不可达/返回错误）；1 参数或其他错误。

安全：token 只写入 600 权限的 auth-cache.json，不打印、不进日志。
"""

import http.cookiejar
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

CFG = os.path.expanduser("~/.config/njust")
JAR = os.path.join(CFG, "cas-jar.txt")
CACHE = os.path.join(CFG, "auth-cache.json")
EXAM_TPL = os.path.join(CFG, "exam-template.json")

CAS_LOGIN = "https://ids.njust.edu.cn/authserver/login"
SERVICE = "https://xg.njust.edu.cn/gateway/xg-agg-pc/cas/login?clientType=pc"
GW_LOGIN = "https://xg.njust.edu.cn/gateway/xg-agg-pc/cas/login"
SCHEDULE_URL = ("https://xg.njust.edu.cn/gateway/"
                "zovecenter-saip-xg-app-course-schedule/schedule/list-by-student")

ST_PAT = re.compile(r"ticket=(ST-[A-Za-z0-9-]+)")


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
    raise ServiceDown("CAS 未按预期 302（CASTGC 可能已失效，登录页直接 200 返回了）")


def mint_token(st, timeout=20):
    """拿 ST 换 token。注意：必须带 H-Zove-ClientType 头，否则网关报 10000。"""
    body = json.dumps({}).encode()
    req = urllib.request.Request(
        "%s?ticket=%s&clientType=pc" % (GW_LOGIN, st),
        data=body, method="POST",
        headers={
            "H-Zove-ClientType": "pc",
            "Content-Type": "application/json; charset=UTF-8",
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
        })
    try:
        with no_redirect_opener().open(req, timeout=timeout) as r:
            payload = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise ServiceDown("网关 HTTP %d：%s"
                          % (e.code, e.read()[:160].decode("utf-8", "replace").replace("\n", " ")))
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise ServiceDown("网络层故障：%s" % (getattr(e, "reason", None) or e))
    if str(payload.get("code")) != "0":
        raise ServiceDown("网关拒绝铸 token：code=%s message=%s"
                          % (payload.get("code"), payload.get("message")))
    token = (payload.get("data") or {}).get("token")
    if not token:
        raise ServiceDown("网关返回成功但没有 data.token")
    return token


def base_cache():
    """铸币的基底：优先复用旧 auth-cache 的静态头，其次考试模板。"""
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
    return None, None


def main():
    want_json = "--json" in sys.argv
    os.makedirs(CFG, exist_ok=True)
    try:
        jar = load_jar()
        st = get_st(jar)
        token = mint_token(st)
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
    headers = cache.get("headers") or {}
    headers["H-Zove-Token"] = token
    headers.setdefault("H-Zove-ClientType", "pc")
    cache["headers"] = headers
    cache["source"] = "minted-via-gateway(%s)" % base_src

    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, CACHE)

    if want_json:
        print(json.dumps({"ok": True, "tokenLen": len(token),
                          "base": base_src, "capturedAt": now}, ensure_ascii=False))
    else:
        log("已铸新 token（%d 字符，基底 %s）→ %s" % (len(token), base_src, CACHE))
    return 0


if __name__ == "__main__":
    sys.exit(main())
