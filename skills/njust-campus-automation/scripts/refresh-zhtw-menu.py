#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""南理工智慧团委（zhtw）模块令牌纯 HTTP 刷新（无需浏览器）。

链路：
    cas_session.py 复用 ~/.config/njust/cas-jar.txt 里的 CASTGC
      （缺失/失效时先纯 HTTP 调 auto-login.py cas 重建）
      → GET ids.njust.edu.cn/authserver/login?service=http://zhtw.njust.edu.cn/
      → 落地 zhtw 会话
      → POST https://zhtw.njust.edu.cn/zhtw/ctx {}
      → base64 解码 data，按前端 EnvStore.refreshEnv 规则提取 PC 模块 me 令牌
      → 经防覆盖守卫（非空且不少于旧缓存 80%）后原子写入 ~/.config/njust/zhtw-menu.json（0600）

用法:
    refresh-zhtw-menu.py              # 刷新并写入 zhtw-menu.json
    refresh-zhtw-menu.py --dry-run    # 只探测并对比，不写文件
    refresh-zhtw-menu.py --cache PATH # 指定缓存输出路径

退出码:
    0 成功 / 2 认证失败 / 3 其他错误或防覆盖守卫拦截 / 4 维护 / 5 网络故障
"""

import argparse
import base64
import datetime
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cas_session as cs  # noqa: E402
import njust_config as cfg  # noqa: E402

SERVICE = "http://zhtw.njust.edu.cn/"
DEFAULT_CTX_URL = "https://zhtw.njust.edu.cn/zhtw/ctx"
DEFAULT_CACHE = os.path.expanduser(
    os.environ.get("NJUST_ZHTW_CACHE") or "~/.config/njust/zhtw-menu.json"
)
AUTO_LOGIN = os.path.join(HERE, "auto-login.py")


class AuthFail(Exception):
    pass


class MaintFail(Exception):
    pass


class NetFail(Exception):
    pass


def decode_ctx_data(raw_data):
    """解码 /zhtw/ctx 的 base64 data 字段。"""
    if not isinstance(raw_data, str) or not raw_data.strip():
        raise ValueError("ctx data 为空")
    s = raw_data.strip()
    s += "=" * (-len(s) % 4)
    decoded = base64.b64decode(s).decode("utf-8")
    obj = json.loads(decoded)
    if not isinstance(obj, dict):
        raise ValueError("ctx 解码结果不是 JSON 对象")
    return obj


def modules_from_ctx(ctx):
    """按前端 EnvStore.refreshEnv 规则提取 PC 模块令牌映射。"""
    if not isinstance(ctx, dict):
        raise ValueError("ctx 必须是字典")
    if ctx.get("anonymous") is True:
        raise AuthFail("智慧团委返回 anonymous=true（未认证）")
    menus = ctx.get("menus")
    if not isinstance(menus, list) or not menus:
        raise ValueError("ctx menus 为空")

    modules = {}
    for m in menus:
        if not isinstance(m, dict):
            continue
        if m.get("type") != "PC":
            continue
        ent = (m.get("moduleEntityName") or "").strip()
        mid = m.get("id")
        if not ent or mid is None or str(mid) == "":
            continue
        key = ent[5:] if ent.startswith("zhtw.") else ent
        if not key:
            continue
        val = base64.b64encode(str(mid).encode("utf-8")).decode("ascii")
        modules[key] = val
    return modules


def _try_auto_login_cas():
    if not os.path.exists(AUTO_LOGIN):
        return False
    try:
        r = subprocess.run(
            [sys.executable, AUTO_LOGIN, "cas"],
            capture_output=True, text=True, timeout=90,
        )
        return r.returncode == 0
    except Exception:
        return False


def open_zhtw_session():
    """建立 zhtw HTTP 会话（必要时自动纯 HTTP 刷新 CASTGC）。"""
    jar = cs.load_jar()
    if not cs.has_castgc(jar):
        if _try_auto_login_cas():
            jar = cs.load_jar()
        else:
            try:
                cs.import_from_capture()
                jar = cs.load_jar()
            except SystemExit:
                pass

    loc, _, note = cs.get_ticket(jar, SERVICE)
    if not loc:
        if _try_auto_login_cas():
            jar = cs.load_jar()
            loc, _, note = cs.get_ticket(jar, SERVICE)
        if not loc:
            raise AuthFail("CAS 换票失败：%s" % note)

    op = cs.build_op(jar, cs.get_ua())
    try:
        op.open(loc, timeout=25).read()
    except urllib.error.HTTPError as e:
        if e.code >= 500 or e.code == 429:
            raise MaintFail("智慧团委登录回调 HTTP %d" % e.code)
        raise AuthFail("建立 zhtw 会话失败（HTTP %d）" % e.code)
    except (urllib.error.URLError, OSError) as e:
        raise NetFail("建立 zhtw 会话网络故障：%s" % getattr(e, "reason", e))
    cs.save_jar(jar)
    return op


def fetch_ctx(op, ctx_url=None):
    url = ctx_url or os.environ.get("NJUST_ZHTW_CTX_URL") or DEFAULT_CTX_URL
    req = urllib.request.Request(
        url,
        data=b"{}",
        method="POST",
        headers={
            "Content-Type": "application/json;charset=UTF-8",
            "Accept": "application/json, text/plain, */*",
            "X-Requested-With": "XMLHttpRequest",
        },
    )
    try:
        with op.open(req, timeout=25) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise AuthFail("ctx 认证失效（HTTP %d）" % e.code)
        if e.code >= 500 or e.code == 429:
            raise MaintFail("智慧团委服务异常（HTTP %d）" % e.code)
        raise RuntimeError("ctx HTTP %d" % e.code)
    except (urllib.error.URLError, OSError) as e:
        raise NetFail("请求 ctx 网络故障：%s" % getattr(e, "reason", e))

    try:
        payload = json.loads(raw)
    except ValueError:
        if cfg.match_maintenance(raw):
            raise MaintFail("ctx 返回维护页")
        raise AuthFail("ctx 返回非 JSON（多半会话失效被重定向到登录页）")

    code = payload.get("code")
    if code not in (0, "0"):
        msg = str(payload.get("msg") or payload.get("message") or "")
        if cfg.match_maintenance(msg):
            raise MaintFail("ctx 返回维护提示：%s" % msg[:60])
        if str(code) in ("-99", "401", "403"):
            raise AuthFail("ctx 拒绝访问（code=%s）" % code)
        raise RuntimeError("ctx 业务码 %s：%s" % (code, msg[:120]))

    ctx = decode_ctx_data(payload.get("data"))
    return ctx


def load_existing_cache(cache_path):
    if not os.path.exists(cache_path):
        return {}
    try:
        with open(cache_path, encoding="utf-8") as f:
            d = json.load(f)
        return d.get("modules") or {}
    except Exception:
        return {}


def main():
    ap = argparse.ArgumentParser(description="纯 HTTP 刷新智慧团委模块令牌")
    ap.add_argument("--dry-run", action="store_true", help="只探测对比，不写文件")
    ap.add_argument("--cache", default=DEFAULT_CACHE, help="输出缓存文件路径")
    args = ap.parse_args()

    cache_path = os.path.expanduser(args.cache)
    old_mods = load_existing_cache(cache_path)

    try:
        if os.environ.get("NJUST_ZHTW_CTX_URL") and os.environ.get("NJUST_ZHTW_SKIP_CAS") == "1":
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        else:
            op = open_zhtw_session()
        ctx = fetch_ctx(op)
        new_mods = modules_from_ctx(ctx)
    except AuthFail as e:
        sys.stderr.write("认证失败：%s\n" % e)
        return 2
    except MaintFail as e:
        sys.stderr.write("维护/服务异常：%s\n" % e)
        return 4
    except NetFail as e:
        sys.stderr.write("网络故障：%s\n" % e)
        return 5
    except Exception as e:
        sys.stderr.write("刷新失败：%s\n" % e)
        return 3

    if not new_mods:
        sys.stderr.write("解析到 0 个 PC 模块，拒绝覆盖现有缓存\n")
        return 3
    if old_mods and len(new_mods) * 5 < len(old_mods) * 4:
        sys.stderr.write(
            "解析模块数（%d）少于现有缓存（%d）的 80%%，拒绝覆盖\n"
            % (len(new_mods), len(old_mods))
        )
        return 3

    added = sum(1 for k in new_mods if k not in old_mods)
    changed = sum(1 for k, v in new_mods.items() if k in old_mods and old_mods[k] != v)
    unchanged = sum(1 for k, v in new_mods.items() if old_mods.get(k) == v)

    payload = {
        "capturedAt": datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "userId": ctx.get("id") or ctx.get("userId") or "",
        "userName": ctx.get("name") or "",
        "note": "纯 HTTP 自动刷新（/zhtw/ctx）",
        "modules": new_mods,
    }

    if args.dry_run:
        print("[dry-run] 探测到 %d 个模块（新增 %d / 变更 %d / 未变 %d），未写入文件"
              % (len(new_mods), added, changed, unchanged))
        return 0

    cfg.atomic_write_json(cache_path, payload, mode=0o600, indent=1)
    print("已刷新 %d 个模块（新增 %d / 变更 %d / 未变 %d）"
          % (len(new_mods), added, changed, unchanged))
    return 0


if __name__ == "__main__":
    sys.exit(main())
