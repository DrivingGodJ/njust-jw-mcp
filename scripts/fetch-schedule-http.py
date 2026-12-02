#!/usr/bin/env python3
"""南理工课表抓取（纯 HTTP，不需要浏览器）

读取 scripts/capture-auth.sh 落盘的认证缓存，直接 POST 网关接口。
缓存失效（401/403/业务码非 0）时以退出码 2 结束；
加 --auto-recapture 则会自动调 capture-auth.sh 重新捕获后重试一次。

用法:
    fetch-schedule-http.py [--weeks 13-19|13,14|all] [--out PATH]
                           [--cache PATH] [--probe] [--auto-recapture] [--space NAME]

退出码:
    0 成功
    2 认证缓存失效且未能自动恢复
    3 其他错误
    4 学校维护 / 接口异常（数据不可信，本次不做同步）
    5 网络层故障（TLS 中断 / 连接被重置 / 超时，稍后重试即可）
"""

import argparse
import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

DEFAULT_CACHE = os.path.expanduser("~/.config/njust/auth-cache.json")
DEFAULT_SPACE = "南理工课程表"
MAX_WEEK = 21
BROWSER_ONLY_HEADERS = {"referer", "origin", "sec-ch-ua", "sec-ch-ua-mobile", "sec-ch-ua-platform"}
AUTH_FAIL_HTTP = {401, 403}

# 学校在升级/维护时，网关多半仍然回 200，只是内容变成维护页或空数据。
# 这种「看起来成功、其实没数据」的响应最危险：下游会把 0 条当成"课都取消了"，
# 直接把日历删光。所以必须先认出来，归为 ServiceDown（退出码 4），
# 让上游什么都不做。
MAINT_PAT = re.compile(
    r"系统维护|维护中|系统升级|正在维护|暂停服务|暂停访问|暂时无法|无法访问|"
    r"服务不可用|系统繁忙|数据库(?:连接|维护)|请稍后(?:再)?(?:试|访问)|"
    r"Service\s*Unavailable|Bad\s*Gateway|Internal\s*Server\s*Error|"
    r"maintenance|upgrading",
    re.I,
)


class AuthFail(Exception):
    pass


class ServiceDown(Exception):
    """服务端在维护/异常，数据不可信 —— 不是认证问题，也不该重试打满。"""


class NetworkDown(Exception):
    """网络层故障：TLS 握手被掐断、连接重置、超时。

    这类错误**和认证无关**（CASTGC 往往还在有效期内），却被上游当成
    「认证失效」去跑 repair_sso，白等 45 秒、还可能把慢链路压得更慢
    （2026-12-01 20:00、12-02 00:00 各踩一次）。
    单独一个退出码，让上游只做「等一会儿再试」。"""


def parse_weeks(spec):
    if not spec or spec == "all":
        return list(range(1, MAX_WEEK + 1))
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return sorted(set(out))


def load_cache(path):
    if not os.path.exists(path):
        raise AuthFail("没有认证缓存：%s" % path)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def cache_age_hours(path):
    try:
        return (time.time() - os.path.getmtime(path)) / 3600.0
    except OSError:
        return -1.0


def build_headers(cache):
    h = {}
    for k, v in (cache.get("headers") or {}).items():
        if k.lower() in BROWSER_ONLY_HEADERS:
            continue
        if v is None or v == "":
            continue
        h[k] = v
    ck = "; ".join("%s=%s" % (c["name"], c["value"]) for c in cache.get("cookies") or [])
    if ck:
        h["Cookie"] = ck
    return h


def post(url, headers, body, timeout=25):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in AUTH_FAIL_HTTP:
            raise
        if e.code >= 500 or e.code == 429:
            # 网关侧异常/限流：维护或过载，不是我们该硬重试的事
            raise ServiceDown("网关 HTTP %d（疑似维护/过载）：%s"
                              % (e.code, e.read()[:160].decode("utf-8", "replace")
                                 .replace("\n", " ")))
        raise
    except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError) as e:
        # 一个字节都没收到就断了：TLS 握手失败（EOF / WRONG_VERSION_NUMBER）、
        # 连接被重置、超时。这些都不是认证问题，别让上游去跑 SSO 自愈。
        raise NetworkDown("网络层故障：%s" % (getattr(e, "reason", None) or e)) from e
    try:
        return json.loads(raw)
    except ValueError:
        # 认证失效时网关会重定向到登录页，返回 HTML 而不是 JSON。
        # 归为 AuthFail 走自愈，别甩 traceback（否则日志里只剩一串堆栈，看不出是 token 过期）。
        if MAINT_PAT.search(raw):
            hit = MAINT_PAT.search(raw).group(0)
            raise ServiceDown("返回维护页（命中「%s」，%d 字节）" % (hit, len(raw)))
        raise AuthFail("返回非 JSON（疑似被重定向到登录页）：%s"
                       % raw[:100].replace("\n", " "))


def extract_rows(payload):
    rows = payload.get("data") or payload.get("rows") or payload.get("result") or []
    if isinstance(rows, dict):
        rows = rows.get("records") or rows.get("list") or []
    return rows if isinstance(rows, list) else []


def fetch_all(cache, weeks, quiet=False):
    url = cache.get("url")
    base_body = json.loads(cache.get("postData") or "{}")
    if not url or not base_body:
        raise AuthFail("缓存内容不完整")
    headers = build_headers(cache)

    all_rows = []
    for w in weeks:
        body = dict(base_body)
        body["classWeek"] = w
        try:
            payload = post(url, headers, body)
        except urllib.error.HTTPError as e:
            if e.code in AUTH_FAIL_HTTP:
                raise AuthFail("认证失效（HTTP %d）" % e.code) from e
            raise RuntimeError("HTTP %d：%s" % (e.code, e.read()[:200])) from e
        except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError) as e:
            raise NetworkDown("网络层故障（第 %d 周）：%s"
                              % (w, getattr(e, "reason", None) or e)) from e

        code = payload.get("code")
        if code not in (0, "0", None):
            msg = payload.get("message") or payload.get("msg") or ""
            raise AuthFail("业务码 %s：%s" % (code, str(msg)[:120]))

        rows = extract_rows(payload)
        if not quiet:
            print("W%d = %d" % (w, len(rows)))
        for it in rows:
            rec = dict(it)
            rec["week"] = w
            all_rows.append(rec)

    seen = set()
    out = []
    for it in all_rows:
        k = "|".join(
            str(it.get(x, ""))
            for x in ("week", "weekday", "classPeriod", "courseName", "teacherName", "classroom")
        )
        if k in seen:
            continue
        seen.add(k)
        out.append(it)

    # 兜底闸门：整批一条都没有，一定是服务端出问题（维护/空表/改版），
    # 不可能是"你这两周真的没课"。直接判定数据不可信，绝不往下游传空集。
    if not out:
        raise ServiceDown("接口返回 0 条课程（%d 周全部为空），疑似维护或接口改版" % len(weeks))
    return all_rows, out


def do_recapture(space, cache_path):
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "capture-auth.sh")
    if not os.path.exists(script):
        return False
    sys.stderr.write("尝试重新捕获认证头（需要浏览器标签页处于登录态）…\n")
    try:
        # 网络不稳时 capture-auth.sh 会一直等页面加载，必须给它上限，
        # 否则整条日更链路卡死在这里（2026-12-02 00:00 差点就是这个结局）。
        r = subprocess.run([script, space, cache_path], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        sys.stderr.write("重新捕获超时（120s），放弃本次重捕\n")
        return False
    if r.returncode != 0:
        sys.stderr.write((r.stderr or r.stdout or "")[-500:] + "\n")
        return False
    return os.path.exists(cache_path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--weeks", default="all", help="13-19 / 13,14 / all（默认全学期 1-21）")
    ap.add_argument("--out", default="")
    ap.add_argument("--cache", default=DEFAULT_CACHE)
    ap.add_argument("--probe", action="store_true", help="只探一条，验证缓存是否还有效")
    ap.add_argument("--auto-recapture", action="store_true", help="缓存失效时自动调 capture-auth.sh 重试一次")
    ap.add_argument("--space", default=DEFAULT_SPACE, help="重新捕获时用的 ego 任务空间名")
    args = ap.parse_args()

    weeks = parse_weeks(args.weeks)
    if args.probe:
        weeks = weeks[:1]

    t0 = time.time()
    try:
        cache = load_cache(args.cache)
        age = cache_age_hours(args.cache)
        if age >= 0:
            sys.stderr.write("缓存年龄 %.1f 小时\n" % age)
        raw, out = fetch_all(cache, weeks, quiet=args.probe)
    except AuthFail as e:
        sys.stderr.write("%s\n" % e)
        if not args.auto_recapture:
            sys.stderr.write("请运行 scripts/capture-auth.sh 重新捕获（或加 --auto-recapture 让它自己试）\n")
            sys.exit(2)
        if not do_recapture(cache.get("space") or args.space, args.cache):
            sys.stderr.write("自动重捕失败：请手动确认浏览器标签页已登录「课程与考试信息」页\n")
            sys.exit(2)
        try:
            cache = load_cache(args.cache)
            raw, out = fetch_all(cache, weeks, quiet=args.probe)
        except AuthFail as e2:
            sys.stderr.write("重捕后仍失败：%s\n" % e2)
            sys.exit(2)
        except NetworkDown as e2:
            sys.stderr.write("重捕后网络故障：%s\n" % e2)
            sys.stderr.write("判定为网络故障（不是认证问题），稍后重试即可（退出码 5）。\n")
            sys.exit(5)
        except ServiceDown as e2:
            sys.stderr.write("服务端不可用：%s\n" % e2)
            sys.stderr.write("判定为维护/异常，本次不做任何同步（退出码 4）。\n")
            sys.exit(4)
    except NetworkDown as e:
        sys.stderr.write("%s\n" % e)
        sys.stderr.write("判定为网络故障（不是认证问题），本次跳过、稍后重试即可（退出码 5）。\n")
        sys.exit(5)
    except ServiceDown as e:
        sys.stderr.write("服务端不可用：%s\n" % e)
        sys.stderr.write("判定为维护/异常，本次不做任何同步（退出码 4）。\n")
        sys.exit(4)
    except RuntimeError as e:
        sys.stderr.write("%s\n" % e)
        sys.exit(3)

    print("DONE raw=%d unique=%d %.2fs" % (len(raw), len(out), time.time() - t0))

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("已写入: %s" % args.out)
    else:
        json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
        sys.stdout.write("\n")


if __name__ == "__main__":
    main()
