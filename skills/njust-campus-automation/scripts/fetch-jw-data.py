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
BASE = "https://bkjw.njust.edu.cn"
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
    jars = [c for c in (cache.get("cookies") or []) if "bkjw.njust.edu.cn" in (c.get("domain") or "")]
    if not jars:
        raise PermissionError("缓存里没有 bkjw 的 cookie")
    return "; ".join("%s=%s" % (c["name"], c["value"]) for c in jars)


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
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise PermissionError("cookie 已失效（HTTP %d）" % e.code) from e
        if e.code >= 500 or e.code == 429:
            raise ServiceDown("教务 HTTP %d（疑似维护/过载）" % e.code) from e
        raise
    except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError) as e:
        raise NetworkDown("网络层故障：%s" % (getattr(e, "reason", None) or e)) from e
    text = raw.decode("utf-8", "replace")
    if 'type="password"' in text or "请先登录系统" in text:
        raise PermissionError("cookie 已失效，跳回登录页")
    # 维护页通常仍是 200，且不含登录表单 —— 只能靠关键词认。
    m = MAINT_PAT.search(text)
    if m:
        raise ServiceDown("教务返回维护页（命中「%s」，%d 字节）" % (m.group(0), len(raw)))
    return text, len(raw)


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


def parse_xk_center(html_text):
    """解析正式选课中心页 /njlgdx/xk/AccessToXk 的轮次与公告（纯函数，只读）。"""
    notices = _extract_alerts(html_text)
    indexed = []
    pushed = []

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


def parse_week_ranges(text):
    """将 '(4-6,8-15,17-18周)' 或 '4-6,8-18周' 展开为升序去重周次列表。"""
    if not text:
        return []
    norm = (
        text.replace("（", "(")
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
    ap.add_argument("kind", choices=list(ROUTES) + ["schedule", "page", "classrooms", "plan", "xk-rounds", "courses"])
    ap.add_argument("--out", default="")
    ap.add_argument("--cache", default=DEFAULT_CACHE)
    ap.add_argument("--auto-capture", action="store_true")
    ap.add_argument("--semester", default="", help="开课学期，如 2026-2027-1；空=全部")
    ap.add_argument("--course", default="", help="课程名称关键词")
    ap.add_argument("--teacher", default="", help="kind=courses 时的教师姓名关键词")
    ap.add_argument("--classroom", default="", help="kind=courses 时的教室关键词")
    ap.add_argument("--dept", default="", help="kind=courses 时的开课院系代码（kkyx）")
    ap.add_argument("--student-dept", default="", help="kind=courses 时的上课院系代码（skyx）")
    ap.add_argument("--attr", default="", help="kind=courses 时的课程属性代码（zzdKcSX：1/2/3/4/5/6/9）")
    ap.add_argument("--week-start", type=int, default=0, help="kind=courses 时的起始周次")
    ap.add_argument("--week-end", type=int, default=0, help="kind=courses 时的结束周次")
    ap.add_argument("--period-start", type=int, default=0, help="kind=courses 时的起始节次")
    ap.add_argument("--period-end", type=int, default=0, help="kind=courses 时的结束节次")
    ap.add_argument("--check-conflicts", action="store_true", help="kind=courses 时对照当前个人课表检测冲突")
    ap.add_argument("--only-no-conflict", action="store_true", help="kind=courses 时仅保留无冲突课程")
    ap.add_argument("--limit", type=int, default=50, help="kind=courses 时返回条数上限（默认 50，最大 200）")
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
    elif args.kind == "xk-rounds":

        def attempt():
            if not os.path.exists(args.cache):
                raise PermissionError("没有 cookie 缓存：%s" % args.cache)
            cache = json.load(open(args.cache, encoding="utf-8"))
            center_html, s1 = request(
                cache, "xk-rounds", None,
                path_override=XK_CENTER_PATH, method_override="GET",
            )
            pre_html, s2 = request(
                cache, "xk-rounds", None,
                path_override=XK_PRESELECT_PATH, method_override="GET",
            )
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
