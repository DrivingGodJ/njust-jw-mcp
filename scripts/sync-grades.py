#!/usr/bin/env python3
"""南理工成绩巡检：发现新成绩 → 写 Apple 备忘录 + 弹通知。

用法:
  sync-grades.py                 # 正常跑：有变化才动手
  sync-grades.py --init          # 只建快照，不写备忘录/不通知（首次）
  sync-grades.py --force         # 忽略快照，强制重写备忘录（不通知）
  sync-grades.py --dry-run       # 只打印将要做什么，不写任何东西
  sync-grades.py --check-notes   # 只测备忘录权限，建/改一条测试笔记后退出
  sync-grades.py --no-note       # 只对比/建快照，不碰备忘录

退出码: 0 正常（含无变化）/ 2 教务认证失败 / 3 其他失败
状态:   ~/.config/njust/grades-snapshot.json   （上次看到的成绩）
日志:   只在有变化时输出，日更脚本负责写文件
"""
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
FETCH = os.path.join(HERE, "fetch-jw-data.py")
SNAP = os.path.expanduser("~/.config/njust/grades-snapshot.json")
STATE = os.path.expanduser("~/.config/njust/grades-state.json")
FALLBACK_HTML = os.path.expanduser("~/Documents/南理工成绩单.html")
NOTE_TITLE = "南理工成绩单"
TERM_LABEL = {
    "2026-2027-1": "大一上 · 2026-2027 第 1 学期",
}


def fetch_grades():
    """返回 (items, error, code)。code: 0 成功 / 2 认证 / 3 其他 / 4 维护。"""
    tmp = os.path.join(tempfile.gettempdir(), "njust-grades-fetch.json")
    if os.path.exists(tmp):
        os.remove(tmp)
    try:
        p = subprocess.run(
            [sys.executable, FETCH, "grades", "--auto-capture", "--out", tmp],
            capture_output=True, text=True, timeout=180,
        )
    except subprocess.TimeoutExpired:
        # 不能让它冒成 traceback：日志里只剩堆栈，看不出到底卡在哪一步。
        return None, "抓取超时（180s）：cookie 刷新或教务接口无响应", 3
    if p.returncode == 4:
        return None, (p.stderr or p.stdout or "服务端维护中").strip()[-300:], 4
    if p.returncode != 0:
        return None, (p.stderr or p.stdout or "抓取失败")[-300:], 3
    try:
        with open(tmp, encoding="utf-8") as f:
            d = json.load(f)
    except Exception as e:
        return None, "结果不是合法 JSON: %s" % e, 3
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return d.get("items") or [], None, 0


def grade_key(it):
    return "%s|%s" % (it.get("开课学期") or "", it.get("课程名称") or "")


def grade_value(it):
    return (it.get("成绩") or "").strip()


def load_snapshot():
    if not os.path.exists(SNAP):
        return None
    try:
        with open(SNAP, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_snapshot(items):
    tmp = SNAP + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({grade_key(i): grade_value(i) for i in items}, f,
                  ensure_ascii=False, indent=1)
    os.replace(tmp, SNAP)


def snapshot_mtime():
    """快照文件的 mtime ≈ 上一次成绩真正发生变化的时间。"""
    try:
        return datetime.fromtimestamp(os.path.getmtime(SNAP)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def load_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(d):
    try:
        tmp = STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE)
    except Exception:
        pass


def group_by_term(items):
    out = {}
    for it in items:
        out.setdefault(it.get("开课学期") or "未知学期", []).append(it)
    return dict(sorted(out.items(), reverse=True))


def build_html(items, new_keys, data_stamp, check_stamp=""):
    total_credit = 0.0
    for it in items:
        try:
            total_credit += float(it.get("学分") or 0)
        except ValueError:
            pass
    head = "<p><b>数据更新：</b>%s" % (data_stamp or "-")
    if check_stamp:
        head += "　<b>最近检查：</b>%s" % check_stamp
    head += "　<b>课程数：</b>%d　<b>已修学分：</b>%g</p>" % (len(items), total_credit)
    parts = [
        "<html><body>",
        "<h1>%s</h1>" % NOTE_TITLE,
        head,
    ]
    if new_keys:
        parts.append("<h2>🆕 本次新出成绩</h2><ul>")
        for it in items:
            if grade_key(it) in new_keys:
                parts.append("<li><b>%s</b>　%s　%s 学分</li>"
                             % (it.get("课程名称"), grade_value(it), it.get("学分")))
        parts.append("</ul>")
    for term, rows in group_by_term(items).items():
        parts.append("<h2>%s</h2>" % TERM_LABEL.get(term, term))
        parts.append("<table border='1' cellspacing='0' cellpadding='4'>"
                     "<tr><th>课程</th><th>成绩</th><th>学分</th>"
                     "<th>考核</th><th>性质</th></tr>")
        for it in rows:
            g = grade_value(it)
            style = " style='color:#c00;font-weight:bold'" if grade_key(it) in new_keys else ""
            parts.append("<tr><td>%s</td><td%s>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                         % (it.get("课程名称"), style, g, it.get("学分"),
                            it.get("考核方式"), it.get("课程性质")))
        parts.append("</table>")
    parts.append("<p style='color:#888;font-size:12px'>由 njust-campus-login 每小时/每日自动巡检生成，"
                 "数据来源：强智教务系统。</p></body></html>")
    return "\n".join(parts)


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


def write_note(title, body, timeout=40):
    """写/更新备忘录。返回 (ok, msg)。权限未授予时 osascript 会一直等，所以加超时。"""
    script = os.path.join(tempfile.gettempdir(), "njust-note.applescript")
    with open(script, "w", encoding="utf-8") as f:
        f.write(APPLESCRIPT)
    try:
        p = subprocess.run(["/usr/bin/osascript", script, title, body],
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "osascript 超时：备忘录自动化权限可能未授予"
    finally:
        try:
            os.remove(script)
        except OSError:
            pass
    if p.returncode != 0:
        return False, (p.stderr or "").strip()[:300]
    return True, (p.stdout or "").strip()


def save_fallback(html):
    """备忘录写不进去时的兜底：落一份 HTML 到「文稿」，开着 iCloud 同步就能在手机上看到。"""
    try:
        os.makedirs(os.path.dirname(FALLBACK_HTML), exist_ok=True)
        with open(FALLBACK_HTML, "w", encoding="utf-8") as f:
            f.write(html)
        return FALLBACK_HTML
    except Exception as e:
        return "（兜底写入也失败：%s）" % e


def notify(body, title="南理工成绩"):
    body = body.replace('"', " ").replace("\\", " ")
    title = title.replace('"', " ")
    subprocess.run(["/usr/bin/osascript", "-e",
                    'display notification "%s" with title "%s"' % (body, title)],
                   capture_output=True, timeout=15)


def main():
    args = set(sys.argv[1:])
    init = "--init" in args
    force = "--force" in args
    dry = "--dry-run" in args
    no_note = "--no-note" in args or init

    if "--check-notes" in args:
        ok, msg = write_note(NOTE_TITLE + "（权限测试）",
                             "<html><body><p>测试 %s</p></body></html>"
                             % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        print("备忘录写入:", "成功" if ok else "失败", "|", msg)
        return 0 if ok else 3

    items, err, code = fetch_grades()
    if items is None:
        if code == 4:
            # 维护不是故障：不打 [ERR]，免得日志和通知都像出了事
            print("[MAINT] 教务接口维护/数据不可信，本次未做任何改动：%s" % err, file=sys.stderr)
            return 4
        print("[ERR] 成绩抓取失败：%s" % err, file=sys.stderr)
        return 2 if ("认证" in err or "登录" in err or "cookie" in err) else 3

    items.sort(key=lambda i: (i.get("开课学期") or "", int(i.get("序号") or 0)))
    snap = load_snapshot()
    cur = {grade_key(i): grade_value(i) for i in items}

    # 全量消失一定是数据源出问题（维护/空表/权限），不可能是成绩真的全被撤回。
    # 这种时候如果照常处理，会清空快照 + 弹「成绩消失」通知 + 覆盖备忘录，
    # 恢复后还会把每门课当「新成绩」再弹一遍。直接拒绝。
    if snap and not cur:
        print("[MAINT] 抓取到 0 条成绩，但本地快照有 %d 条 —— 判定数据源异常（维护/空表/权限），"
              "本次不做任何改动" % len(snap), file=sys.stderr)
        return 4
    state = load_state()
    check_stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    data_stamp = state.get("dataStamp") or snapshot_mtime()

    if snap is None:
        if dry:
            print("[dry] 无快照，将建立快照（%d 条）" % len(items))
            return 0
        save_snapshot(items)
        if no_note:
            print("首次运行：快照已建（%d 条），未写备忘录" % len(items))
            return 0
        html0 = build_html(items, set(), check_stamp, check_stamp)
        ok, msg = write_note(NOTE_TITLE, html0)
        if not ok:
            fb = save_fallback(html0)
            print("[warn] 备忘录写入失败（%s），已落盘到 %s" % (msg, fb), file=sys.stderr)
        save_state({"dataStamp": check_stamp, "checkStamp": check_stamp})
        print("首次运行：快照已建（%d 条）；备忘录%s（%s）"
              % (len(items), "已写入" if ok else "写入失败", msg))
        return 0 if ok else 3

    new_keys = {k for k in cur if k not in snap}
    changed = {k for k in cur if k in snap and cur[k] != snap[k]}
    gone = {k for k in snap if k not in cur}

    if not (new_keys or changed or gone or force):
        # 无变化也要留个心跳：只在「最近检查」的日期变了才重写，
        # 免得同一天被 launchd + 手动各刷一次。否则备忘录里的时间永远定格在
        # 上一次出成绩那天，看起来就像巡检早就死了。
        same_day = (state.get("checkStamp") or "")[:10] == check_stamp[:10]
        print("无变化：%d 门课程，最新 %s" % (len(items), items[-1].get("课程名称") if items else "-"))
        if dry or (same_day and not force) or no_note:
            return 0
        html = build_html(items, set(), data_stamp or check_stamp, check_stamp)
        ok, msg = write_note(NOTE_TITLE, html)
        if not ok:
            fb = save_fallback(html)
            print("[warn] 备忘录写入失败（%s），已落盘到 %s" % (msg, fb), file=sys.stderr)
        save_state({"dataStamp": data_stamp or check_stamp, "checkStamp": check_stamp})
        print("无变化，已刷新检查时间（%s）" % msg)
        return 0 if ok else 3

    if dry:
        for k in sorted(new_keys):
            print("[dry] 新增 %s → %s" % (k, cur[k]))
        for k in sorted(changed):
            print("[dry] 变更 %s：%s → %s" % (k, snap[k], cur[k]))
        for k in sorted(gone):
            print("[dry] 消失 %s（原 %s）" % (k, snap[k]))
        return 0

    if no_note:
        save_snapshot(items)
        save_state({"dataStamp": check_stamp, "checkStamp": check_stamp})
        print("[no-note] 检测到变化：新增 %d / 变更 %d / 消失 %d（未写备忘录，快照已更新）"
              % (len(new_keys), len(changed), len(gone)))
        return 0

    html = build_html(items, new_keys, check_stamp, check_stamp)
    ok, msg = write_note(NOTE_TITLE, html)
    if not ok:
        fb = save_fallback(html)
        print("[warn] 备忘录写入失败（%s），已落盘到 %s" % (msg, fb), file=sys.stderr)
    save_snapshot(items)
    save_state({"dataStamp": check_stamp, "checkStamp": check_stamp})

    if new_keys:
        names = [k.split("|", 1)[1] for k in sorted(new_keys)]
        notify("新成绩：%s（%s）"
               % ("、".join(names), "、".join(cur[k] for k in sorted(new_keys))))
    elif changed:
        notify("成绩有更新：%d 门" % len(changed))
    elif gone:
        notify("有 %d 门成绩从系统里消失，请留意" % len(gone))

    print("已更新备忘录（%s）；新增 %d / 变更 %d / 消失 %d"
          % (msg, len(new_keys), len(changed), len(gone)))
    return 0 if ok else 3


if __name__ == "__main__":
    sys.exit(main())
