#!/usr/bin/env python3
"""抓取南理工教务系统（bkjw，强智科技）的各类数据 —— 纯 HTTP，不用浏览器

与 fetch-jw-schedule.py 共用同一份 cookie 缓存（bkjw 的 JSESSIONID + MOD_AUTH_CAS）。
实测：整套「教务」菜单只要这两个 cookie 就全通，不需要门户、不需要验证码。

支持的 kind:
    schedule   学期理论课表（同 fetch-jw-schedule.py，这里不重复实现，直接调用）
    grades     课程成绩（POST /njlgdx/kscj/cjcx_list）
    exams      考试安排（GET  /njlgdx/xsks/xsksap_list）
    profile    学籍卡片（GET  /njlgdx/grxx/xsxx）
    modules    教务菜单目录（GET  /njlgdx/framework/main.jsp，列出所有模块入口）
    classrooms 教室课表 / 空闲教室（POST /njlgdx/kbcx/kbxx_classroom_ifr）
    page       任意站内页面的通用抓取
    plan       培养方案 / 执行计划（POST /njlgdx/pyfa/pyfa_query，按学期查课程与学分）
    xk-rounds  选课轮次查询（只读 GET 选课中心与预选列表）
    courses    全校课程检索与可选冲突检测（只读 POST /njlgdx/kbcx/kbxx_kc_ifr）
    xk-courses 选课中心内页查询（只读 GET getXkInfo：可选课/余量/已选课/冲突）
    xk-enroll  单次选课提交（默认仅预览，显式 --confirm 才 POST processXk）
    xk-drop    单次退选提交（默认仅预览，显式 --confirm 才 POST processTx）

用法:
    fetch-jw-data.py <kind> [--out PATH] [--cache PATH] [--auto-capture]
                     [--semester 2026-2027-1] [--course 关键词]
                     [--teacher 姓名] [--classroom 教室]
                     [--dept 开课院系] [--student-dept 上课院系] [--attr 课程属性]
                     [--check-conflicts] [--only-no-conflict] [--limit 50]
                     [--years 4] [--start-year 2026]
退出码: 0 成功 / 2 需要重新登录 / 3 其他错误
"""

import argparse
import datetime
import html as htmllib
import importlib.util
import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import njust_config as cfg  # noqa: E402

DEFAULT_CACHE = os.path.expanduser("~/.config/njust/jw-cookie.json")
AUTO_LOGIN_TIMEOUT = cfg.AUTO_LOGIN_TIMEOUT
BROWSER_CAPTURE_TIMEOUT = cfg.BROWSER_CAPTURE_TIMEOUT

MAINT_PAT = cfg.MAINT_PAT
ServiceDown = cfg.ServiceDown
NetworkDown = cfg.NetworkDown
BASE = os.environ.get("NJUST_BKJW_BASE") or "https://bkjw.njust.edu.cn"
MAIN = "/njlgdx/framework/main.jsp"

# kind -> (method, path, referer)
ROUTES = {
    "grades": ("POST", "/njlgdx/kscj/cjcx_list", "/njlgdx/kscj/cjcx_query?Ves632DSdyV=NEW_XSD_XJCJ"),
    "exams": ("GET", "/njlgdx/xsks/xsksap_list", "/njlgdx/xsks/xsksap_query?Ves632DSdyV=NEW_XSD_KSBM"),
    "profile": ("GET", "/njlgdx/grxx/xsxx?Ves632DSdyV=NEW_XSD_XJCJ", MAIN),
    "modules": ("GET", MAIN, MAIN),
}


def strip_tags(s):
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    return htmllib.unescape(re.sub(r"<[^>]+>", "", s)).replace("\xa0", " ").strip()


def clean_cell(s):
    return re.sub(r"\s+", " ", strip_tags(s)).strip()


def cookies_from(cache):
    base_host = urllib.parse.urlparse(BASE).hostname or "bkjw.njust.edu.cn"
    jars = [
        c for c in (cache.get("cookies") or [])
        if "bkjw.njust.edu.cn" in (c.get("domain") or "") or base_host in (c.get("domain") or "")
    ]
    if not jars:
        raise PermissionError("缓存里没有 bkjw 的 cookie")
    return "; ".join("%s=%s" % (c["name"], c["value"]) for c in jars)


def _decode_bytes(raw):
    """优先 UTF-8；遇到 GBK 错误页/alert（产生替换字符）时回退 gb18030。"""
    text = raw.decode("utf-8", "replace")
    if "\ufffd" in text:
        alt = raw.decode("gb18030", "replace")
        if alt.count("\ufffd") < text.count("\ufffd"):
            return alt
    return text


def request(cache, kind, data=None, path_override=None, method_override=None, referer_override=None):
    if path_override:
        method = (method_override or "GET").upper()
        path = path_override
        ref = referer_override or MAIN
    else:
        method, path, ref = ROUTES[kind]
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    headers = {
        "Cookie": cookies_from(cache),
        "User-Agent": cache.get("ua") or "Mozilla/5.0",
        "Referer": BASE + ref,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(BASE + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            final_url = r.geturl() or ""
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise PermissionError("cookie 已失效（HTTP %d）" % e.code) from e
        if e.code >= 500 or e.code == 429:
            raise ServiceDown("教务 HTTP %d（疑似维护/过载）" % e.code) from e
        raise
    except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError) as e:
        raise NetworkDown("网络层故障：%s" % (getattr(e, "reason", None) or e)) from e
    if "error.njust.edu.cn" in final_url:
        raise ServiceDown("教务跳转错误页（%s，%d 字节）" % (final_url.split("?")[0], len(raw)))
    text = _decode_bytes(raw)
    if 'type="password"' in text or "请先登录系统" in text:
        raise PermissionError("cookie 已失效，跳回登录页")
    # 维护页通常仍是 200，且不含登录表单 —— 只能靠关键词认。
    m = MAINT_PAT.search(text)
    if m or "出错啦" in text or "系统开小差了" in text:
        hit = m.group(0) if m else "出错啦"
        raise ServiceDown("教务返回维护页（命中「%s」，%d 字节）" % (hit, len(raw)))
    return text, len(raw)


def request_json(cache, path, data, referer=None):
    """发送单次 AJAX POST（绝不自动重试），用于 processXk / processTx。"""
    body = urllib.parse.urlencode(data or {}).encode("utf-8")
    headers = {
        "Cookie": cookies_from(cache),
        "User-Agent": cache.get("ua") or "Mozilla/5.0",
        "Referer": BASE + (referer or MAIN),
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest",
    }
    req = urllib.request.Request(BASE + path, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            final_url = r.geturl() or ""
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise PermissionError("cookie 已失效（HTTP %d）" % e.code) from e
        if e.code >= 500 or e.code == 429:
            raise ServiceDown("教务 HTTP %d（疑似维护/过载）" % e.code) from e
        raise
    except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError) as e:
        raise NetworkDown("网络层故障：%s" % (getattr(e, "reason", None) or e)) from e
    if "error.njust.edu.cn" in final_url:
        raise ServiceDown("教务跳转错误页（%s，%d 字节）" % (final_url.split("?")[0], len(raw)))
    text = _decode_bytes(raw).strip()
    if 'type="password"' in text or "请先登录系统" in text:
        raise PermissionError("cookie 已失效，跳回登录页")
    try:
        return json.loads(text)
    except ValueError as e:
        m = MAINT_PAT.search(text)
        if m or "出错啦" in text:
            raise ServiceDown("教务返回错误页（%d 字节）" % len(raw)) from e
        raise RuntimeError("选课接口返回非 JSON（%s）：%s" % (e, text[:200])) from e


# ---------------- 解析 ----------------

def parse_table(html_text, table_id="dataList"):
    """解析强智的列表页：第一行 th 作表头，其余 tr 作数据行。"""
    m = re.search(r'<table[^>]*id="%s"[^>]*>(.*?)</table>' % table_id, html_text, re.S)
    if not m:
        return None, []
    inner = m.group(1)
    head = []
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", inner, re.S):
        ths = re.findall(r"<th[^>]*>(.*?)</th>", tr, re.S)
        if ths:
            head = [clean_cell(x) for x in ths]
            continue
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if not tds:
            continue
        cells = [clean_cell(x) for x in tds]
        if not any(cells):
            continue
        rows.append(cells)
    items = []
    for cells in rows:
        rec = {}
        for i, v in enumerate(cells):
            key = head[i] if i < len(head) else "col%d" % i
            rec[key] = v
        items.append(rec)
    return head, items


def parse_profile(html_text):
    """学籍卡片：值单元格以 &nbsp; 开头，标签单元格不带；按 tr 内顺序配对。"""
    m = re.search(r'<table[^>]*id="xjkpTable"[^>]*>(.*?)</table>', html_text, re.S)
    if not m:
        return {}
    out = {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(1), re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if len(cells) < 2:
            continue
        pending = None
        for raw in cells:
            is_value = raw.lstrip().startswith("&nbsp;") or raw.lstrip().startswith("\xa0")
            txt = clean_cell(raw)
            if is_value:
                if pending and txt:
                    out[pending] = txt
                pending = None
            else:
                # 「院系：设计科学与艺术学院」这种内嵌冒号的直接拆
                if re.match(r"^[^：:]{1,8}[：:]", txt):
                    k, v = re.split(r"[：:]", txt, 1)
                    if v.strip():
                        out[k.strip()] = v.strip()
                    else:
                        pending = k.strip()
                elif txt and len(txt) <= 8:
                    pending = txt
                else:
                    pending = None
    return out


def visible_text(html_text, limit=3500):
    t = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html_text)
    t = re.sub(r"<br\s*/?>|</tr>|</p>|</div>", "\n", t, flags=re.I)
    t = htmllib.unescape(re.sub(r"<[^>]+>", " ", t)).replace("\xa0", " ")
    t = re.sub(r"[ \t]+", " ", t)
    lines = [ln.strip() for ln in t.split("\n")]
    lines = [ln for ln in lines if ln and not ln.startswith("Copyright")]
    t = "\n".join(lines)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t[:limit] + ("\n…（截断）" if len(t) > limit else "")


def parse_all_tables(html_text):
    out = []
    for m in re.finditer(r'<table([^>]*)>(.*?)</table>', html_text, re.S):
        attrs, inner = m.group(1), m.group(2)
        tid = re.search(r'id="([^"]+)"', attrs)
        head, rows = [], []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", inner, re.S):
            ths = re.findall(r"<th[^>]*>(.*?)</th>", tr, re.S)
            if ths:
                head = [clean_cell(x) for x in ths]
                continue
            tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
            cells = [clean_cell(x) for x in tds]
            if cells and any(cells):
                rows.append(cells)
        if not rows:
            continue
        out.append({
            "id": tid.group(1) if tid else "",
            "columns": head,
            "rows": rows[:80],
            "rowCount": len(rows),
        })
    return out


MASK_KEYS = ("身份证", "证件号", "考生号", "入学考号", "电话", "手机", "邮箱", "家庭地址", "住址", "银行卡")


def mask_sensitive(prof):
    """身份证/电话这类字段只留首尾，避免整串进模型上下文。"""
    out = {}
    for k, v in prof.items():
        if any(m in k for m in MASK_KEYS) and len(v) > 6:
            out[k] = v[:4] + "*" * (len(v) - 8) + v[-4:] if len(v) > 8 else v[:2] + "*" * (len(v) - 2)
        else:
            out[k] = v
    return out


SLOTS = ["010203", "0405", "0607", "080910", "111213"]
WD = ["一", "二", "三", "四", "五", "六", "日"]
CAMPUS = {"4y": "江阴校区", "01": "孝陵卫"}

XK_CENTER_PATH = "/njlgdx/xk/AccessToXk?Ves632DSdyV=NEW_XSD_PYGL"
XK_PRESELECT_PATH = "/njlgdx/xkgl/xsyxgl"
COURSE_QUERY_PATH = "/njlgdx/kbcx/kbxx_kc_ifr"
COURSE_QUERY_REFERER = "/njlgdx/kbcx/kbxx_kc"
SLOT_TO_PERIOD = {
    "010203": "01-03",
    "0405": "04-05",
    "0607": "06-07",
    "080910": "08-10",
    "111213": "11-13",
    "14": "14-14",
}

_ALERT_RE = re.compile(r"""alert\s*\(\s*(['"])((?:\\.|(?!\1).)*)\1\s*\)""")
_WEEK_PAREN_RE = re.compile(r"[（(]([^()（）]*周[^()（）]*)[）)]")
_WEEK_INLINE_RE = re.compile(r"(\d[\d,\-\s]*(?:[（(]\s*周\s*[）)]|周))")


def _js_unescape(s):
    s = s.replace(r"\'", "'").replace(r'\"', '"')
    s = s.replace(r"\n", "\n").replace(r"\r", "\r").replace(r"\t", "\t")
    s = s.replace(r"\\", "\\")
    return htmllib.unescape(s)


def _extract_alerts(html_text):
    notices = []
    seen = set()
    for _, raw in _ALERT_RE.findall(html_text):
        msg = _js_unescape(raw).strip()
        if msg and msg not in seen:
            seen.add(msg)
            notices.append(msg)
    return notices


def _read_balanced_js(text, start_idx, open_ch, close_ch):
    """从 open_ch 后的位置读取到匹配的 close_ch，跳过引号内容。"""
    depth = 1
    i = start_idx
    n = len(text)
    in_quote = None
    while i < n and depth > 0:
        ch = text[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
        else:
            if ch in ("'", '"'):
                in_quote = ch
            elif ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
                if depth == 0:
                    return text[start_idx:i], i + 1
        i += 1
    return None, start_idx


def _parse_js_args(arg_str):
    """解析 JS 数组/参数列表中的字符串参数（兼容单/双引号与转义）。"""
    args = []
    i = 0
    n = len(arg_str)
    while i < n:
        while i < n and arg_str[i] in " \t\r\n,":
            i += 1
        if i >= n:
            break
        if arg_str[i] in ("'", '"'):
            q = arg_str[i]
            i += 1
            buf = []
            while i < n:
                ch = arg_str[i]
                if ch == "\\" and i + 1 < n:
                    buf.append(arg_str[i:i + 2])
                    i += 2
                    continue
                if ch == q:
                    i += 1
                    break
                buf.append(ch)
                i += 1
            args.append(_js_unescape("".join(buf)).strip())
        else:
            start = i
            while i < n and arg_str[i] != ",":
                i += 1
            val = arg_str[start:i].strip()
            if val in ("null", "undefined"):
                val = ""
            args.append(val)
    return args


def _build_xk_entry_path(jx0502zbid, jx0502id, xklb):
    if not (jx0502zbid or jx0502id or xklb):
        return ""
    return "/njlgdx/xk/getXkInfo?jx0502zbid=%s&jx0502id=%s&xklb=%s" % (
        urllib.parse.quote(jx0502zbid, safe=""),
        urllib.parse.quote(jx0502id, safe=""),
        urllib.parse.quote(xklb, safe=""),
    )


def _eval_js_literal(expr):
    """安全求值强智选课 JS 里简单的字面量表达式（字符串/拼接/整数/浮点）。"""
    s = (expr or "").strip()
    if not s:
        return ""
    if "+" in s:
        parts = []
        i = 0
        n = len(s)
        while i < n:
            while i < n and s[i] in " \t\r\n":
                i += 1
            if i >= n:
                break
            if s[i] in ("'", '"'):
                q = s[i]
                i += 1
                buf = []
                while i < n:
                    ch = s[i]
                    if ch == "\\" and i + 1 < n:
                        buf.append(s[i:i + 2])
                        i += 2
                        continue
                    if ch == q:
                        i += 1
                        break
                    buf.append(ch)
                    i += 1
                parts.append(_js_unescape("".join(buf)))
            elif s[i] == "+":
                i += 1
            else:
                j = s.find("+", i)
                tok = (s[i:] if j < 0 else s[i:j]).strip()
                parts.append(tok)
                i = n if j < 0 else j + 1
        return "".join(parts)
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return _js_unescape(s[1:-1])
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return s


def _parse_js_tmpkc_blocks(html_text, array_name):
    """解析强智多行 tmpKc JS 块赋值：
    var tmpKc = Array(); tmpKc[0] = ...; if("a"=="b"){ tmpKc[5] = 1; }else{ tmpKc[5] = "0"; } <array_name>[i] = tmpKc;
    """
    pat = re.compile(
        r"var\s+tmpKc\s*=\s*(?:new\s+)?Array\s*\(\s*\)\s*;(.*?)"
        + re.escape(array_name)
        + r"\s*\[\s*(\d+)\s*\]\s*=\s*tmpKc\s*;",
        re.S,
    )
    if_re = re.compile(
        r"""if\s*\(\s*(['"]?)([^'"=]*)\1\s*==\s*(['"]?)([^'")\s]*)\3\s*\)\s*\{([^}]*)\}\s*(?:else\s*\{([^}]*)\})?""",
        re.S,
    )
    assign_re = re.compile(r"tmpKc\s*\[\s*(\d+)\s*\]\s*=\s*([^;]+);")
    indexed = []
    for m in pat.finditer(html_text):
        body = m.group(1)
        idx = int(m.group(2))
        row = {}

        def _apply_cond(cm):
            left, right = cm.group(2), cm.group(4)
            chosen = cm.group(5) if left == right else (cm.group(6) or "")
            return chosen

        resolved = if_re.sub(_apply_cond, body)
        for am in assign_re.finditer(resolved):
            row[int(am.group(1))] = _eval_js_literal(am.group(2))
        indexed.append((idx, row))
    indexed.sort(key=lambda pair: pair[0])
    return [row for _, row in indexed]


def _to_str(val):
    if val is None:
        return ""
    return str(val).strip()


def _to_int_or_str(val):
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, int):
        return val
    s = _to_str(val)
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    return s


def parse_xk_center(html_text):
    """解析正式选课中心页 /njlgdx/xk/AccessToXk 的轮次与公告（纯函数，只读）。"""
    notices = _extract_alerts(html_text)
    indexed = []
    pushed = []

    # 真实强智格式：多行 var tmpKc = Array(); tmpKc[0]=...; xkkcData[i] = tmpKc;
    for idx, row in enumerate(_parse_js_tmpkc_blocks(html_text, "xkkcData")):
        vals = [_to_str(row.get(k, "")) for k in range(9)]
        rec = {
            "semester": vals[0],
            "category": vals[1],
            "stage": vals[2],
            "stageType": vals[3],
            "startTime": vals[4],
            "endTime": vals[5],
            "jx0502zbid": vals[6],
            "jx0502id": vals[7],
            "xklb": vals[8],
            "entryPath": _build_xk_entry_path(vals[6], vals[7], vals[8]),
        }
        indexed.append((idx, rec))

    pat = re.compile(
        r"xkkcData\s*(?:\[\s*(\d+)\s*\]\s*=\s*(new\s+Array\s*\(|\[)|\.push\s*\(\s*(new\s+Array\s*\(|\[))"
    )
    pos = 0
    while True:
        m = pat.search(html_text, pos)
        if not m:
            break
        idx_str = m.group(1)
        opener = m.group(2) or m.group(3)
        open_ch, close_ch = ("[", "]") if opener == "[" else ("(", ")")
        inner, end_pos = _read_balanced_js(html_text, m.end(), open_ch, close_ch)
        if inner is None:
            pos = m.end()
            continue
        pos = end_pos
        vals = _parse_js_args(inner)
        while len(vals) < 9:
            vals.append("")
        rec = {
            "semester": vals[0],
            "category": vals[1],
            "stage": vals[2],
            "stageType": vals[3],
            "startTime": vals[4],
            "endTime": vals[5],
            "jx0502zbid": vals[6],
            "jx0502id": vals[7],
            "xklb": vals[8],
            "entryPath": _build_xk_entry_path(vals[6], vals[7], vals[8]),
        }
        if idx_str is not None:
            indexed.append((int(idx_str), rec))
        else:
            pushed.append(rec)

    indexed.sort(key=lambda pair: pair[0])
    rounds = [rec for _, rec in indexed] + pushed
    seen = set()
    for r in rounds:
        key = (
            r["semester"], r["category"], r["stage"],
            r["startTime"], r["endTime"],
            r["jx0502zbid"], r["jx0502id"], r["xklb"],
        )
        seen.add(key)

    # 兼容静态渲染的 <table id="tbKxkc">
    tbl = re.search(r'<table[^>]*id=["\']tbKxkc["\'][^>]*>(.*?)</table>', html_text, re.S | re.I)
    if tbl:
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tbl.group(1), re.S | re.I):
            if re.search(r"<th\b", tr, re.I):
                continue
            tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)
            if len(tds) < 5:
                continue
            cells = [clean_cell(td) for td in tds]
            if not any(cells):
                continue
            row_joined = "".join(cells)
            if "暂无" in row_joined or "没有" in row_joined or "学年学期" in cells[0] or "学年学期" in (cells[1] if len(cells) > 1 else ""):
                continue

            zbid = jxid = xklb = ""
            m_href = re.search(r"getXkInfo\?([^\"'\s>]+)", tr)
            if m_href:
                qs = dict(urllib.parse.parse_qsl(htmllib.unescape(m_href.group(1)), keep_blank_values=True))
                zbid = qs.get("jx0502zbid", "")
                jxid = qs.get("jx0502id", "")
                xklb = qs.get("xklb", "")

            offset = 1 if cells[0].isdigit() and len(cells) >= 6 else 0
            if len(cells) - offset >= 7:
                sem, cat, stage, stage_type, start_t, end_t = cells[offset:offset + 6]
            elif len(cells) - offset >= 5:
                sem, cat, stage, start_t, end_t = cells[offset:offset + 5]
                stage_type = ""
            else:
                continue

            rec = {
                "semester": sem,
                "category": cat,
                "stage": stage,
                "stageType": stage_type,
                "startTime": start_t,
                "endTime": end_t,
                "jx0502zbid": zbid,
                "jx0502id": jxid,
                "xklb": xklb,
                "entryPath": _build_xk_entry_path(zbid, jxid, xklb),
            }
            key = (sem, cat, stage, start_t, end_t, zbid, jxid, xklb)
            if key not in seen:
                seen.add(key)
                rounds.append(rec)

    return rounds, notices


def parse_xk_preselect(html_text):
    """解析预选管理页 /njlgdx/xkgl/xsyxgl 的轮次与公告（纯函数，只读）。"""
    notices = _extract_alerts(html_text)
    rounds = []
    for table_html in re.findall(r"<table[^>]*>(.*?)</table>", html_text, re.S | re.I):
        if "comeInXk" not in table_html and not (
            "选课阶段" in table_html and "选课开始时间" in table_html
        ):
            continue
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", table_html, re.S | re.I):
            if re.search(r"<th\b", tr, re.I):
                continue
            tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)
            if len(tds) < 6:
                continue
            cells = [clean_cell(td) for td in tds]
            if not any(cells):
                continue
            row_joined = "".join(cells)
            if "暂无" in row_joined or "没有" in row_joined:
                continue
            if "学年学期" in cells[0] or (len(cells) > 1 and "学年学期" in cells[1]):
                continue
            m_id = re.search(r"""comeInXk\s*\(\s*['"]([^'"]*)['"]""", tr)
            jx0502id = _js_unescape(m_id.group(1)).strip() if m_id else ""
            if len(cells) >= 7 and cells[0].isdigit():
                sem, cat, stage, start_t, end_t = cells[1:6]
            else:
                sem, cat, stage, start_t, end_t = cells[0:5]
            rounds.append({
                "semester": sem,
                "category": cat,
                "stage": stage,
                "startTime": start_t,
                "endTime": end_t,
                "jx0502id": jx0502id,
                "entryPath": "/njlgdx/xkgl/xsyxxk",
            })
    return rounds, notices


_BR_SPLIT_RE = re.compile(r"(?i)<br\s*/?>|\r?\n")


def parse_week_ranges(text):
    """将 '(4-6,8-15,17-18周)' 或 '4-6,8-18周'（可含 <br />）展开为升序去重周次列表。"""
    if not text:
        return []
    norm = _BR_SPLIT_RE.sub(",", text)
    norm = (
        norm.replace("（", "(")
        .replace("）", ")")
        .replace("，", ",")
        .replace("–", "-")
        .replace("—", "-")
        .replace("～", "-")
    )
    chunks = re.findall(r"([\d,\-\s]+)\s*(?:\(\s*周\s*\)|周)", norm)
    if not chunks:
        stripped = norm.strip("() \t\r\n")
        if re.fullmatch(r"[\d,\-\s]+", stripped):
            chunks = [stripped]
    out = set()
    for chunk in chunks:
        for part in chunk.split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                a_s, b_s = part.split("-", 1)
                a_s, b_s = a_s.strip(), b_s.strip()
                if a_s.isdigit() and b_s.isdigit():
                    a, b = int(a_s), int(b_s)
                    if 0 < a <= b and b - a <= 100:
                        out.update(range(a, b + 1))
            elif part.isdigit():
                v = int(part)
                if v > 0:
                    out.add(v)
    return sorted(out)


def _parse_period_span(p):
    if not p:
        return None
    s = str(p).strip()
    m = re.match(r"^(\d+)(?:\s*-\s*(\d+))?$", s)
    if not m:
        return None
    a = int(m.group(1))
    b = int(m.group(2)) if m.group(2) is not None else a
    if a > b:
        a, b = b, a
    return a, b


def periods_overlap(p1, p2):
    """判断两个节次区间（如 '01-03' 与 '02-04'，或 '14-14'）是否重叠。"""
    s1 = _parse_period_span(p1)
    s2 = _parse_period_span(p2)
    if s1 is None or s2 is None:
        return False
    return s1[0] <= s2[1] and s2[0] <= s1[1]


def _parse_kbcontent1_block(block_html):
    parts = re.split(r"<br\s*/?>", block_html, flags=re.I)
    cleaned = [re.sub(r"\s+", " ", strip_tags(p)).strip() for p in parts]
    while cleaned and not cleaned[-1]:
        cleaned.pop()
    if not any(cleaned):
        return None
    classes = cleaned[0] if len(cleaned) >= 1 else ""
    line1 = cleaned[1] if len(cleaned) >= 2 else ""
    classroom = cleaned[2] if len(cleaned) >= 3 else ""

    weeks_text = ""
    weeks = []
    teacher_name = line1
    m_wk = _WEEK_PAREN_RE.search(line1)
    if m_wk:
        weeks_text = m_wk.group(0).strip()
        weeks = parse_week_ranges(weeks_text)
        teacher_name = re.sub(r"\s+", " ", line1[:m_wk.start()] + line1[m_wk.end():]).strip(" ,，;；")
    else:
        m_wk2 = _WEEK_INLINE_RE.search(line1)
        if m_wk2:
            weeks_text = m_wk2.group(1).strip()
            weeks = parse_week_ranges(weeks_text)
            teacher_name = re.sub(r"\s+", " ", line1[:m_wk2.start()] + line1[m_wk2.end():]).strip(" ,，;；")

    if not any((classes, teacher_name, weeks_text, classroom)):
        return None
    return {
        "classes": classes,
        "teacherName": teacher_name,
        "weeks": weeks,
        "weeksText": weeks_text,
        "classroom": classroom,
    }


def parse_course_grid(html_text):
    """解析全校课程课表网格 /njlgdx/kbcx/kbxx_kc_ifr（自适应 5/6 大节，纯函数）。"""
    tables = re.findall(r"<table[^>]*>(.*?)</table>", html_text, re.S | re.I)
    grid_html = next(
        (t for t in tables if "kbcontent1" in t or ("010203" in t and "0405" in t)),
        None,
    )
    if grid_html is None:
        grid_html = html_text

    trs = re.findall(r"<tr[^>]*>(.*?)</tr>", grid_html, re.S | re.I)
    header_idx = None
    slots_per_day = 0
    slot_labels = []

    for i, tr in enumerate(trs):
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S | re.I)
        if len(cells) >= 8 and (len(cells) - 1) % 7 == 0:
            labels = [re.sub(r"\s+", "", clean_cell(c)) for c in cells[1:]]
            if any(lbl in SLOT_TO_PERIOD or re.fullmatch(r"\d{2,6}", lbl) for lbl in labels):
                header_idx = i
                slots_per_day = (len(cells) - 1) // 7
                slot_labels = labels[:slots_per_day]
                break

    if header_idx is None:
        return []

    expected_cols = 1 + 7 * slots_per_day
    items = []
    for tr in trs[header_idx + 1:]:
        cells = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)
        if len(cells) != expected_cols:
            continue
        course_name = clean_cell(cells[0])
        if not course_name:
            continue
        for idx, cell in enumerate(cells[1:]):
            if "kbcontent1" not in cell:
                continue
            weekday = idx // slots_per_day + 1
            slot_idx = idx % slots_per_day
            slot = slot_labels[slot_idx]
            class_period = SLOT_TO_PERIOD.get(slot, slot)
            for block in re.findall(
                r"""<div[^>]*class=["']?[^"'>]*\bkbcontent1\b[^"'>]*["']?[^>]*>(.*?)</div>""",
                cell,
                re.S | re.I,
            ):
                parsed = _parse_kbcontent1_block(block)
                if not parsed:
                    continue
                items.append({
                    "courseName": course_name,
                    "weekday": weekday,
                    "weekdayLabel": "周" + WD[weekday - 1],
                    "slot": slot,
                    "classPeriod": class_period,
                    "classes": parsed["classes"],
                    "teacherName": parsed["teacherName"],
                    "weeks": parsed["weeks"],
                    "weeksText": parsed["weeksText"],
                    "classroom": parsed["classroom"],
                })
    return items


XK_ENROLL_PATH = "/njlgdx/xk/processXk"
XK_DROP_PATH = "/njlgdx/xk/processTx"
_WD_NAME_MAP = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7}
_TIME_SEG_RE = re.compile(r"星期([一二三四五六日天])\s*[（(]\s*(\d+)\s*(?:-\s*(\d+)\s*)?(?:小)?节\s*[）)]")


def _extract_hidden_val(html_text, field_id):
    m = re.search(
        r"""<input[^>]+(?:id|name)=["']%s["'][^>]*value=["']([^"']*)["']""" % re.escape(field_id),
        html_text,
        re.I,
    )
    if m:
        return htmllib.unescape(m.group(1)).strip()
    m2 = re.search(
        r"""<input[^>]+value=["']([^"']*)["'][^>]*(?:id|name)=["']%s["']""" % re.escape(field_id),
        html_text,
        re.I,
    )
    return htmllib.unescape(m2.group(1)).strip() if m2 else ""


def parse_xk_info(html_text):
    """解析选课内页 /njlgdx/xk/getXkInfo 的可选课、已选课与元数据（纯函数）。"""
    alerts = _extract_alerts(html_text)
    if "xkkcData" not in html_text and "yxkcData" not in html_text and alerts:
        return {
            "blocked": True,
            "notice": "；".join(alerts),
            "meta": {},
            "available": [],
            "selected": [],
        }

    m_title = re.search(r'<div[^>]*class=["\']toolstitle["\'][^>]*>(.*?)</div>', html_text, re.S | re.I)
    m_ktxt = re.search(r'var\s+ktxtzdid\s*=\s*"([^"]*)"', html_text)
    ktxt_set = {x.strip() for x in (m_ktxt.group(1).split(",") if m_ktxt else []) if x.strip()}
    meta = {
        "title": clean_cell(m_title.group(1)) if m_title else "",
        "jx0502id": _extract_hidden_val(html_text, "jx0502id"),
        "jx0502zbid": _extract_hidden_val(html_text, "jx0502zbid"),
        "sfktx": _extract_hidden_val(html_text, "sfktx"),
        "ktxtzdids": sorted(ktxt_set),
    }

    available = []
    for row in _parse_js_tmpkc_blocks(html_text, "xkkcData"):
        jx0404id = _to_str(row.get(11))
        if not jx0404id:
            continue
        available.append({
            "jx0404id": jx0404id,
            "courseName": _to_str(row.get(1)),
            "department": _to_str(row.get(2)),
            "courseAttr": _to_str(row.get(3)),
            "credits": _to_str(row.get(4)),
            "remaining": _to_int_or_str(row.get(5, "")),
            "capacity": _to_int_or_str(row.get(6, "")),
            "teacherName": _to_str(row.get(7)),
            "weeksText": _to_str(row.get(8)),
            "timeText": _to_str(row.get(9)),
            "classroom": _to_str(row.get(10)),
            "courseNo": _to_str(row.get(12)),
            "kcsx": _to_str(row.get(14)),
            "hours": _to_str(row.get(15)),
            "majorDirection": _to_str(row.get(17)),
            "className": _to_str(row.get(18)),
            "groupName": _to_str(row.get(19)),
            "szkcfl": _to_str(row.get(20)),
            "kkzcmx": _to_str(row.get(21)),
            "kcsjmx": _to_str(row.get(22)),
            "seqNo": _to_str(row.get(24)),
            "note": _to_str(row.get(25)),
            "teacherTitle": _to_str(row.get(26)),
            "courseSystem": _to_str(row.get(27)),
            "isGray": _to_str(row.get(28)).lower() == "true",
            "selectedCount": _to_int_or_str(row.get(29, 0)),
            "selectable": _to_str(row.get(30)) != "1",
            "campusExtra": _to_str(row.get(31)),
        })

    selected = []
    for row in _parse_js_tmpkc_blocks(html_text, "yxkcData"):
        jx0404id = _to_str(row.get(0))
        if not jx0404id:
            continue
        is_no_drop = _to_str(row.get(13)) == "1"
        round_zbid = _to_str(row.get(7))
        selected.append({
            "jx0404id": jx0404id,
            "courseName": _to_str(row.get(1)),
            "department": _to_str(row.get(2)),
            "stage": _to_str(row.get(3)),
            "credits": _to_str(row.get(4)),
            "weeksText": _to_str(row.get(5)),
            "timeText": _to_str(row.get(6)),
            "roundZbid": round_zbid,
            "hours": _to_str(row.get(8)),
            "classroom": _to_str(row.get(9)),
            "teacherName": _to_str(row.get(10)),
            "jx0501id": _to_str(row.get(11)),
            "courseAttr": _to_str(row.get(12)),
            "isNoDrop": is_no_drop,
            "canDrop": not is_no_drop,
            "inKtxtzd": (jx0404id in ktxt_set) or (bool(meta["jx0502zbid"]) and round_zbid == meta["jx0502zbid"]),
            "maxCount": _to_int_or_str(row.get(17, "")),
            "selectedCount": _to_int_or_str(row.get(20, "")),
            "courseNo": _to_str(row.get(22)),
        })

    return {
        "blocked": False,
        "notice": "；".join(alerts),
        "meta": meta,
        "available": available,
        "selected": selected,
    }


def _parse_time_seg_slots(text):
    slots = set()
    for m in _TIME_SEG_RE.finditer(text or ""):
        wd = _WD_NAME_MAP.get(m.group(1), 0)
        p1 = int(m.group(2))
        p2 = int(m.group(3)) if m.group(3) else p1
        if p1 > p2:
            p1, p2 = p2, p1
        if 1 <= wd <= 7:
            for p in range(p1, p2 + 1):
                slots.add((wd, p))
    return slots


def _parse_kkzcmx_weeks(kkzcmx):
    weeks = set()
    for tok in (kkzcmx or "").split(","):
        tok = tok.strip()
        if tok.isdigit() and int(tok) > 0:
            weeks.add(int(tok))
    return weeks


def _parse_kcsjmx_slots(kcsjmx):
    slots = set()
    for tok in (kcsjmx or "").split(","):
        tok = tok.strip()
        if tok.isdigit() and len(tok) >= 3:
            wd = int(tok[0])
            p = int(tok[1:])
            if 1 <= wd <= 7 and p > 0:
                slots.add((wd, p))
    return slots


def parse_xk_time_segments(weeks_text, time_text, kkzcmx="", kcsjmx=""):
    """解析选课记录的多时段列表 [(weeks_set, slots_set[(weekday, period_num)])]。

    优先按 <br /> 切分 weeks_text 与 time_text 并逐段配对，避免：
    1) 带 <br /> 的 weeksText 无法被 parse_week_ranges 解析导致漏报冲突；
    2) 强智对多时段课程截断 kcsjmx（只留最后一段）导致漏报前段冲突；
    3) 对多段周次做笛卡尔积导致跨段误报冲突。
    仅在 time_text 无法解析出有效时段时，才回退到 kkzcmx / kcsjmx。
    """
    w_parts = [p.strip() for p in _BR_SPLIT_RE.split(weeks_text or "") if p.strip()]
    t_parts = [p.strip() for p in _BR_SPLIT_RE.split(time_text or "") if p.strip()]
    t_parsed = [(tp, _parse_time_seg_slots(tp)) for tp in t_parts]
    t_valid = [(tp, sl) for tp, sl in t_parsed if sl]

    segments = []
    if t_valid:
        if len(w_parts) == len(t_parts):
            for wp, (_, sl) in zip(w_parts, t_parsed):
                if not sl:
                    continue
                ws = set(parse_week_ranges(wp))
                if ws:
                    segments.append((ws, sl))
        elif len(w_parts) == 1:
            ws = set(parse_week_ranges(w_parts[0]))
            if ws:
                for _, sl in t_valid:
                    segments.append((ws, sl))
        elif len(w_parts) > 1:
            ws = set()
            for wp in w_parts:
                ws.update(parse_week_ranges(wp))
            if ws:
                for _, sl in t_valid:
                    segments.append((ws, sl))
        elif kkzcmx:
            ws = _parse_kkzcmx_weeks(kkzcmx)
            if ws:
                for _, sl in t_valid:
                    segments.append((ws, sl))

    if not segments:
        ws = _parse_kkzcmx_weeks(kkzcmx)
        if not ws and weeks_text:
            ws = set(parse_week_ranges(weeks_text))
        sl = _parse_kcsjmx_slots(kcsjmx)
        if not sl and time_text:
            sl = _parse_time_seg_slots(time_text)
        if ws and sl:
            segments.append((ws, sl))

    return segments


def parse_xk_time_slots(weeks_text, time_text, kkzcmx="", kcsjmx=""):
    """解析选课记录的 (weeks_set, slots_set[(weekday, period_num)])（多时段并集）。"""
    weeks = set()
    slots = set()
    for ws, sl in parse_xk_time_segments(weeks_text, time_text, kkzcmx, kcsjmx):
        weeks.update(ws)
        slots.update(sl)
    return weeks, slots


def annotate_xk_conflicts(available, selected):
    """为选课内页可选课程标注与已选课程的时间冲突（逐段配对检测）。"""
    sel_parsed = []
    for s in selected or []:
        segs = parse_xk_time_segments(s.get("weeksText", ""), s.get("timeText", ""))
        sel_parsed.append((s, segs))

    for it in available or []:
        i_segs = parse_xk_time_segments(
            it.get("weeksText", ""),
            it.get("timeText", ""),
            it.get("kkzcmx", ""),
            it.get("kcsjmx", ""),
        )
        hits = []
        if i_segs:
            for s, s_segs in sel_parsed:
                if s.get("jx0404id") == it.get("jx0404id"):
                    continue
                ow_all = set()
                oslots_all = set()
                for iw, islots in i_segs:
                    for sw, ss in s_segs:
                        ow = iw & sw
                        oslots = islots & ss
                        if ow and oslots:
                            ow_all.update(ow)
                            oslots_all.update(oslots)
                if ow_all and oslots_all:
                    hits.append({
                        "courseName": s.get("courseName", ""),
                        "jx0404id": s.get("jx0404id", ""),
                        "timeText": s.get("timeText", ""),
                        "overlapWeeks": sorted(ow_all),
                        "overlapSlots": ["周%s第%d节" % (WD[w - 1], p) for w, p in sorted(oslots_all)],
                    })
        it["conflict"] = bool(hits)
        it["conflictsWith"] = hits
    return available


def _public_xk_course(it):
    """精简可选课程字段（移除内部拼装参数 kkzcmx/kcsjmx）。"""
    keep = (
        "jx0404id", "courseNo", "courseName", "department", "courseAttr",
        "credits", "remaining", "capacity", "selectedCount", "teacherName",
        "weeksText", "timeText", "classroom", "campusExtra", "groupName", "majorDirection",
        "className", "seqNo", "note", "selectable", "conflict", "conflictsWith",
    )
    return {k: it.get(k) for k in keep if k in it}


def _get_readonly_once_retry(cache, kind, path_override, referer_override=None, delay=1.0):
    """只读 GET：遇瞬态 502/ServiceDown 轻量重试 1 次（写操作绝不重试）。"""
    try:
        return request(
            cache, kind, None,
            path_override=path_override, method_override="GET",
            referer_override=referer_override,
        )
    except ServiceDown:
        if delay > 0:
            time.sleep(delay)
        return request(
            cache, kind, None,
            path_override=path_override, method_override="GET",
            referer_override=referer_override,
        )


def _resolve_xk_round(cache, zbid="", xkid="", xklb="", round_kw=""):
    """解析选课轮次（缺省时实时 GET AccessToXk 匹配）。"""
    zbid = (zbid or "").strip()
    xkid = (xkid or "").strip()
    xklb = (xklb or "").strip()
    round_kw = (round_kw or "").strip()
    if zbid and xkid and xklb:
        return {
            "jx0502zbid": zbid,
            "jx0502id": xkid,
            "xklb": xklb,
            "entryPath": _build_xk_entry_path(zbid, xkid, xklb),
        }, 0

    center_html, size = _get_readonly_once_retry(cache, "xk-rounds", XK_CENTER_PATH)
    rounds, _ = parse_xk_center(center_html)
    if not rounds:
        raise RuntimeError("当前没有开放的正式选课轮次")

    if zbid:
        hit = next((r for r in rounds if r.get("jx0502zbid") == zbid), None)
        if not hit:
            avail = "、".join("%s(%s)" % (r.get("stageType") or r.get("category"), r.get("jx0502zbid")) for r in rounds)
            raise RuntimeError("未找到 jx0502zbid=%s；当前开放轮次：%s" % (zbid, avail))
        return hit, size

    if round_kw:
        kw = round_kw.lower()
        hits = [
            r for r in rounds
            if kw in (r.get("stageType") or "").lower()
            or kw in (r.get("category") or "").lower()
            or kw in (r.get("stage") or "").lower()
        ]
        if len(hits) == 1:
            return hits[0], size
        exact = [r for r in hits if kw == (r.get("stageType") or "").lower()]
        if len(exact) == 1:
            return exact[0], size
        if len(hits) > 1:
            desc = "、".join("%s(%s)" % (r.get("stageType") or r.get("category"), r.get("jx0502zbid")) for r in hits)
            raise RuntimeError("轮次关键词「%s」命中多个轮次，请指定更精确的名称或 jx0502zbid：%s" % (round_kw, desc))
        avail = "、".join("%s(%s)" % (r.get("stageType") or r.get("category"), r.get("jx0502zbid")) for r in rounds)
        raise RuntimeError("未找到匹配「%s」的选课轮次；当前开放轮次：%s" % (round_kw, avail))

    raise RuntimeError(
        "请指定 --round 或 --zbid；当前开放轮次：%s"
        % "、".join("%s(%s)" % (r.get("stageType") or r.get("category"), r.get("jx0502zbid")) for r in rounds)
    )


def _fetch_xk_info_once_retry(cache, entry_path):
    """只读 GET getXkInfo：遇瞬态 502/ServiceDown 轻量重试 1 次（写操作绝不重试）。"""
    return _get_readonly_once_retry(
        cache, "xk-courses", entry_path, referer_override=XK_CENTER_PATH,
    )


def _build_enroll_form(meta, target):
    return {
        "jx0502id": meta.get("jx0502id") or "",
        "jx0404id": target["jx0404id"],
        "jx0502zbid": meta.get("jx0502zbid") or "",
        "xf": target.get("credits") or "",
        "kch": target.get("courseNo") or "",
        "zxs": target.get("hours") or "",
        "kcsx": target.get("kcsx") or "",
        "szkcfl": target.get("szkcfl") or "",
        "kkzcmx": target.get("kkzcmx") or "",
        "kcsjmx": target.get("kcsjmx") or "",
    }


def annotate_conflicts(items, my_courses):
    """对照个人课表为课程检索结果标注冲突（同星期 + 节次重叠 + 周次交集非空）。"""
    mine = my_courses or []
    for it in items:
        item_weeks = set(it.get("weeks") or [])
        hits = []
        for mc in mine:
            if it.get("weekday") != mc.get("weekday"):
                continue
            if not periods_overlap(it.get("classPeriod"), mc.get("classPeriod")):
                continue
            mc_weeks = set(mc.get("classWeek") or [])
            overlap = sorted(item_weeks & mc_weeks)
            if overlap:
                hits.append({
                    "courseName": mc.get("courseName", ""),
                    "classPeriod": mc.get("classPeriod", ""),
                    "classroom": mc.get("classroom", ""),
                    "overlapWeeks": overlap,
                })
        it["conflict"] = bool(hits)
        it["conflictsWith"] = hits
    return items


def _load_schedule_module():
    sib = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fetch-jw-schedule.py")
    spec = importlib.util.spec_from_file_location("fetch_jw_schedule", sib)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parse_classroom_grid(html_text):
    """全校性教室课表：每行 = 1 个教室名 + 35 格（7 天 × 5 大节）。空格 = 空闲。"""
    trs = re.findall(r"<tr[^>]*>(.*?)</tr>", html_text, re.S)
    rooms = []
    for tr in trs:
        cells = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if len(cells) != 36:
            continue
        name = clean_cell(cells[0])
        if not name or name.startswith("教室"):
            continue
        busy = []
        for i, cell in enumerate(cells[1:]):
            txt = re.sub(r"\s+", " ", clean_cell(cell)).strip()
            if not txt:
                continue
            day, slot = i // 5, i % 5
            busy.append({"day": day + 1, "slot": SLOTS[slot], "course": txt})
        rooms.append({"classroom": name, "busy": busy, "freeSlots": 35 - len(busy)})
    return rooms


def parse_modules(html_text):
    out = []
    seen = set()
    for href, label in re.findall(r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html_text, re.S):
        if not href.startswith("/njlgdx/"):
            continue
        name = clean_cell(label)
        if not name or "main.jsp" in href or href in seen:
            continue
        seen.add(href)
        out.append({"name": name, "path": href})
    return out


def parse_semesters(html_text):
    """从成绩查询页的 kksj 下拉里取可选学期。"""
    m = re.search(r'<select[^>]*id="kksj"[^>]*>(.*?)</select>', html_text, re.S)
    if not m:
        return []
    return [clean_cell(v) for v in re.findall(r"<option[^>]*>(.*?)</option>", m.group(1), re.S) if clean_cell(v)]


# ---------------- 刷新 cookie ----------------

# 执行计划查询：表单页 /njlgdx/pyfa/zxjh_query_find 的 action 是空的，
# 真实提交地址由内联 JS querypyfa() 动态指向这里。
PLAN_QUERY_URL = "/njlgdx/pyfa/pyfa_query"


def enroll_year(cache):
    """从学籍卡片「入学日期」拿入学年份（如 2026-09 → 2026）。拿不到返回 None。"""
    try:
        text, _ = request(cache, "profile", None)
        v = parse_profile(text).get("入学日期") or ""
        m = re.match(r"(\d{4})", v)
        if m:
            return int(m.group(1))
    except Exception:
        pass
    return None


def pick_semesters(start_year=None, years=4):
    """学生本人的学年学期序列：起始学年起连续 years 个学年 × 3 个学期。

    注意：学校下拉框只列到当前已排课的最远学期（2027-2028），
    但 POST 任意学期都能查，所以必须自己生成，不能拿下拉当全集。
    """
    if start_year is None:
        today = datetime.date.today()
        start_year = today.year if today.month >= 8 else today.year - 1
    out = []
    for y in range(start_year, start_year + years):
        for t in ("1", "2", "3"):
            out.append("%d-%d-%s" % (y, y + 1, t))
    return out


def fetch_plan_terms(cache, semesters):
    """逐个学期 POST 执行计划，返回 (terms, 累计字节)。"""
    terms = []
    total = 0
    for s in semesters:
        form = {"xnxq": s, "kctxs": "", "kcsx": "", "kctx": ""}
        text, size = request(cache, "plan", form,
                             path_override=PLAN_QUERY_URL, method_override="POST")
        total += size
        _, items = parse_table(text)
        credits = 0.0
        for it in items:
            try:
                credits += float(it.get("学分") or 0)
            except ValueError:
                pass
        terms.append({
            "semester": s,
            "count": len(items),
            "credits": round(credits, 1),
            "courses": items,
        })
    return terms, total


def do_capture(path):
    here = os.path.dirname(os.path.abspath(__file__))
    # 首选：纯 HTTP 自动登录（CAS + indexsso.jsp，无验证码、不开浏览器）
    auto = os.path.join(here, "auto-login.py")
    if os.path.exists(auto):
        sys.stderr.write("尝试自动登录（纯 HTTP，不开浏览器）…\n")
        sys.stderr.flush()
        # 必须带超时：launchd 里没有终端，子进程一旦挂住就再没人管它，
        # 会把整条成绩巡检拖到外层 180s 超时（2026-11-24/25 就是这样连挂两天）。
        try:
            r = subprocess.run([sys.executable, auto, "bkjw", "--capture", path],
                               capture_output=True, text=True, timeout=AUTO_LOGIN_TIMEOUT)
        except subprocess.TimeoutExpired:
            sys.stderr.write("自动登录超时（%ds），放弃\n" % AUTO_LOGIN_TIMEOUT)
            r = None
        if r is not None:
            if r.returncode == 0 and os.path.exists(path):
                sys.stderr.write("自动登录成功\n")
                return True
            sys.stderr.write("自动登录未成功（rc=%s）：%s\n"
                             % (r.returncode, (r.stderr or r.stdout or "").strip()[-300:]))
    # 兜底：浏览器抓 cookie。默认关闭 —— 无 GUI 上下文（launchd/凌晨锁屏）时
    # ego-browser 的 CDP 调用会永久挂起，比"抓不到"更糟。需要时显式置
    # NJUST_ALLOW_BROWSER_FALLBACK=1。
    script = os.path.join(here, "jw-capture.sh")
    if os.environ.get("NJUST_ALLOW_BROWSER_FALLBACK") != "1":
        sys.stderr.write("浏览器兜底已禁用（需要时置 NJUST_ALLOW_BROWSER_FALLBACK=1）\n")
        return False
    if not os.path.exists(script):
        return False
    sys.stderr.write("回退到浏览器刷新 cookie…\n")
    sys.stderr.flush()
    try:
        r = subprocess.run([script, path], capture_output=True, text=True,
                           timeout=BROWSER_CAPTURE_TIMEOUT)
    except subprocess.TimeoutExpired:
        sys.stderr.write("浏览器抓 cookie 超时（%ds），放弃\n" % BROWSER_CAPTURE_TIMEOUT)
        return False
    if r.returncode != 0:
        sys.stderr.write((r.stderr or r.stdout or "")[-400:] + "\n")
    return os.path.exists(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=list(ROUTES) + ["schedule", "page", "classrooms", "plan", "xk-rounds", "courses", "xk-courses", "xk-enroll", "xk-drop"])
    ap.add_argument("--out", default="")
    ap.add_argument("--cache", default=DEFAULT_CACHE)
    ap.add_argument("--auto-capture", action="store_true")
    ap.add_argument("--semester", default="", help="开课学期，如 2026-2027-1；空=全部")
    ap.add_argument("--course", default="", help="课程名称关键词")
    ap.add_argument("--teacher", default="", help="教师姓名关键词")
    ap.add_argument("--classroom", default="", help="教室关键词")
    ap.add_argument("--dept", default="", help="kind=courses 时的开课院系代码（kkyx）")
    ap.add_argument("--student-dept", default="", help="kind=courses 时的上课院系代码（skyx）")
    ap.add_argument("--attr", default="", help="kind=courses 时的课程属性代码（zzdKcSX：1/2/3/4/5/6/9）")
    ap.add_argument("--week-start", type=int, default=0, help="kind=courses 时的起始周次")
    ap.add_argument("--week-end", type=int, default=0, help="kind=courses 时的结束周次")
    ap.add_argument("--period-start", type=int, default=0, help="kind=courses 时的起始节次")
    ap.add_argument("--period-end", type=int, default=0, help="kind=courses 时的结束节次")
    ap.add_argument("--check-conflicts", action="store_true", help="kind=courses 时对照当前个人课表检测冲突")
    ap.add_argument("--only-no-conflict", action="store_true", help="仅保留无冲突课程")
    ap.add_argument("--only-available", action="store_true", help="kind=xk-courses 时仅保留可选且余量>0的课程")
    ap.add_argument("--no-selected", action="store_true", help="kind=xk-courses 时不返回已选课程列表")
    ap.add_argument("--round", dest="xk_round", default="", help="选课轮次关键词（如 通识 / 必修 / 专业选修 / 个性）")
    ap.add_argument("--zbid", default="", help="选课轮次 jx0502zbid")
    ap.add_argument("--xkid", default="", help="选课轮次 jx0502id")
    ap.add_argument("--xklb", default="", help="选课轮次 xklb")
    ap.add_argument("--jx0404id", default="", help="教学班 ID（kind=xk-enroll / xk-drop）")
    ap.add_argument("--confirm", action="store_true", help="确认执行单次选课/退选 POST（默认仅预览）")
    ap.add_argument("--limit", type=int, default=50, help="返回条数上限（默认 50，最大 200）")
    ap.add_argument("--path", default="", help="kind=page 时的站内路径，必须 /njlgdx/ 开头")
    ap.add_argument("--method", default="GET", help="kind=page 时的请求方法 GET/POST")
    ap.add_argument("--data", default="", help="kind=page 时的 POST 表单，形如 a=1&b=2")
    ap.add_argument("--week", type=int, default=0, help="kind=classrooms 时的周次")
    ap.add_argument("--campus", default="4y", help="4y=江阴校区 / 01=孝陵卫")
    ap.add_argument("--match", default="", help="只保留教室名含该关键词的（如 致真）")
    ap.add_argument("--weekday", type=int, default=0, help="1-7，查某天")
    ap.add_argument("--slot", default="", help="010203/0405/0607/080910/111213")
    ap.add_argument("--years", type=int, default=4, help="kind=plan 时查几个学年，默认 4")
    ap.add_argument("--start-year", type=int, default=0,
                    help="kind=plan 时起始学年（如 2026）；0=按当前日期推算")
    args = ap.parse_args()

    if args.kind == "schedule":
        sib = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fetch-jw-schedule.py")
        cmd = [sys.executable, sib, "--cache", args.cache]
        if args.out:
            cmd += ["--out", args.out]
        if args.auto_capture:
            cmd.append("--auto-capture")
        return subprocess.run(cmd).returncode

    if args.kind == "classrooms":
        wk = args.week or 1
        form = {
            "xnxqh": args.semester or "2026-2027-1",
            "skyx": "",
            "xqid": args.campus,
            "jzwid": "",
            "zc1": str(wk),
            "zc2": str(wk),
            "xq": "1",
            "xq2": "7",
            "jc1": "1",
            "jc2": "13",
        }

        def attempt():
            if not os.path.exists(args.cache):
                raise PermissionError("没有 cookie 缓存：%s" % args.cache)
            cache = json.load(open(args.cache, encoding="utf-8"))
            return request(cache, "classrooms", form,
                           path_override="/njlgdx/kbcx/kbxx_classroom_ifr", method_override="POST")
    elif args.kind == "page":
        p = args.path.strip()
        if not p.startswith("/njlgdx/"):
            sys.stderr.write("--path 必须是站内路径且以 /njlgdx/ 开头（拒绝外站地址）\n")
            return 3
        form = None
        if args.data:
            form = dict(urllib.parse.parse_qsl(args.data, keep_blank_values=True))

        def attempt():
            if not os.path.exists(args.cache):
                raise PermissionError("没有 cookie 缓存：%s" % args.cache)
            cache = json.load(open(args.cache, encoding="utf-8"))
            return request(cache, "page", form, path_override=p, method_override=args.method)
    elif args.kind == "xk-courses":
        def attempt():
            if not os.path.exists(args.cache):
                raise PermissionError("没有 cookie 缓存：%s" % args.cache)
            cache = json.load(open(args.cache, encoding="utf-8"))
            rnd, s1 = _resolve_xk_round(cache, args.zbid, args.xkid, args.xklb, args.xk_round)
            info_html, s2 = _fetch_xk_info_once_retry(cache, rnd["entryPath"])
            return (rnd, info_html), s1 + s2
    elif args.kind in ("xk-enroll", "xk-drop"):
        target_id = (args.jx0404id or "").strip()
        if not target_id:
            sys.stderr.write("kind=%s 必须指定 --jx0404id\n" % args.kind)
            return 3

        def attempt():
            if not os.path.exists(args.cache):
                raise PermissionError("没有 cookie 缓存：%s" % args.cache)
            cache = json.load(open(args.cache, encoding="utf-8"))
            rnd, s1 = _resolve_xk_round(cache, args.zbid, args.xkid, args.xklb, args.xk_round)
            info_html, s2 = _fetch_xk_info_once_retry(cache, rnd["entryPath"])
            return (cache, rnd, info_html), s1 + s2
    elif args.kind == "xk-rounds":

        def attempt():
            if not os.path.exists(args.cache):
                raise PermissionError("没有 cookie 缓存：%s" % args.cache)
            cache = json.load(open(args.cache, encoding="utf-8"))
            center_html, s1 = _get_readonly_once_retry(cache, "xk-rounds", XK_CENTER_PATH)
            pre_html, s2 = _get_readonly_once_retry(cache, "xk-rounds", XK_PRESELECT_PATH)
            return (center_html, pre_html), s1 + s2
    elif args.kind == "courses":
        if not any(
            (x or "").strip()
            for x in (args.course, args.teacher, args.classroom, args.dept, args.student_dept, args.attr)
        ):
            sys.stderr.write("kind=courses 至少需要指定以下之一：--course / --teacher / --classroom / --dept / --student-dept / --attr\n")
            return 3
        if args.week_start and args.week_end and args.week_start > args.week_end:
            sys.stderr.write("--week-start 不能大于 --week-end\n")
            return 3
        if args.period_start and args.period_end and args.period_start > args.period_end:
            sys.stderr.write("--period-start 不能大于 --period-end\n")
            return 3
        current_term = cfg.get_current_term()
        sem = (args.semester or "").strip() or current_term
        want_conflict = bool(args.check_conflicts or args.only_no_conflict)
        form = {
            "xnxqh": sem,
            "skyx": args.student_dept.strip(),
            "kkyx": args.dept.strip(),
            "zzdKcSX": args.attr.strip(),
            "kc": args.course.strip(),
            "zc1": str(args.week_start) if args.week_start else "",
            "zc2": str(args.week_end) if args.week_end else "",
            "jc1": str(args.period_start) if args.period_start else "",
            "jc2": str(args.period_end) if args.period_end else "",
        }

        def attempt():
            if not os.path.exists(args.cache):
                raise PermissionError("没有 cookie 缓存：%s" % args.cache)
            cache = json.load(open(args.cache, encoding="utf-8"))
            grid_html, grid_size = request(
                cache, "courses", form,
                path_override=COURSE_QUERY_PATH,
                method_override="POST",
                referer_override=COURSE_QUERY_REFERER,
            )
            my_courses = None
            conflict_checked = False
            conflict_skipped = ""
            total_size = grid_size
            if want_conflict:
                if sem != current_term:
                    conflict_skipped = "查询学期与当前个人课表学期不一致"
                else:
                    sched_mod = _load_schedule_module()
                    try:
                        sched_html, sched_size = sched_mod.fetch(cache)
                        total_size += sched_size
                        parsed_mine = sched_mod.parse_html(sched_html)
                        if parsed_mine is None:
                            conflict_skipped = "个人课表页面解析失败，已跳过冲突检测"
                        else:
                            my_courses = parsed_mine
                            conflict_checked = True
                    except (ServiceDown, NetworkDown) as e:
                        conflict_skipped = "获取个人课表失败（%s），已跳过冲突检测" % e
            return (grid_html, my_courses, conflict_checked, conflict_skipped), total_size
    elif args.kind == "plan":

        def attempt():
            if not os.path.exists(args.cache):
                raise PermissionError("没有 cookie 缓存：%s" % args.cache)
            cache = json.load(open(args.cache, encoding="utf-8"))
            if args.semester:
                sems = [args.semester]
            else:
                start = args.start_year or enroll_year(cache)
                sems = pick_semesters(start, args.years)
            if not sems:
                raise RuntimeError("没有匹配的学期：起始学年 %s / %d 个学年"
                                   % (args.start_year or "自动", args.years))
            sys.stderr.write("查询 %d 个学期：%s\n" % (len(sems), " ".join(sems)))
            return fetch_plan_terms(cache, sems)
    else:

        def attempt():
            if not os.path.exists(args.cache):
                raise PermissionError("没有 cookie 缓存：%s" % args.cache)
            age = (time.time() - os.path.getmtime(args.cache)) / 3600.0
            sys.stderr.write("cookie 年龄 %.1f 小时\n" % age)
            cache = json.load(open(args.cache, encoding="utf-8"))
            data = None
            if args.kind == "grades":
                data = {"kksj": args.semester, "kcxz": "", "kcmc": args.course, "xsfs": "all"}
            elif args.kind == "exams":
                # 强智的 xsksap_list 表单是 POST xnxqid=<学期>（queryKsap 提交到
                # xsksap_list）；不带学期参数时页面查学年学期【null】，永远 0 条。
                sem = args.semester
                if not sem:
                    start = args.start_year or enroll_year(cache)
                    sems = pick_semesters(start, 1)
                    sem = sems[0] if sems else None
                if not sem:
                    sys.stderr.write("无法推断当前学期，请加 --semester\n")
                    return 3
                sys.stderr.write("查询学期：%s\n" % sem)
                data = {"xnxqid": sem}
                # 表单 method=post 提交到 xsksap_list
                return request(cache, args.kind, data,
                               path_override="/njlgdx/xsks/xsksap_list",
                               method_override="POST")
            return request(cache, args.kind, data)

    try:
        text, size = attempt()
    except PermissionError as e:
        sys.stderr.write("%s\n" % e)
        if not args.auto_capture:
            sys.stderr.write("请运行 scripts/jw-capture.sh（或加 --auto-capture）\n")
            return 2
        if not do_capture(args.cache):
            sys.stderr.write("自动刷新失败\n")
            return 2
        try:
            text, size = attempt()
        except PermissionError as e2:
            sys.stderr.write("刷新后仍失败：%s\n" % e2)
            return 2
        except ServiceDown as e2:
            sys.stderr.write("服务端不可用：%s\n判定为维护/异常，本次不做任何写入。\n" % e2)
            return 4
        except NetworkDown as e2:
            sys.stderr.write("网络层故障：%s\n稍后重试即可（退出码 5）。\n" % e2)
            return 5
    except ServiceDown as e:
        sys.stderr.write("服务端不可用：%s\n判定为维护/异常，本次不做任何写入。\n" % e)
        return 4
    except NetworkDown as e:
        sys.stderr.write("网络层故障：%s\n稍后重试即可（退出码 5）。\n" % e)
        return 5
    except Exception as e:
        sys.stderr.write("请求失败：%s: %s\n" % (type(e).__name__, e))
        return 3

    payload = {
        "source": "jw",
        "kind": args.kind,
        "fetchedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }

    if args.kind == "xk-rounds":
        center_html, pre_html = text
        formal, center_notices = parse_xk_center(center_html)
        preselect, pre_notices = parse_xk_preselect(pre_html)
        notices = list(dict.fromkeys(center_notices + pre_notices))
        payload.update({
            "hasOpenRound": bool(formal or preselect),
            "count": len(formal) + len(preselect),
            "formalCount": len(formal),
            "preselectCount": len(preselect),
            "formal": formal,
            "preselect": preselect,
            "notices": notices,
        })
    elif args.kind == "xk-courses":
        rnd, info_html = text
        parsed = parse_xk_info(info_html)
        if parsed["blocked"]:
            payload.update({
                "round": rnd,
                "blocked": True,
                "notice": parsed["notice"],
                "title": "",
                "totalAvailable": 0,
                "totalMatched": 0,
                "count": 0,
                "conflictCount": 0,
                "available": [],
                "selectedCount": 0,
                "selected": [],
            })
        else:
            selected = parsed["selected"]
            selected_ids = {s["jx0404id"] for s in selected}
            avail = [it for it in parsed["available"] if it["jx0404id"] not in selected_ids]
            annotate_xk_conflicts(avail, selected)
            total_available = len(avail)

            c_kw = args.course.strip().lower()
            t_kw = args.teacher.strip().lower()
            r_kw = args.classroom.strip().lower()
            if c_kw:
                avail = [
                    it for it in avail
                    if c_kw in it["courseName"].lower() or c_kw in it["courseNo"].lower()
                ]
            if t_kw:
                avail = [it for it in avail if t_kw in it["teacherName"].lower()]
            if r_kw:
                avail = [
                    it for it in avail
                    if r_kw in it["classroom"].lower() or r_kw in it.get("campusExtra", "").lower()
                ]
            if args.only_available:
                def _has_seat(v):
                    if isinstance(v, int):
                        return v > 0
                    return str(v).isdigit() and int(v) > 0
                avail = [it for it in avail if it["selectable"] and _has_seat(it.get("remaining"))]
            conflict_count = sum(1 for it in avail if it.get("conflict"))
            if args.only_no_conflict:
                avail = [it for it in avail if not it.get("conflict")]

            limit = max(1, min(args.limit if args.limit else 50, 200))
            total_matched = len(avail)
            shown = [_public_xk_course(it) for it in avail[:limit]]
            payload.update({
                "round": rnd,
                "blocked": False,
                "notice": parsed["notice"],
                "title": parsed["meta"].get("title", ""),
                "jx0502zbid": parsed["meta"].get("jx0502zbid") or rnd.get("jx0502zbid", ""),
                "jx0502id": parsed["meta"].get("jx0502id") or rnd.get("jx0502id", ""),
                "totalAvailable": total_available,
                "totalMatched": total_matched,
                "count": len(shown),
                "conflictCount": conflict_count,
                "available": shown,
                "selectedCount": len(selected),
                "selected": [] if args.no_selected else selected,
            })
    elif args.kind == "xk-enroll":
        cache, rnd, info_html = text
        parsed = parse_xk_info(info_html)
        if parsed["blocked"]:
            payload.update({
                "ok": False, "preview": not args.confirm, "submitted": False,
                "action": "enroll", "blocked": True, "round": rnd,
                "message": parsed["notice"] or "当前无法进入该选课轮次",
            })
        else:
            meta = parsed["meta"]
            selected = parsed["selected"]
            target_id = args.jx0404id.strip()
            already = next((s for s in selected if s["jx0404id"] == target_id), None)
            if already:
                payload.update({
                    "ok": False, "preview": not args.confirm, "submitted": False,
                    "action": "enroll", "alreadySelected": True, "round": rnd,
                    "jx0404id": target_id, "courseName": already["courseName"],
                    "message": "该教学班已在已选课程列表中",
                })
            else:
                target = next((it for it in parsed["available"] if it["jx0404id"] == target_id), None)
                if not target:
                    sys.stderr.write("未在该选课轮次的可选列表中找到 jx0404id=%s\n" % target_id)
                    return 3
                annotate_xk_conflicts([target], selected)
                rem = target.get("remaining")
                has_seat = (isinstance(rem, int) and rem > 0) or (str(rem).isdigit() and int(rem) > 0)
                if not args.confirm:
                    payload.update({
                        "ok": True,
                        "preview": True,
                        "submitted": False,
                        "action": "enroll",
                        "round": rnd,
                        "course": _public_xk_course(target),
                        "canSubmit": bool(target["selectable"] and has_seat),
                        "message": "预览模式：未提交选课。请核对课程、余量与冲突后，传入 confirm=true 执行单次选课。",
                    })
                elif not target["selectable"]:
                    payload.update({
                        "ok": False,
                        "preview": False,
                        "submitted": False,
                        "action": "enroll",
                        "round": rnd,
                        "course": _public_xk_course(target),
                        "message": "该课程当前不可选（选课按钮已禁用），已拦截提交。",
                    })
                else:
                    form = _build_enroll_form(meta, target)
                    try:
                        resp = request_json(cache, XK_ENROLL_PATH, form, referer=rnd["entryPath"])
                    except PermissionError as e:
                        sys.stderr.write("%s\n" % e)
                        return 2
                    except ServiceDown as e:
                        sys.stderr.write("服务端不可用：%s\n" % e)
                        return 4
                    except NetworkDown as e:
                        sys.stderr.write("网络层故障：%s\n" % e)
                        return 5
                    except Exception as e:
                        sys.stderr.write("选课提交失败：%s\n" % e)
                        return 3
                    flag1 = resp.get("flag1")
                    msg = _to_str(resp.get("msgContent") or resp.get("msg") or "")
                    session_expired = str(flag1) in ("2", "3") or bool(resp.get("cacheFlag"))
                    ok = (not session_expired) and bool(resp.get("xkFlag"))
                    payload.update({
                        "ok": ok,
                        "preview": False,
                        "submitted": True,
                        "action": "enroll",
                        "round": rnd,
                        "jx0404id": target_id,
                        "courseName": target["courseName"],
                        "sessionExpired": session_expired,
                        "message": msg,
                        "raw": resp,
                    })
    elif args.kind == "xk-drop":
        cache, rnd, info_html = text
        parsed = parse_xk_info(info_html)
        if parsed["blocked"]:
            payload.update({
                "ok": False, "preview": not args.confirm, "submitted": False,
                "action": "drop", "blocked": True, "round": rnd,
                "message": parsed["notice"] or "当前无法进入该选课轮次",
            })
        else:
            meta = parsed["meta"]
            target_id = args.jx0404id.strip()
            target = next((s for s in parsed["selected"] if s["jx0404id"] == target_id), None)
            if not target:
                sys.stderr.write("未在已选课程列表中找到 jx0404id=%s\n" % target_id)
                return 3
            if not args.confirm:
                payload.update({
                    "ok": True,
                    "preview": True,
                    "submitted": False,
                    "action": "drop",
                    "round": rnd,
                    "course": target,
                    "canDrop": bool(target["canDrop"]),
                    "message": "预览模式：未提交退选。退选操作不可逆（可能无法重新选回），请核对后传入 confirm=true 执行单次退选。",
                })
            elif not target["canDrop"]:
                payload.update({
                    "ok": False,
                    "preview": False,
                    "submitted": False,
                    "action": "drop",
                    "round": rnd,
                    "course": target,
                    "canDrop": False,
                    "message": "该课程为不可退选课程（预置/锁定），已拦截退选请求。",
                })
            else:
                form = {
                    "jx0502id": meta.get("jx0502id") or "",
                    "jx0404id": target_id,
                    "jx0502zbid": meta.get("jx0502zbid") or "",
                }
                try:
                    resp = request_json(cache, XK_DROP_PATH, form, referer=rnd["entryPath"])
                except PermissionError as e:
                    sys.stderr.write("%s\n" % e)
                    return 2
                except ServiceDown as e:
                    sys.stderr.write("服务端不可用：%s\n" % e)
                    return 4
                except NetworkDown as e:
                    sys.stderr.write("网络层故障：%s\n" % e)
                    return 5
                except Exception as e:
                    sys.stderr.write("退选提交失败：%s\n" % e)
                    return 3
                flag1 = resp.get("flag1")
                msg = _to_str(resp.get("msgContent") or resp.get("msg") or "")
                session_expired = str(flag1) in ("2", "3") or bool(resp.get("cacheFlag"))
                ok = (not session_expired) and bool(resp.get("txFlag"))
                payload.update({
                    "ok": ok,
                    "preview": False,
                    "submitted": True,
                    "action": "drop",
                    "round": rnd,
                    "jx0404id": target_id,
                    "courseName": target["courseName"],
                    "sessionExpired": session_expired,
                    "message": msg,
                    "raw": resp,
                })
    elif args.kind == "courses":
        grid_html, my_courses, conflict_checked, conflict_skipped = text
        items = parse_course_grid(grid_html)
        teacher_kw = args.teacher.strip().lower()
        classroom_kw = args.classroom.strip().lower()
        if teacher_kw:
            items = [it for it in items if teacher_kw in it["teacherName"].lower()]
        if classroom_kw:
            items = [it for it in items if classroom_kw in it["classroom"].lower()]
        if 1 <= args.weekday <= 7:
            items = [it for it in items if it["weekday"] == args.weekday]

        conflict_count = 0
        if conflict_checked:
            annotate_conflicts(items, my_courses)
            conflict_count = sum(1 for it in items if it.get("conflict"))
            if args.only_no_conflict:
                items = [it for it in items if not it.get("conflict")]

        limit = max(1, min(args.limit if args.limit else 50, 200))
        total_matched = len(items)
        shown = items[:limit]
        payload.update({
            "semester": sem,
            "totalMatched": total_matched,
            "count": len(shown),
            "conflictChecked": conflict_checked,
            "conflictCount": conflict_count,
            "items": shown,
        })
        if conflict_skipped:
            payload["conflictCheckSkipped"] = conflict_skipped
    elif args.kind == "plan":
        terms = text  # plan 的 attempt 返回的是 (terms, bytes) 而非 HTML
        if sum(t["count"] for t in terms) == 0:
            sys.stderr.write("培养方案解析 0 条，疑似维护或接口改版\n")
            return 4
        payload.update({
            "count": sum(t["count"] for t in terms),
            "totalCredits": round(sum(t["credits"] for t in terms), 1),
            "terms": [t for t in terms if t["count"]],
            "emptyTerms": [t["semester"] for t in terms if not t["count"]],
        })
    elif args.kind in ("grades", "exams"):
        head, items = parse_table(text)
        if head is None:
            sys.stderr.write("页面结构变了：找不到 #dataList\n")
            return 3
        payload.update({"columns": head, "count": len(items), "items": items})
    elif args.kind == "profile":
        prof = parse_profile(text)
        if not prof:
            sys.stderr.write("页面结构变了：找不到 #xjkpTable\n")
            return 3
        payload.update({"count": len(prof), "profile": mask_sensitive(prof)})
    elif args.kind == "modules":
        mods = parse_modules(text)
        payload.update({"count": len(mods), "modules": mods})
    elif args.kind == "classrooms":
        rooms = parse_classroom_grid(text)
        if not rooms:
            sys.stderr.write("页面结构变了：解析不到教室网格\n")
            return 3
        if args.match:
            rooms = [r for r in rooms if args.match in r["classroom"]]
        payload.update({
            "week": wk,
            "campus": CAMPUS.get(args.campus, args.campus),
            "count": len(rooms),
            "items": [
                {
                    "classroom": r["classroom"],
                    "freeSlots": r["freeSlots"],
                    "busy": ["周%s/%s" % (WD[b["day"] - 1], b["slot"]) for b in r["busy"]],
                }
                for r in rooms
            ],
        })
        if args.weekday and args.slot:
            free = [
                r["classroom"] for r in rooms
                if not any(b["day"] == args.weekday and b["slot"] == args.slot for b in r["busy"])
            ]
            payload["query"] = "第%d周 周%s %s" % (wk, WD[args.weekday - 1], args.slot)
            payload["freeRooms"] = free
            payload["freeCount"] = len(free)
    elif args.kind == "page":
        title = re.search(r"<title>(.*?)</title>", text, re.S)
        payload.update({
            "path": args.path,
            "title": clean_cell(title.group(1)) if title else "",
            "tables": parse_all_tables(text),
            "links": parse_modules(text)[:80],
            "text": visible_text(text),
        })
    else:
        payload.update({"raw": text})

    print("HTML %d 字节 → %s 解析 %d 条" % (size, args.kind, payload.get("count", 0)), file=sys.stderr)

    if args.out:
        json.dump(payload, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("已写入: %s" % args.out, file=sys.stderr)
    else:
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=1)
        sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
