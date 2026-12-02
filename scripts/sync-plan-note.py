#!/usr/bin/env python3
"""把本科培养方案写进 Apple 备忘录。

固定一条笔记（默认标题「南理工培养方案」），重复运行只重写 body，不新建。
数据源：教务强智 `pyfa/pyfa_query`（经 fetch-jw-data.py plan）。
9 秒左右；默认读缓存，加 --refresh 才重新拉。

用法:
    sync-plan-note.py                    # 用缓存（没有就自动拉）
    sync-plan-note.py --refresh          # 强制重新拉教务
    sync-plan-note.py --dry-run          # 只打印概览，不写备忘录
    sync-plan-note.py --html /tmp/x.html # 同时落一份 HTML
退出码: 0 成功 / 2 抓取失败 / 3 备忘录写入失败
"""

import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
FETCH = os.path.join(HERE, "fetch-jw-data.py")
CACHE = os.path.expanduser("~/.config/njust/plan-cache.json")
NOTE_TITLE = "南理工培养方案"

ATTR_ORDER = {"必修": 0, "限选": 1, "任选": 2}
ENROLL_YEAR = 2026

TERM_LABEL = {
    "2026-2027-1": "大一上",
    "2026-2027-2": "大一下",
    "2027-2028-1": "大二上",
    "2027-2028-2": "大二下",
    "2028-2029-1": "大三上",
    "2028-2029-2": "大三下",
    "2029-2030-1": "大四上",
    "2029-2030-2": "大四下",
}

APPLESCRIPT = r'''
on run argv
	set noteTitle to item 1 of argv
	set noteBody to item 2 of argv
	tell application "Notes"
		set acc to default account
		set fld to missing value
		repeat with f in folders of acc
			try
				set fn to name of f
				if fn is "Notes" or fn is "备忘录" then
					set fld to f
					exit repeat
				end if
			end try
		end repeat
		if fld is missing value then
			if (count of folders of acc) > 0 then set fld to folder 1 of acc
		end if
		if fld is missing value then error "找不到可用文件夹"
		set hit to missing value
		repeat with n in notes of fld
			try
				if name of n is noteTitle then
					set hit to n
					exit repeat
				end if
			end try
		end repeat
		if hit is missing value then
			make new note at fld with properties {name:noteTitle, body:noteBody}
			return "created"
		else
			set body of hit to noteBody
			return "updated"
		end if
	end tell
end run
'''


def fetch_plan():
    out = os.path.join(tempfile.gettempdir(), "njust-plan.json")
    p = subprocess.run(
        [sys.executable, FETCH, "plan", "--start-year", str(ENROLL_YEAR),
         "--years", "4", "--auto-capture", "--out", out],
        capture_output=True, text=True, timeout=240,
    )
    if p.returncode != 0:
        return None, (p.stderr or p.stdout or "抓取失败").strip()[-300:]
    with open(out, encoding="utf-8") as f:
        d = json.load(f)
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    return d, None


def load_plan(refresh):
    if refresh or not os.path.exists(CACHE):
        return fetch_plan()
    try:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f), None
    except Exception:
        return fetch_plan()


def fnum(v):
    try:
        return float(v or 0)
    except ValueError:
        return 0.0


def short(s):
    """把学分末尾多余的 .0 去掉：26.3 保留、26.0 → 26。"""
    s = ("%.1f" % s).rstrip("0").rstrip(".")
    return s or "0"


def collapse(courses):
    """把「同组多选一」合并成一行。

    培养方案页面会把同一课程组的全部选项都列出来（典型：大一下的「专用英语」
    有 11 个选项），教务的学分合计也把它们全算进去了 —— 直接照抄会让人以为要修
    191.5 学分。这里按「同前缀 + 同学期 + 同属性 + ≥3 门」认定为一组，合并显示，
    学分取组内众数。
    """
    buckets = {}
    for c in courses:
        key = ((c.get("课程名称") or "").split("-")[0].split("（")[0],
               c.get("课程属性"))
        buckets.setdefault(key, []).append(c)

    out, done = [], set()
    for c in courses:
        key = ((c.get("课程名称") or "").split("-")[0].split("（")[0],
               c.get("课程属性"))
        if key in done:
            continue
        done.add(key)
        grp = buckets[key]
        if len(grp) >= 3:
            names = [g.get("课程名称") or "" for g in grp]
            labels = [n.split("-", 1)[1] if "-" in n else n for n in names]
            creds = [g.get("学分") for g in grp]
            mode = Counter(creds).most_common(1)[0][0]
            merged = dict(c)
            merged["课程名称"] = "%s（%d 选 1）<br>%s" % (
                key[0], len(grp), " / ".join(labels))
            merged["学分"] = mode
            merged["总学时"] = c.get("总学时")
            out.append(merged)
        else:
            out.append(c)
    return out


def build_html(d):
    terms = [t for t in d.get("terms") or [] if t.get("count")]
    total = fnum(d.get("totalCredits"))
    # 多选一选项被教务重复计入，算出虚高部分
    dup = 0.0
    n = 0
    by_attr = {}
    for t in terms:
        raw = sum(fnum(c.get("学分")) for c in t["courses"])
        col = collapse(t["courses"])
        dup += raw - sum(fnum(c.get("学分")) for c in col)
        n += len(col)
        for c in col:
            a = c.get("课程属性") or "其他"
            by_attr[a] = by_attr.get(a, 0) + 1
    real_total = total - dup

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    parts = [
        "<html><body>",
        "<h1>%s</h1>" % NOTE_TITLE,
        "<p><b>专业：</b>工业设计（3+1 中英合作）　<b>年级：</b>%d 级</p>" % ENROLL_YEAR,
        "<p><b>毕业学分：</b>%s　<b>课程门数：</b>%d　"
        "<b>必修/限选/任选：</b>%d / %d / %d</p>"
        % (short(real_total), n, by_attr.get("必修", 0),
           by_attr.get("限选", 0), by_attr.get("任选", 0)),
    ]
    if dup >= 0.05:
        parts.append("<p style='color:#888;font-size:13px'>教务系统原始合计 %s 学分 / %d 条，"
                     "差额 %s 分来自同组多选一（同一课程组的多个选项被重复计入），"
                     "下表已合并成一行、只算一门。</p>"
                     % (short(total), sum(t["count"] for t in terms), short(dup)))

    # 学期概览
    parts.append("<h2>学期概览</h2>")
    parts.append("<table border='1' cellspacing='0' cellpadding='4'>"
                 "<tr><th>学期</th><th>门数</th><th>学分</th></tr>")
    for t in terms:
        sem = t["semester"]
        col = collapse(t["courses"])
        parts.append("<tr><td>%s　%s</td><td>%d</td><td>%s</td></tr>"
                     % (TERM_LABEL.get(sem, sem), sem, len(col),
                        short(sum(fnum(c.get("学分")) for c in col))))
    parts.append("<tr><td><b>合计</b></td><td><b>%d</b></td><td><b>%s</b></td></tr>"
                 % (sum(len(collapse(t["courses"])) for t in terms), short(real_total)))
    parts.append("</table>")

    # 每学期明细
    for t in terms:
        sem = t["semester"]
        col = collapse(t["courses"])
        sem_cred = sum(fnum(c.get("学分")) for c in col)
        parts.append("<h2>%s · %s（%s 学分 / %d 项）</h2>"
                     % (TERM_LABEL.get(sem, sem), sem, short(sem_cred), len(col)))
        parts.append("<table border='1' cellspacing='0' cellpadding='4'>"
                     "<tr><th>课程</th><th>学分</th><th>学时</th>"
                     "<th>考核</th><th>属性</th><th>开课单位</th></tr>")
        rows = sorted(col, key=lambda c: ATTR_ORDER.get(c.get("课程属性"), 9))
        for c in rows:
            parts.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
                         "<td>%s</td><td>%s</td></tr>"
                         % (c.get("课程名称"), c.get("学分"), c.get("总学时"),
                            c.get("考核方式"), c.get("课程属性"), c.get("开课单位")))
        parts.append("</table>")

    parts.append("<p style='color:#888;font-size:12px'>数据来源：强智教务培养方案"
                 "（pyfa_query），抓取 %s。同名带「N 选 1」的条目是同一课程组的多个"
                 "选项，只需修其中一门。实际开课与学分认定以学院书面培养方案为准。</p>"
                 "</body></html>" % stamp)
    return "\n".join(parts)


def write_note(title, body, timeout=60):
    script = os.path.join(tempfile.gettempdir(), "njust-plan-note.applescript")
    with open(script, "w", encoding="utf-8") as f:
        f.write(APPLESCRIPT)
    try:
        p = subprocess.run(["/usr/bin/osascript", script, title, body],
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "osascript 超时：备忘录自动化权限可能未授予"
    if p.returncode != 0:
        return False, (p.stderr or p.stdout or "").strip()[:300]
    return True, (p.stdout or "").strip()


def main():
    args = sys.argv[1:]
    refresh = "--refresh" in args
    dry = "--dry-run" in args
    html_out = ""
    for i, a in enumerate(args):
        if a == "--html" and i + 1 < len(args):
            html_out = args[i + 1]
    title = NOTE_TITLE
    for i, a in enumerate(args):
        if a == "--title" and i + 1 < len(args):
            title = args[i + 1]

    d, err = load_plan(refresh)
    if d is None:
        print("[ERR] 培养方案抓取失败：%s" % err, file=sys.stderr)
        return 2

    html = build_html(d)
    terms = [t for t in d.get("terms") or [] if t.get("count")]
    raw_n = sum(t["count"] for t in terms)
    print("培养方案：%d 项 / %s 学分（教务原始 %d 条 / %s 学分）"
          % (sum(len(collapse(t["courses"])) for t in terms),
             short(fnum(d.get("totalCredits")) - sum(
                 sum(fnum(c.get("学分")) for c in t["courses"])
                 - sum(fnum(c.get("学分")) for c in collapse(t["courses"]))
                 for t in terms)),
             raw_n, short(fnum(d.get("totalCredits")))))

    if html_out:
        with open(html_out, "w", encoding="utf-8") as f:
            f.write(html)
        print("HTML 预览 →", html_out)

    if dry:
        return 0

    ok, msg = write_note(title, html)
    fallback = os.path.expanduser("~/Documents/南理工培养方案.html")
    if not ok:
        with open(fallback, "w", encoding="utf-8") as f:
            f.write(html)
        print("[warn] 备忘录写入失败（%s），已落盘 %s" % (msg, fallback), file=sys.stderr)
        return 3
    print("备忘录已写入：%s（%s）" % (title, msg))
    return 0


if __name__ == "__main__":
    sys.exit(main())
