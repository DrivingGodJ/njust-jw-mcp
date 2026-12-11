#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
南理工课表 -> iCalendar (.ics) 生成器

用法:
  python3 njust_schedule_to_ics.py --weeks 5              # 只生成第5周
  python3 njust_schedule_to_ics.py --weeks 4-21           # 生成第4到21周
  python3 njust_schedule_to_ics.py --all                  # 全部有课的周
  python3 njust_schedule_to_ics.py --weeks 5 --upload      # 生成并直接写入 iCloud「学习」日历

数据源: schedule_raw.json  (由 xg.njust.edu.cn 课表接口抓取)
学期第一周周一: 2026-08-24
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone

# ---------- 配置 ----------
WORKDIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, WORKDIR)
import njust_config as cfg  # noqa: E402

RAW_JSON = os.path.join(os.getcwd(), "schedule_raw.json")
OUT_DIR = os.path.join(os.getcwd(), "ics_out")

WEEK1_MONDAY = cfg.get_term_start_date()   # 第1周周一（默认 2026-08-24）
TZ = "Asia/Shanghai"

# CalDAV 目标（iCloud）。--calendar 可覆盖集合名。
#
# ⚠️ 生产路径不走这里：自动同步用的是 sync-schedule-eventkit.py（EventKit 桥），
# 本脚本主要作为它的解析逻辑底座被 import，另有直接跑 CalDAV 的旧用法。
# 账号与 DSID 属于个人配置，不进仓库，从环境变量读：
#   NJUST_CALDAV_USER   iCloud 账号（邮箱）
#   NJUST_CALDAV_DSP    CalDAV 的 DSID 段（形如 1234567890）
CALDAV_HOST = "https://p233-caldav.icloud.com.cn"
CALDAV_USER = os.environ.get("NJUST_CALDAV_USER", "")
CALDAV_DSP = os.environ.get("NJUST_CALDAV_DSP", "")
CALDAV_BASE = CALDAV_HOST + ("/%s" % CALDAV_DSP if CALDAV_DSP else "") + "/calendars/"
CALDAV_COLLECTION = "work"                 # work = 「学习」日历
CALDAV_PW_FILE = os.path.expanduser("~/.config/vdirsyncer/icloud_password")

UID_PREFIX = "njust-"                      # 只认自己写入的事件，绝不碰别的
# 比对哪些字段：这些是日历上真正显示的东西，够用且不会因为 Apple 重写 ICS 而反复抖动
CMP_FIELDS = ("dtstart", "dtend", "summary", "location")

# 官方《南京理工大学教学时间表》节次起止（第一至十三节）
# 来源：教务处/留学生办发布的教学时间表；江阴校区课表节次列的起始时间与之完全一致
PERIODS = {
    1:  ("08:00", "08:45"),
    2:  ("08:50", "09:35"),
    3:  ("09:40", "10:25"),
    4:  ("10:40", "11:25"),
    5:  ("11:30", "12:15"),
    6:  ("14:00", "14:45"),
    7:  ("14:50", "15:35"),
    8:  ("15:50", "16:35"),
    9:  ("16:40", "17:25"),
    10: ("17:30", "18:15"),
    11: ("19:00", "19:45"),
    12: ("19:50", "20:35"),
    13: ("20:40", "21:25"),
    14: ("19:00", "20:40"),   # 14 节在课表中标为「网课」，无固定时段，占位
}
PERIOD_START = {k: v[0] for k, v in PERIODS.items()}
PERIOD_END = {k: v[1] for k, v in PERIODS.items()}

# CalDAV 目标（iCloud 的「学习」日历）
CALDAV_URL = CALDAV_BASE + CALDAV_COLLECTION + "/"

VTIMEZONE = """BEGIN:VTIMEZONE
TZID:Asia/Shanghai
X-LIC-LOCATION:Asia/Shanghai
BEGIN:STANDARD
DTSTART:19010101T000000
RDATE:19010101T000000
TZNAME:CST
TZOFFSETFROM:+080543
TZOFFSETTO:+0800
END:STANDARD
END:VTIMEZONE
"""


def parse_periods(cp):
    """'01-05' -> (1, 5)"""
    a, b = cp.split("-")
    return int(a), int(b)


def time_range(entry):
    """该条目的 (开始, 结束) 时间字符串。

    优先用显式的 startTime/endTime（晚自习这类自定义时段，如 19:20-21:25）；
    否则按 classPeriod 查官方节次表。
    """
    st = entry.get("startTime")
    en = entry.get("endTime")
    if st and en:
        return st, en
    p1, p2 = parse_periods(entry["classPeriod"])
    s = PERIOD_START.get(p1, "08:00")
    t = PERIOD_END.get(p2, "09:35")
    if p1 == 14:
        s, t = "19:00", "20:40"
    return s, t


def build_ics(entry, uid):
    wd = int(entry["weekday"])
    week = int(entry["week"])
    day = WEEK1_MONDAY + timedelta(days=(week - 1) * 7 + (wd - 1))

    st, en = time_range(entry)
    try:
        p1, p2 = parse_periods(entry["classPeriod"])
    except (ValueError, KeyError, IndexError):
        p1 = p2 = None   # 自定义时段（如晚自习）没有节次号

    ds = day.strftime("%Y%m%d") + "T" + st.replace(":", "") + "00"
    de = day.strftime("%Y%m%d") + "T" + en.replace(":", "") + "00"

    summary = entry["courseName"]
    location = entry.get("classroom") or ""
    desc_parts = []
    if entry.get("teacherName"):
        desc_parts.append("教师：" + entry["teacherName"])
    if entry.get("group"):
        desc_parts.append("分组：" + entry["group"])
    if entry.get("courseType"):
        desc_parts.append("类型：" + entry["courseType"])
    if p1 == 14:
        desc_parts.append("（网课，无固定时段）")
    desc = "\\n".join(desc_parts)

    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//njust-course-schedule//CN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        "UID:" + uid,
        "DTSTAMP:" + now,
        "DTSTART;TZID=" + TZ + ":" + ds,
        "DTEND;TZID=" + TZ + ":" + de,
        "SUMMARY:" + summary,
    ]
    if location:
        lines.append("LOCATION:" + location)
    if desc:
        lines.append("DESCRIPTION:" + desc)
    lines.append("TRANSP:OPAQUE")
    lines.append("END:VEVENT")
    lines.append(VTIMEZONE.rstrip("\n"))
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n", day, st, en


def uid_for(entry):
    key = "|".join([
        entry.get("courseNo", ""),
        entry.get("courseName", ""),
        entry.get("teacherName", ""),
        entry.get("classroom", ""),
        str(entry.get("weekday", "")),
        entry.get("classPeriod", ""),
        str(entry.get("week", "")),
    ])
    h = hashlib.md5(key.encode("utf-8")).hexdigest()[:24]
    return "njust-" + h


def apply_exclusions(entries, paths):
    """按「排除规则」过滤条目。

    规则文件是 JSON 数组，每条至少要有 `courseName`（精确匹配），可选：
    `weekday`(1-7) / `classPeriod` / `classroom`（精确匹配）、`week`（单个或数组）。
    命中任意一条规则即剔除，其余键（如 note）忽略。

    用途：学工/教务课表里仍写着、但实际已调课/取消的课。放在这里过滤，
    同步时它就成了「不在期望集合里」，日历上的旧事件会被一并删除——
    否则下次同步又会把删掉的课写回来。
    """
    rules = []
    for p in paths or []:
        if not p or not os.path.exists(p):
            continue
        rules.extend(json.load(open(p, encoding="utf-8")))
    if not rules:
        return entries

    def hit(e):
        for r in rules:
            if (r.get("courseName") or "") != (e.get("courseName") or ""):
                continue
            if "weekday" in r and str(r["weekday"]) != str(e.get("weekday")):
                continue
            if "classPeriod" in r and str(r["classPeriod"]) != str(e.get("classPeriod")):
                continue
            if "classroom" in r and str(r["classroom"]) != str(e.get("classroom")):
                continue
            if "week" in r:
                wl = r["week"]
                if not isinstance(wl, (list, tuple, set)):
                    wl = [wl]
                if int(e.get("week")) not in {int(x) for x in wl}:
                    continue
            return True
        return False

    kept = [e for e in entries if not hit(e)]
    print(f"[exclude] 排除规则 {len(rules)} 条，剔除 {len(entries) - len(kept)} 条课表记录")
    return kept


def parse_weeks_spec(spec):
    """'4,5' / '4-21' / '4,6-8' -> [4, 5] / [4..21] / [4, 6, 7, 8]"""
    ws = set()
    for part in (spec or "").split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-")
            ws.update(range(int(a), int(b) + 1))
        elif part:
            ws.add(int(part))
    return sorted(ws)


def select_weeks(entries, spec):
    if spec is None:
        return [e for e in entries]
    wanted = set(parse_weeks_spec(spec))
    return [e for e in entries if int(e["week"]) in wanted]


def upload(ics_bytes, uid, cal_url):
    pw = subprocess.check_output(["cat", CALDAV_PW_FILE], text=True).strip()
    url = cal_url + uid + ".ics"
    p = subprocess.run(
        ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
         "-X", "PUT", url, "-u", CALDAV_USER + ":" + pw,
         "-H", "Content-Type: text/calendar; charset=utf-8",
         "--data-binary", "@-"],
        input=ics_bytes, text=False, capture_output=True,
    )
    return p.stdout.decode().strip()


# ---------- sync：把日历里本周/下周的事件与最新课表对齐 ----------

def _password():
    return subprocess.check_output(["cat", CALDAV_PW_FILE], text=True).strip()


def week_range(weeks):
    """返回该组周次的本地时间区间（左闭右开）"""
    ws = sorted({int(w) for w in weeks})
    start = WEEK1_MONDAY + timedelta(days=(min(ws) - 1) * 7)
    end = WEEK1_MONDAY + timedelta(days=(max(ws) - 1) * 7 + 7)
    return start, end


def _utc_stamp(d, hour=0):
    dt = datetime(d.year, d.month, d.day, hour, tzinfo=timezone(timedelta(hours=8)))
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _stamp_date(stamp):
    """'20260928T140000' -> date(2026, 9, 28)；解析不了返回 None"""
    try:
        return date(int(stamp[0:4]), int(stamp[4:6]), int(stamp[6:8]))
    except (ValueError, IndexError):
        return None


def fetch_remote_events(cal_url, first_day, last_day_excl, pw):
    """calendar-query REPORT：拿回区间内所有事件（含原始 ICS）"""
    # 前后各留一天，避免时区边界漏掉
    body = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">\n'
        '  <d:prop><d:getetag/><c:calendar-data/></d:prop>\n'
        '  <c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">\n'
        '    <c:time-range start="%s" end="%s"/>\n'
        '  </c:comp-filter></c:comp-filter></c:filter>\n'
        '</c:calendar-query>\n'
    ) % (_utc_stamp(first_day - timedelta(days=1)),
         _utc_stamp(last_day_excl + timedelta(days=1)))

    p = subprocess.run(
        ["curl", "-s", "-X", "REPORT", cal_url,
         "-u", CALDAV_USER + ":" + pw,
         "-H", "Depth: 1",
         "-H", "Content-Type: application/xml; charset=utf-8",
         "--data-binary", "@-"],
        input=body.encode("utf-8"), capture_output=True,
    )
    import xml.etree.ElementTree as ET
    NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav"}
    try:
        root = ET.fromstring(p.stdout.decode("utf-8", "replace"))
    except ET.ParseError:
        return []

    out = []
    for resp in root.findall("d:response", NS):
        href = (resp.findtext("d:href", default="", namespaces=NS) or "").strip()
        data = resp.findtext(".//c:calendar-data", default="", namespaces=NS) or ""
        ev = parse_ics_vevent(data)
        if ev and ev.get("uid"):
            ev["href"] = href
            out.append(ev)
    return out


def parse_ics_vevent(text):
    """从 ICS 文本里取第一个 VEVENT 的关键字段（已解折叠续行）"""
    if not text:
        return None
    text = text.replace("\r\n", "\n").replace("\n ", "").replace("\n\t", "")
    m = None
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        if ln.strip() == "BEGIN:VEVENT":
            m = i
            break
    if m is None:
        return None
    block = []
    for ln in lines[m + 1:]:
        if ln.strip() == "END:VEVENT":
            break
        block.append(ln)

    def get(name):
        for ln in block:
            if ln.upper().startswith(name + ":") or ln.upper().startswith(name + ";"):
                return ln.split(":", 1)[1].strip()
        return ""
    return {
        "uid": get("UID"),
        "dtstart": get("DTSTART"),
        "dtend": get("DTEND"),
        "summary": get("SUMMARY"),
        "location": get("LOCATION"),
    }


def delete_event(href, pw):
    url = href if href.startswith("http") else CALDAV_HOST + href
    p = subprocess.run(
        ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
         "-X", "DELETE", url, "-u", CALDAV_USER + ":" + pw],
        capture_output=True,
    )
    return p.stdout.decode().strip()


def run_sync(sel, cal_url, cal_name, out_dir, quiet=False, weeks=None, only_courses=None,
             include_past=False):
    """把日历里该区间的事件对齐到 sel（增/改/删），返回 (added, updated, removed, kept)

    only_courses: 只处理这些课程（精确匹配 SUMMARY），其余课程**一概不读不写**——
    这是「只改某门课，别动日历其他部分」的保证。
    weeks: 本次覆盖的周次列表（不传则从 sel 推）。**必须显式传**：只改某门课时
    sel 可能为空或只覆盖少数周，从 sel 推会算出一个过窄的区间。
    include_past: 默认 False = **历史冻结**。今天之前的课表事件一概不新增、不更新、
    不删除。理由（2026-10-11 踩到）：用户会自己清理日历，把已上完的课/晚自习删掉，
    全量同步若不设防就会把它们**复活**回来；用户明确要求「不要覆盖我自己加减的日程」。
    确需回填历史时才加 --include-past。
    """
    pw = _password()
    today_stamp = date.today().strftime("%Y%m%d")

    expected = {}
    for e in sel:
        uid = uid_for(e)
        ics, day, s, t = build_ics(e, uid)
        expected[uid] = {
            "dtstart": day.strftime("%Y%m%d") + "T" + s.replace(":", "") + "00",
            "dtend": day.strftime("%Y%m%d") + "T" + t.replace(":", "") + "00",
            "summary": e["courseName"],
            "location": e.get("classroom") or "",
            "ics": ics,
            "label": f"W{e['week']} {day} {s}-{t} {e['courseName']}",
        }

    wl = weeks if weeks else ([int(e["week"]) for e in sel] or [1])
    first_day, last_day_excl = week_range(wl)
    # 查询时为了时区安全前后各留一天，所以拿回来的事件必须按「实际日期」再精确过滤一次，
    # 否则会误删相邻周次的课（踩过：删掉过第 6 周的一条）。
    remote = fetch_remote_events(cal_url, first_day, last_day_excl, pw)

    mine = {}
    for ev in remote:
        uid = ev.get("uid") or ""
        if not uid.startswith(UID_PREFIX):
            continue
        if only_courses is not None and (ev.get("summary") or "") not in only_courses:
            continue
        d = _stamp_date(ev.get("dtstart") or "")
        if d is None or not (first_day <= d < last_day_excl):
            continue
        mine[uid] = ev

    added = updated = removed = kept = 0
    past_expected = past_kept = 0
    details = []

    def _past(dtstart):
        # dtstart 形如 20260915T192000（本地时间，无时区），取日期部分与今天比
        return bool(dtstart) and dtstart[:8] < today_stamp

    for uid, exp in expected.items():
        if not include_past and _past(exp["dtstart"]):
            # 历史冻结：这条课在今天之前。无论日历里有没有，都不写、不改、不补。
            # （日历里若已被用户删掉 → 不复活；若被用户改过 → 不覆盖回原样。）
            past_expected += 1
            continue
        rem = mine.get(uid)
        if rem is None:
            code = upload(exp["ics"].encode("utf-8"), uid, cal_url)
            added += 1
            details.append(f"  + 新增  {exp['label']}  [{code}]")
        elif any((rem.get(f) or "") != exp[f] for f in CMP_FIELDS):
            diff = [f for f in CMP_FIELDS if (rem.get(f) or "") != exp[f]]
            code = upload(exp["ics"].encode("utf-8"), uid, cal_url)
            updated += 1
            details.append(f"  ~ 更新  {exp['label']}  ({'/'.join(diff)})  [{code}]")
        else:
            kept += 1

    for uid, rem in mine.items():
        if uid not in expected:
            if not include_past and _past(rem.get("dtstart") or ""):
                # 历史冻结：也不删今天之前的事件（用户可能自己留着做记录）
                past_kept += 1
                continue
            code = delete_event(rem["href"], pw)
            removed += 1
            details.append(f"  - 删除  {rem.get('summary', '')}  {rem.get('dtstart', '')}  [{code}]")

    changed = added + updated + removed
    tail = (f"（今天之前的 {past_expected} 条历史事件已冻结，一律不碰）"
            if (past_expected or past_kept) and not include_past else "")
    if changed == 0:
        print(f"[sync] 日历已是最新：{len(expected) - past_expected} 条应同步条目全部一致，未做任何操作。{tail}")
    else:
        print(f"[sync] 检测到 {changed} 处差异，已对齐（新增 {added} / 更新 {updated} / 删除 {removed}，未变 {kept}）：{tail}")
        if not quiet:
            for d in details:
                print(d)

    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        for e in sel:
            uid = uid_for(e)
            ics, _, _, _ = build_ics(e, uid)
            with open(os.path.join(out_dir, uid + ".ics"), "w", encoding="utf-8", newline="") as f:
                f.write(ics)

    return added, updated, removed, kept


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--weeks", default=None, help="周次, 如 5 或 4-21 或 4,6,8")
    ap.add_argument("--all", action="store_true", help="全部周次")
    ap.add_argument("--upload", action="store_true", help="写入 iCloud「学习」日历")
    ap.add_argument("--dry", action="store_true", help="只看结果不上传")
    ap.add_argument("--sync", action="store_true",
                    help="与日历逐条比对：相同不动，有差异才替换（增/改/删）")
    ap.add_argument("--quiet", action="store_true", help="sync 时只输出一行结论")
    ap.add_argument("--json", default=RAW_JSON, help="课表 JSON 路径")
    ap.add_argument("--extra", action="append", default=None,
                    help="额外事件 JSON（教务系统独有课程、晚自习等），合并进本次选择；"
                         "可重复传多个。同步时必须带上，否则会被当成多余事件删掉。")
    ap.add_argument("--exclude", action="append", default=None,
                    help="排除规则 JSON（courseName 必填，可选 weekday/classPeriod/classroom/week）；"
                         "命中的课表条目不写入日历，同步时还会删掉日历里对应的旧事件。可重复传多个。")
    ap.add_argument("--only-course", action="append", default=None,
                    help="只处理这些课程（精确匹配 courseName，可重复传）。同步时其余课程"
                         "**一概不读不写**——「只改某门课、别动日历其他部分」就用它。")
    ap.add_argument("--wide", action="store_true",
                    help="允许 --sync 跨度超过 4 周。默认拒绝，防止一次同步误伤日历的其他部分。")
    ap.add_argument("--include-past", action="store_true",
                    help="默认（不加本参数）**历史冻结**：今天之前的课表事件不新增/不更新/不删除，"
                         "避免把用户手动删掉的旧课/晚自习复活。确需回填历史才加。")
    ap.add_argument("--calendar", default=CALDAV_COLLECTION,
                    help="iCloud 日历集合名（默认 work = 「学习」）")
    ap.add_argument("--out", default=OUT_DIR, help=".ics 输出目录（--sync 时传空串可跳过）")
    args = ap.parse_args()

    entries = json.load(open(args.json, encoding="utf-8"))
    if args.extra:
        # 去重分两层：
        #   ① UID 完全相同 → 跳过；
        #   ② **同一课时**（课名+星期+周次+节次全同）冲突 → 以 `--extra` 为准，丢掉主源那条。
        # 为什么 ② 是「extra 优先」而不是「主源优先」：extra 是教务口径（教学安排以此为准，
        # 2026-09-15 用户确认「以教务系统为准」），而日历里现存的正是教务版本。等学工系统后来
        # 也补上同一门课后，两边 courseNo 不同 → UID 不同，若让主源胜出，就会凭空产生一次
        # 「删旧+建新」的抖动，甚至两边都写进去变重复
        # （2026-09-15 踩到：学工一夜之间补全了全部课程，旧口径下一跑就是几十条重复）。
        #
        # 键取「课名+星期+周次」而**不含节次**：教务只给到大节，节次（时间）以学工为准，
        # 所以覆盖条目里的 classPeriod 直接沿用学工的，两者必须视为同一课时。
        def slot(e):
            return (e.get("courseName", ""), str(e.get("weekday", "")), str(e.get("week", "")))

        extra_rows = []
        for path in args.extra:
            if not os.path.exists(path):
                continue
            extra_rows.extend(json.load(open(path, encoding="utf-8")))

        if extra_rows:
            extra_slots = {slot(e) for e in extra_rows}
            kept = [e for e in entries if slot(e) not in extra_slots]
            if len(kept) != len(entries):
                print(f"[extra] 同课时冲突 {len(entries) - len(kept)} 条：以 --extra（教务口径）为准")
            entries = kept

        have = {uid_for(e) for e in entries}
        for e in extra_rows:
            u = uid_for(e)
            if u not in have:
                have.add(u)
                entries.append(e)
    entries = apply_exclusions(entries, args.exclude)
    if args.sync:
        if args.weeks is None:
            print("--sync 需要配合 --weeks，如 --weeks 4,5")
            sys.exit(1)
        wl = parse_weeks_spec(args.weeks)
        span = (max(wl) - min(wl) + 1) if wl else 0
        # 用户明确要求：改动不要波及日历的其他部分（他会自己加减条目）。
        # 所以大范围对齐必须显式声明意图；只想改某门课就用 --only-course。
        if span > 4 and not args.wide and not args.only_course:
            print("拒绝执行：本次同步跨度 %d 周（> 4 周）。" % span)
            print("为了不改动日历的其他部分：只改某门课请加 --only-course <课程名>；")
            print("确实要做全学期对齐，再加 --wide 明确确认。")
            sys.exit(1)
        only = set(args.only_course) if args.only_course else None
        sel = select_weeks(entries, args.weeks)
        if only is not None:
            before = len(sel)
            sel = [e for e in sel if e["courseName"] in only]
            print(f"[only-course] 限定为 {sorted(only)}：{before} -> {len(sel)} 条")
        sel.sort(key=lambda e: (int(e["week"]), int(e["weekday"]), e["classPeriod"]))
        cal_url = CALDAV_BASE + args.calendar + "/"
        n, u, r, _ = run_sync(sel, cal_url, args.calendar, args.out, quiet=args.quiet,
                              weeks=wl, only_courses=only, include_past=args.include_past)
        sys.exit(0 if (n + u + r) == 0 else 10)

    spec = None if args.all else args.weeks
    if not args.all and spec is None:
        print("需要 --weeks 或 --all")
        sys.exit(1)

    cal_url = CALDAV_BASE + args.calendar + "/"
    sel = select_weeks(entries, spec)
    sel.sort(key=lambda e: (int(e["week"]), int(e["weekday"]), e["classPeriod"]))

    print(f"共 {len(sel)} 条记录" + (f" -> 日历 {args.calendar}" if args.upload else ""))
    if args.dry:
        for e in sel:
            print(f"  W{e['week']} 周{e['weekday']} {e['classPeriod']}  {e['courseName']} @ {e['classroom']}")
        return

    os.makedirs(args.out, exist_ok=True)
    ok = fail = 0
    for e in sel:
        uid = uid_for(e)
        ics, day, st, en = build_ics(e, uid)
        fn = os.path.join(args.out, uid + ".ics")
        with open(fn, "w", encoding="utf-8", newline="") as f:
            f.write(ics)
        if args.upload:
            code = upload(ics.encode("utf-8"), uid, cal_url)
            flag = "OK " if code in ("200", "201", "204") else "FAIL"
            if code in ("200", "201", "204"):
                ok += 1
            else:
                fail += 1
            print(f"  [{flag} {code}] W{e['week']} {day} {st}-{en}  {e['courseName']}  ({e['classroom']})")
        else:
            print(f"  W{e['week']} {day} {st}-{en}  {e['courseName']}  ({e['classroom']})")
    print(f"\n生成 {len(sel)} 个 .ics -> {args.out}")
    if args.upload:
        print(f"上传成功 {ok} / 失败 {fail}")


if __name__ == "__main__":
    main()
