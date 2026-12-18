#!/usr/bin/env python3
"""南理工智慧团委（zhtw）—— 社团名单 / 我的社团。纯 HTTP，不需要浏览器。

背景（2026-12-02 打通）：
  站点 https://zhtw.njust.edu.cn 走 CAS，但真正难的是它的**模块级令牌**：
  每个功能页在菜单里都带一个自己的 `me`（base64 的 uuid），请求必须带
  `?.me=<该模块的 me>` 才会被认；只用全局会话会一律返回
  `{"code":-99,"msg":"您没有权限操作！"}`。
  `me` 是「用户 + 模块」维度的长期令牌，跨会话稳定（换 SESSION 后仍可用），
  所以抓一次存到 ~/.config/njust/zhtw-menu.json 就能长期纯 HTTP 复用。

用法:
  fetch-zhtw.py clubs                       # 全校社团（81 个），按类别分组
  fetch-zhtw.py clubs --category 学术科技类   # 只看某类
  fetch-zhtw.py clubs --search 方程式         # 按名称/指导单位搜
  fetch-zhtw.py clubs --json /tmp/clubs.json # 另存 JSON
  fetch-zhtw.py my                          # 我的社团

  fetch-zhtw.py activities                  # 志愿活动（默认只看「招募中」）
  fetch-zhtw.py activities --status all     # 全部 / zmz 招募中 / jxz 进行中 / yjs 已结束 / yrz 预热中
  fetch-zhtw.py activities --search 支教 --limit 30
  fetch-zhtw.py my-activity                 # 我报名过的志愿活动
  fetch-zhtw.py hours                       # 志愿时长（按活动明细汇总）

退出码: 0 成功 / 2 令牌或认证失效（需重抓）/ 3 其他错误 / 5 网络故障
"""

import datetime
import json
import os
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cas_session as cs  # noqa: E402

BASE = "https://zhtw.njust.edu.cn"
SERVICE = "http://zhtw.njust.edu.cn/"
CACHE = os.path.expanduser(
    os.environ.get("NJUST_ZHTW_CACHE") or "~/.config/njust/zhtw-menu.json"
)
REFRESH_SCRIPT = os.environ.get("NJUST_ZHTW_REFRESH_SCRIPT") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "refresh-zhtw-menu.py"
)

# 学号 / 身份证 / 手机号一律不打印，只留公开的联系人姓名
PRIVATE_KEYS = {"sjh", "sfzh", "lxfs", "qq"}


class TokenFail(Exception):
    """模块 me 失效或权限不足。"""


class NetworkDown(Exception):
    """网络层故障（TLS 中断 / 连接重置 / 超时），稍后重试即可。"""


def load_modules():
    if not os.path.exists(CACHE):
        raise TokenFail("缺少 %s（尚未缓存智慧团委模块令牌）" % CACHE)
    try:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        raise TokenFail("读取 %s 失败：%s" % (CACHE, e))


def open_session():
    """CAS 换票 → 建立 zhtw 会话（jar 会滚动更新 CASTGC）。

    MCP 单独部署时可能只有 `jw-cookie.json`、没有 CAS 持久 jar，
    所以 jar 里没有 CASTGC 就先从 jw-cookie.json 导一次。
    """
    jar = cs.load_jar()
    if not cs.has_castgc(jar):
        try:
            n, _ = cs.import_from_capture()
            jar = cs.load_jar()
            sys.stderr.write("从 jw-cookie.json 导入 %d 个 cookie\n" % n)
        except SystemExit:
            pass
    loc, _, note = cs.get_ticket(jar, SERVICE)
    if not loc:
        raise TokenFail("CAS 换票失败：%s（需要先登录校园门户）" % note)
    op = cs.build_op(jar, cs.get_ua())
    try:
        op.open(loc, timeout=25).read()
    except (urllib.error.URLError, OSError) as e:
        raise NetworkDown("建立 zhtw 会话失败：%s" % e)
    cs.save_jar(jar)
    return op


def api(op, me, path, body=None, query=None, method="POST"):
    """调一个模块接口。

    ⚠️ 分页/筛选参数必须放 **query**（`pageIndex` / `pageSize` / `stmc`），
    放 body 会被完全忽略，永远返回第 1 页（踩过两次）。
    ⚠️ 社团接口是 POST；志愿活动那批老接口是 layui table 的 GET。
    """
    qs = "?.me=%s" % me
    for k, v in (query or {}).items():
        qs += "&%s=%s" % (k, urllib.parse.quote(str(v)))
    url = "%s/zhtw/%s%s" % (BASE, path, qs)
    payload = None
    if method == "POST":
        payload = json.dumps(body or {}, ensure_ascii=False).encode()
    req = urllib.request.Request(
        url,
        data=payload,
        method=method,
        headers={
            "Content-Type": "application/json;charset=UTF-8",
            "Accept": "application/json, text/plain, */*",
            "X-Requested-With": "XMLHttpRequest",
        },
    )
    try:
        resp = op.open(req, timeout=25)
        raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise TokenFail("认证失效（HTTP %d），需重抓模块令牌" % e.code)
        if e.code >= 500 or e.code == 429:
            raise NetworkDown("服务端不可用（HTTP %d）" % e.code)
        raise RuntimeError("HTTP %d：%s" % (e.code, e.read()[:160].decode("utf-8", "replace")))
    except (urllib.error.URLError, OSError) as e:
        raise NetworkDown("网络层故障：%s" % getattr(e, "reason", e))

    try:
        d = json.loads(raw)
    except ValueError:
        raise TokenFail("返回的不是 JSON（多半是 me 失效被踢回登录页）")

    if d.get("code") == -99:
        raise TokenFail("「您没有权限操作」—— 模块 me 失效或该模块未对本账号开放")
    if d.get("code") not in (0, "0"):
        raise RuntimeError("业务码 %s：%s" % (d.get("code"), str(d.get("msg"))[:120]))
    return d


def fetch_all(op, me, path, extra=None, page_size=100, max_pages=10):
    """一次要 100 条（全校社团 81 个，一页拿全）；万一超过再翻页。"""
    rows = []
    seen = set()
    page = 1
    while page <= max_pages:
        query = {"pageIndex": page, "pageSize": page_size}
        if extra:
            query.update(extra)
        d = api(op, me, path, None, query)
        batch = d.get("data") or []
        for it in batch:
            k = it.get("id")
            if k in seen:
                continue
            seen.add(k)
            rows.append(it)
        total = d.get("count") or 0
        if not batch or len(rows) >= total or page >= (d.get("totalPages") or 1):
            break
        page += 1
    return rows


def dwidth(s):
    """中文按 2 列宽算，避免表格错位。"""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in str(s))


def pad(s, width):
    s = str(s)
    return s + " " * max(0, width - dwidth(s))


def clip(s, n):
    s = str(s or "")
    return s if dwidth(s) <= n else s[: max(1, n // 2 - 1)] + "…"


def club_row(c):
    """把一条社团记录压成公开字段。"""
    zd = c.get("zddw") or {}
    lb = c.get("lb") or {}
    fzr = c.get("fzr") or {}
    js = c.get("stjs") or {}
    members = c.get("rs") or c.get("stcys")
    return {
        "名称": (c.get("qc") or "").strip(),
        "简称": (c.get("jc") or "").strip(),
        "类别": lb.get("mc") or "",
        "类别序": lb.get("px") or 99,
        "指导单位": zd.get("mc") or "",
        "负责人": fzr.get("xm") or "",
        "人数": members,
        "学年": js.get("mc") or "",
        "有效": bool(c.get("sfyx")),
        "id": c.get("id"),
    }


def print_clubs(rows, title):
    if not rows:
        print("（没有匹配的社团）")
        return
    groups = {}
    for r in rows:
        groups.setdefault((r["类别序"], r["类别"] or "未分类"), []).append(r)

    print("%s 共 %d 个（%s）\n" % (title, len(rows), rows[0]["学年"] or "当前学年"))
    for (px, cat) in sorted(groups):
        items = groups[(px, cat)]
        print("【%s】%d 个" % (cat, len(items)))
        w1 = max(dwidth(clip(r["名称"], 30)) for r in items)
        w2 = max(dwidth(clip(r["指导单位"], 18)) for r in items)
        for r in sorted(items, key=lambda x: x["名称"]):
            line = "  %s  %s  %s" % (
                pad(clip(r["名称"], 30), w1),
                pad(clip(r["指导单位"], 18), w2),
                r["负责人"] or "—",
            )
            if r["人数"]:
                line += "  %s人" % r["人数"]
            print(line)
        print()


STATUS_LABEL = {"yrz": "预热中", "zmz": "招募中", "jxz": "进行中", "yjs": "已结束", "all": "全部"}


def as_local(s):
    """ISO 时间串 → 本地 naive datetime（接口给的是 UTC）。"""
    if not s:
        return None
    try:
        return (datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
                .astimezone().replace(tzinfo=None))
    except Exception:
        return None


def fmt_dt(s, with_year=False):
    d = as_local(s)
    if not d:
        return "—"
    return d.strftime("%Y-%m-%d %H:%M" if with_year else "%m-%d %H:%M")


def xuehao(info):
    """userId 形如 xs_123456789012_xxx，中间那段是学号。"""
    uid = str(info.get("userId") or "").strip()
    parts = uid.split("_")
    if len(parts) >= 2 and parts[1].isdigit():
        return parts[1]
    if uid.isdigit():
        return uid
    raise TokenFail("缓存里没有学号（userId=%r），请刷新智慧团委模块令牌" % uid)


def activity_row(a):
    fl = a.get("fl") or {}
    return {
        "名称": (a.get("mc") or "").strip(),
        "分类": fl.get("mc") or "",
        "报名起": as_local(a.get("bmks")),
        "报名止": as_local(a.get("bmjs")),
        "活动起": as_local(a.get("hdks")),
        "活动止": as_local(a.get("hdjs")),
        "联系人": a.get("lxr") or "",
        "已报名": bool(a.get("dqrsfybm")),
        "id": a.get("id"),
    }


def print_activities(rows, title, total=None):
    if not rows:
        print("%s\n\n（暂无可显示的活动）" % title)
        return
    print("%s\n" % title)
    w1 = max(dwidth(clip(r["名称"], 34)) for r in rows)
    w2 = max(dwidth(clip(r["分类"], 10)) for r in rows)
    print("  %s  %s  %s  %s  %s" % (
        pad("名称", w1), pad("分类", w2), pad("报名截止", 13), pad("活动时间", 21), "联系人"))
    for r in rows:
        span = "%s~%s" % (r["活动起"].strftime("%m-%d %H:%M") if r["活动起"] else "—",
                          r["活动止"].strftime("%m-%d %H:%M") if r["活动止"] else "—")
        line = "  %s  %s  %s  %s  %s" % (
            pad(clip(r["名称"], 34), w1),
            pad(clip(r["分类"], 10), w2),
            pad(r["报名止"].strftime("%m-%d %H:%M") if r["报名止"] else "—", 13),
            pad(span, 21),
            r["联系人"] or "—",
        )
        if r["已报名"]:
            line += "  ✓已报名"
        print(line)
    if total and total > len(rows):
        print("\n（共 %d 个，只显示前 %d 个；加 --limit 看更多）" % (total, len(rows)))


def print_hours(items, title=None):
    if not items:
        print("%s：暂无记录" % (title or "志愿时长"))
        return
    total = sum(float(i.get("fwzsc") or 0) for i in items)
    hours = sum(float(i.get("fwsc") or 0) for i in items)
    traffic = sum(float(i.get("jtsc") or 0) for i in items)
    train = sum(float(i.get("pxsc") or 0) for i in items)
    if title:
        print("%s（共 %d 个，合计 %.1f 小时）\n" % (title, len(items), total))
    else:
        print("志愿时长合计 %.1f 小时 · %d 个活动" % (total, len(items)))
        parts = []
        if hours:
            parts.append("服务 %.1f" % hours)
        if traffic:
            parts.append("交通 %.1f" % traffic)
        if train:
            parts.append("培训 %.1f" % train)
        print("（%s）\n" % " / ".join(parts) if parts else "")

    w1 = max(dwidth(clip((i.get("hd") or {}).get("mc") or "", 30)) for i in items)
    w2 = max(dwidth(clip(((i.get("hd") or {}).get("fl") or {}).get("mc") or "—", 10))
             for i in items)
    print("  %s  %s  %s  %s  %s" % (
        pad("活动名称", w1), pad("分类", w2), pad("时长", 6), pad("审核状态", 10), "报名时间"))
    for i in items:
        hd = i.get("hd") or {}
        fl = hd.get("fl") or {}
        st = i.get("shzt") or {}
        print("  %s  %s  %s  %s  %s" % (
            pad(clip(hd.get("mc") or "", 30), w1),
            pad(clip(fl.get("mc") or "—", 10), w2),
            pad("%.1fh" % float(i.get("fwzsc") or 0), 6),
            pad(clip(st.get("label") or "—", 10), 10),
            fmt_dt(i.get("bmsj"), with_year=True),
        ))


def compact_hours(items):
    """压成公开字段（丢掉手机号/身份证/学籍信息）。"""
    out = []
    for i in items:
        hd = i.get("hd") or {}
        out.append({
            "activity": (hd.get("mc") or "").strip(),
            "category": (hd.get("fl") or {}).get("mc") or "",
            "hours": float(i.get("fwzsc") or 0),
            "serviceHours": float(i.get("fwsc") or 0),
            "trafficHours": float(i.get("jtsc") or 0),
            "trainHours": float(i.get("pxsc") or 0),
            "status": (i.get("shzt") or {}).get("label") or "",
            "signedAt": fmt_dt(i.get("bmsj"), with_year=True),
        })
    return out


def main():
    args = sys.argv[1:]
    cmd = args[0] if args and not args[0].startswith("-") else "clubs"

    def opt(name, default=None):
        if name in args:
            i = args.index(name)
            if i + 1 < len(args):
                return args[i + 1]
        return default

    if cmd not in ("clubs", "my", "activities", "my-activity", "hours"):
        print(__doc__)
        return 1

    def need(mods, key):
        me = mods.get(key)
        if not me:
            raise TokenFail("缓存里没有 %s 的令牌" % key)
        return me

    import subprocess

    def _run_once():
        info = load_modules()
        mods = info.get("modules") or {}
        op = open_session()
        result = None

        if cmd in ("clubs", "my"):
            key = "st-stck" if cmd == "clubs" else "st-wdst"
            me = need(mods, key)
            path = "st/stck/stck/ajaxList" if cmd == "clubs" else "st/wdst/wdst/ajaxList"
            rows = [club_row(c) for c in fetch_all(op, me, path)]
            if cmd == "clubs":
                cat = opt("--category")
                kw = opt("--search")
                if cat:
                    rows = [r for r in rows if cat in r["类别"]]
                if kw:
                    rows = [r for r in rows if kw in r["名称"] or kw in r["指导单位"]
                            or kw in r["负责人"] or kw in r["类别"]]
                print_clubs(rows, "全校社团")
            else:
                print_clubs(rows, "我的社团")
            result = {"count": len(rows), "items": rows}

        elif cmd in ("activities", "my-activity"):
            if cmd == "activities":
                status = opt("--status", "zmz")
                if status not in STATUS_LABEL:
                    raise RuntimeError("--status 只能是 %s" % " / ".join(STATUS_LABEL))
                me = need(mods, "zyz-hdzx")
                path = "zyz/hdzx/ajaxList"
            else:
                status = opt("--status", "all")
                me = need(mods, "zyz-wdhd")
                path = "zyz/wdhd/ajaxList"
            limit = int(opt("--limit", 20))
            query = {"queryType": status, "page": 1, "limit": limit}
            kw = opt("--search")
            if kw:
                query["xmmc"] = kw
            d = api(op, me, path, None, query, method="GET")
            items = d.get("data") or []
            total = d.get("count") or len(items)
            if cmd == "activities":
                label = STATUS_LABEL.get(status, status)
                rows = [activity_row(a) for a in items]
                print_activities(rows, "志愿活动 · %s（共 %s 个）" % (label, total), total=total)
                result = {"count": len(rows), "total": total, "items": rows}
            else:
                # 我报名的活动与「我的时长」同构（同一个表），直接按时长表展示
                print_hours(items, title="我报名的志愿活动")
                result = {"count": len(items), "total": total, "items": compact_hours(items)}

        elif cmd == "hours":
            me = need(mods, "zyz-grzl")
            xh = xuehao(info)
            # 这个老接口用 page/limit（不是 pageIndex/pageSize）
            d = api(op, me, "zyz/zyzck/hdsc/ajaxList", None,
                    {"xh": xh, "page": 1, "limit": 100}, method="GET")
            items = d.get("data") or []
            print_hours(items)
            result = {
                "xuehao": xh,
                "count": len(items),
                "totalHours": sum(float(i.get("fwzsc") or 0) for i in items),
                "items": compact_hours(items),
            }

        out = opt("--json")
        if out and result is not None:
            with open(out, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=1, default=str)
            print("已写入 %s（%d 条）" % (out, result.get("count", 0)))

    attempted_refresh = False
    for attempt in (1, 2):
        try:
            _run_once()
            return 0
        except TokenFail as e:
            if attempt == 1 and os.path.exists(REFRESH_SCRIPT):
                attempted_refresh = True
                sys.stderr.write("智慧团委模块令牌异常（%s），尝试纯 HTTP 自动刷新…\n" % e)
                ref_cmd = [sys.executable, REFRESH_SCRIPT, "--cache", CACHE]
                try:
                    rr = subprocess.run(ref_cmd, capture_output=True, text=True, timeout=60)
                except Exception as re_err:
                    sys.stderr.write("纯 HTTP 刷新执行失败：%s\n" % re_err)
                    rr = None
                if rr is not None and rr.returncode == 0:
                    if rr.stdout.strip():
                        sys.stderr.write("%s\n" % rr.stdout.strip())
                    continue
                if rr is not None:
                    detail = (rr.stderr or rr.stdout or "").strip()
                    if detail:
                        sys.stderr.write("%s\n" % detail)
            sys.stderr.write("%s\n" % e)
            if attempted_refresh:
                sys.stderr.write("处理：已尝试纯 HTTP 自动刷新仍失败，可运行 scripts/capture-zhtw.sh 兜底\n")
            else:
                sys.stderr.write("处理：运行 scripts/refresh-zhtw-menu.py（或 scripts/capture-zhtw.sh 兜底）重抓模块令牌\n")
            return 2
        except NetworkDown as e:
            sys.stderr.write("%s\n" % e)
            sys.stderr.write("判定为网络故障（不是认证问题），稍后重试即可\n")
            return 5
        except RuntimeError as e:
            sys.stderr.write("%s\n" % e)
            return 3
    return 2


if __name__ == "__main__":
    sys.exit(main())
