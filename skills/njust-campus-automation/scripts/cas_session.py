#!/usr/bin/env python3
"""南理工 CAS 会话管理：持久化 cookie jar + 用 CASTGC 滚动换票

核心认知：
  CASTGC 是主钥匙，但**每次 CAS 认证后服务端会 Set-Cookie 刷新它**。
  所以不能一次性拷贝，必须维护一个会滚动的持久 jar —— 否则用一次就失效。
  （这就是「抓一次 cookie 就能永久用」不成立的原因）

用法:
  cas_session.py status              # 看 jar 状态
  cas_session.py ticket <service>    # 换 service ticket（会滚动更新 CASTGC）
  cas_session.py portal              # 登录门户，返回 ehall2 会话是否建立
"""

import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

CFG = os.path.expanduser("~/.config/njust")
CAPTURE = os.path.join(CFG, "jw-cookie.json")
JAR = os.path.join(CFG, "cas-jar.txt")
CAS = "https://ids.njust.edu.cn/authserver/login"


def load_jar():
    jar = http.cookiejar.MozillaCookieJar(JAR)
    if os.path.exists(JAR):
        try:
            jar.load(ignore_discard=True, ignore_expires=True)
        except Exception:
            pass
    return jar


def save_jar(jar):
    jar.save(ignore_discard=True, ignore_expires=True)
    os.chmod(JAR, 0o600)


def import_from_capture():
    """把浏览器抓的 cookie 灌进 jar（只在没有 jar 或 jar 判定失效时用）"""
    if not os.path.exists(CAPTURE):
        raise SystemExit("没有 %s，先跑 scripts/jw-capture.sh" % CAPTURE)
    a = json.load(open(CAPTURE, encoding="utf-8"))
    jar = load_jar()
    n = 0
    for c in a.get("cookies") or []:
        dom = c["domain"]
        if not dom.startswith(".") and dom.count(".") >= 2:
            dom = "." + dom
        ck = http.cookiejar.Cookie(
            version=0, name=c["name"], value=c["value"], port=None, port_specified=False,
            domain=dom, domain_specified=dom.startswith("."), domain_initial_dot=dom.startswith("."),
            path=c.get("path") or "/", path_specified=True,
            secure=bool(c.get("secure")), expires=(int(c["expires"]) if c.get("expires", -1) and c["expires"] > 0 else None),
            discard=not (c.get("expires", -1) and c["expires"] > 0),
            comment=None, comment_url=None, rest={},
        )
        jar.set_cookie(ck)
        n += 1
    save_jar(jar)
    return n, a.get("ua", "")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def build_op(jar, ua, no_redirect=False):
    handlers = [urllib.request.HTTPCookieProcessor(jar)]
    if no_redirect:
        handlers.append(NoRedirect())
    op = urllib.request.build_opener(*handlers)
    op.addheaders = [("User-Agent", ua or "Mozilla/5.0")]
    return op


def get_ua():
    if os.path.exists(CAPTURE):
        try:
            return json.load(open(CAPTURE, encoding="utf-8")).get("ua") or "Mozilla/5.0"
        except Exception:
            pass
    return "Mozilla/5.0"


def has_castgc(jar):
    return any(c.name == "CASTGC" for c in jar)


def get_ticket(jar, service):
    """用 CASTGC 换 ticket；返回 (ticket_url, 新的 CASTGC 值)"""
    before = next((c.value for c in jar if c.name == "CASTGC"), None)
    ua = get_ua()
    op = build_op(jar, ua, no_redirect=True)
    url = CAS + "?service=" + urllib.parse.quote(service, safe="")
    try:
        r = op.open(url, timeout=20)
        # 200 说明 CAS 认为没登录，给了登录页
        return None, before, "CAS 返回 200（未认证）"
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location") or ""
        after = next((c.value for c in jar if c.name == "CASTGC"), None)
        save_jar(jar)
        if "ticket=ST-" in loc:
            rotated = "是" if (before and after and before != after) else "否"
            return loc, after, "CASTGC 滚动更新:" + rotated
        return None, after, "302 但无 ticket: " + loc[:80]
    except Exception as e:
        return None, before, "%s: %s" % (type(e).__name__, e)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"

    if cmd == "init":
        n, ua = import_from_capture()
        print("从浏览器快照导入 %d 个 cookie 到 %s" % (n, JAR))
        return 0

    jar = load_jar()
    if not has_castgc(jar):
        n, _ = import_from_capture()
        jar = load_jar()
        print("jar 为空，已从浏览器快照导入 %d 个 cookie" % n)

    if cmd == "status":
        print("jar:", JAR)
        print("cookie 数:", len(list(jar)))
        for c in jar:
            if c.name in ("CASTGC", "MOD_AUTH_CAS", "JSESSIONID"):
                exp = time.strftime("%Y-%m-%d %H:%M", time.localtime(c.expires)) if c.expires else "session"
                print("  %-22s %-16s %-12s len=%d" % (c.domain, c.name, exp, len(c.value)))
        return 0

    if cmd == "ticket":
        svc = sys.argv[2] if len(sys.argv) > 2 else "https://ehall2.njust.edu.cn/login"
        loc, cas, note = get_ticket(jar, svc)
        print(note)
        if loc:
            print("ticket URL:", loc[:110])
            return 0
        return 2

    if cmd == "portal":
        svc = "https://ehall2.njust.edu.cn/login"
        loc, cas, note = get_ticket(jar, svc)
        print(note)
        if not loc:
            return 2
        op = build_op(jar, get_ua())
        r = op.open(loc, timeout=25)
        body = r.read()
        print("门户:", r.status, r.geturl()[:70], len(body), "B")
        print("ehall cookie:", sorted({c.name for c in jar if "ehall2" in c.domain}))
        save_jar(jar)
        return 0

    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
