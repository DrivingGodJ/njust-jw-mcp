#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""课表 → 本地「学习」日历（EventKit 后端）

为什么需要这个脚本
------------------
原来的写入通道是 CalDAV 直连 caldav.icloud.com。2026-11-16 起 Apple 应用专用密码
失效，PUT 一律返回 401，但 `njust_schedule_to_ics.py` 只把 401 打成标记、仍然
统计成「新增」，于是同步看起来成功、日历实际上一条没变（2026-11-18 发现）。

本脚本改用已授权的 CalendarBridge.app（EventKit）写日历：
iCloud 账户由系统代管，不需要应用专用密码，写入后由日历 app 自动同步到手机。

幂等
----
EventKit 不支持自定义 UID，所以维护一份本地映射
`~/.config/njust/schedule-event-map.json`（uid → EKEvent identifier）。
- 首次运行会把「同一天同时刻 + 同名」的已有事件**认领**进映射，避免重建一遍重复条目；
- 之后只增/改/删映射里记录的事件，**绝不碰用户自己加的日程**；
- 历史冻结（默认）：今天之前的一律不写不改不删。

用法（与 njust_schedule_to_ics.py 同名参数，可直接替换）
    sync-schedule-eventkit.py --sync --json s.json --weeks 13,14
    sync-schedule-eventkit.py --sync --json s.json --weeks 13 --dry-run
退出码：0 无差异 / 10 有差异并已对齐 / 1 参数或安全校验拒绝 / 3 出错
"""
import argparse
import json
import os
import subprocess
import sys
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import njust_config as cfg  # noqa: E402
import njust_schedule_to_ics as base  # noqa: E402

CB = cfg.get_cb_sh()
MAP_PATH = os.path.expanduser('~/.config/njust/schedule-event-map.json')
CAL_NAME = cfg.get_calendar()
TOL = 120  # 秒：认领已有事件时允许的开始时刻偏差


# ---------------- calendar bridge ----------------
def bridge(command, args, timeout=45):
    p = subprocess.run([CB, command, json.dumps(args, ensure_ascii=False)],
                       capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError('CalendarBridge %s 失败：%s' % (command, (p.stderr or '').strip()[:200]))
    return json.loads(p.stdout or '{}')


def read_events(cal, lo, hi):
    res = bridge('events', {'calendar': cal,
                            'start': lo.strftime('%Y-%m-%d %H:%M'),
                            'end': hi.strftime('%Y-%m-%d %H:%M')})
    out = []
    for ev in res.get('events') or []:
        st = parse_iso(ev.get('start'))
        if st is None:
            continue
        out.append({
            'id': ev.get('id'),
            'title': ev.get('title') or '',
            'location': ev.get('location') or '',
            'start': st,
            'end': parse_iso(ev.get('end')) or st,
        })
    return out


def parse_iso(s):
    try:
        return (datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ')
                .replace(tzinfo=base.timezone.utc).astimezone().replace(tzinfo=None))
    except Exception:
        return None


# ---------------- 期望集合 ----------------
def _parse_period_range(cp):
    """Parse '06-07' or '08' -> (start_int, end_int), or None if unparseable."""
    if not cp or not isinstance(cp, str):
        return None
    parts = cp.strip().split('-')
    try:
        if len(parts) == 2:
            a, b = int(parts[0]), int(parts[1])
            return (min(a, b), max(a, b))
        if len(parts) == 1 and parts[0].isdigit():
            a = int(parts[0])
            return (a, a)
    except ValueError:
        return None
    return None


def periods_overlap(p1, p2):
    """Return True if two classPeriod specs overlap (or either cannot be parsed)."""
    r1 = _parse_period_range(p1)
    r2 = _parse_period_range(p2)
    if r1 is None or r2 is None:
        return True
    return not (r1[1] < r2[0] or r2[1] < r1[0])


def load_entries(json_path, extras, excludes):
    with open(json_path, encoding='utf-8') as f:
        entries = json.load(f)
    extra_rows = []
    for path in extras or []:
        if path and os.path.exists(path):
            with open(path, encoding='utf-8') as f:
                extra_rows.extend(json.load(f))
    if extra_rows:
        def slot(e):
            return (e.get('courseName', ''), str(e.get('weekday', '')), str(e.get('week', '')))
        extra_by_slot = {}
        for e in extra_rows:
            extra_by_slot.setdefault(slot(e), []).append(e.get('classPeriod', ''))
        kept = [
            e for e in entries
            if not any(
                periods_overlap(e.get('classPeriod', ''), ep)
                for ep in extra_by_slot.get(slot(e), ())
            )
        ]
        if len(kept) != len(entries):
            print('[extra] 同课时冲突 %d 条：以 --extra（教务口径）为准' % (len(entries) - len(kept)))
        entries = kept
        have = {base.uid_for(e) for e in entries}
        for e in extra_rows:
            u = base.uid_for(e)
            if u not in have:
                have.add(u)
                entries.append(e)
    return base.apply_exclusions(entries, excludes)


def build_expected(sel):
    exp = {}
    for e in sel:
        uid = base.uid_for(e)
        ics, day, s, t = base.build_ics(e, uid)
        sh, sm = [int(x) for x in s.split(':')]
        eh, em = [int(x) for x in t.split(':')]
        st = datetime(day.year, day.month, day.day, sh, sm)
        en = datetime(day.year, day.month, day.day, eh, em)
        if en <= st:
            en += timedelta(hours=1)
        exp[uid] = {
            'summary': e['courseName'],
            'location': e.get('classroom') or '',
            'start': st,
            'end': en,
            'label': 'W%s %s %s-%s %s' % (e.get('week'), day, s, t, e['courseName']),
            'course': e['courseName'],
        }
    return exp


def load_map():
    if not os.path.exists(MAP_PATH):
        return {}
    try:
        return json.load(open(MAP_PATH, encoding='utf-8'))
    except Exception:
        return {}


def save_map(m):
    cfg.atomic_write_json(MAP_PATH, m, mode=0o600, indent=1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sync', action='store_true')
    ap.add_argument('--json', default=os.path.join(os.getcwd(), 'schedule_raw.json'))
    ap.add_argument('--weeks', default=None)
    ap.add_argument('--calendar', default=CAL_NAME)
    ap.add_argument('--extra', action='append', default=None)
    ap.add_argument('--exclude', action='append', default=None)
    ap.add_argument('--only-course', action='append', default=None)
    ap.add_argument('--wide', action='store_true')
    ap.add_argument('--include-past', action='store_true')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--quiet', action='store_true')
    args = ap.parse_args()

    if not args.sync or not args.weeks:
        print('需要 --sync --weeks <周次>')
        return 1

    wl = base.parse_weeks_spec(args.weeks)
    span = (max(wl) - min(wl) + 1) if wl else 0
    if span > 4 and not args.wide and not args.only_course:
        print('拒绝执行：本次同步跨度 %d 周（> 4 周）。只改某门课请加 --only-course，全学期对齐加 --wide。' % span)
        return 1

    entries = load_entries(args.json, args.extra, args.exclude)
    sel = base.select_weeks(entries, args.weeks)
    only = set(args.only_course) if args.only_course else None
    if only is not None:
        before = len(sel)
        sel = [e for e in sel if e['courseName'] in only]
        print('[only-course] 限定为 %s：%d -> %d 条' % (sorted(only), before, len(sel)))

    expected = build_expected(sel)
    cal = args.calendar
    today = date.today()

    first_day, last_day_excl = base.week_range(wl)
    lo = datetime.combine(first_day, datetime.min.time()) - timedelta(days=1)
    hi = datetime.combine(last_day_excl, datetime.min.time()) + timedelta(days=1)

    try:
        existing = read_events(cal, lo, hi)
    except Exception as ex:
        print('[ERR] 读取日历失败：%s' % ex)
        return 3

    emap = load_map()

    # ---- 纵深防御：期望集合为空时绝不动删除逻辑 ----
    # 上游（fetch-schedule-http.py）已经会拦住维护态的空数据，但万一 JSON 被
    # --json 显式传入、或是别的原因到这里是空的，删除循环会把映射里所有落在
    # 窗口内的课全删掉。宁可这一轮什么都不做。
    if args.sync and not expected:
        print('[ERR] 期望事件集合为空（0 门课）—— 拒绝执行，避免误删日历', file=sys.stderr)
        return 4

    # ---- 认领：已有事件里与本轮期望同名同时刻的，纳入映射（避免重复） ----
    adopted = 0
    by_id = {ev['id']: ev for ev in existing}
    claimed = {v['id'] for v in emap.values()}
    for uid, exp in expected.items():
        if uid in emap:
            continue
        for ev in existing:
            if ev['id'] in claimed:
                continue
            if ev['title'] != exp['summary']:
                continue
            if abs((ev['start'] - exp['start']).total_seconds()) <= TOL:
                emap[uid] = {'id': ev['id'], 'title': ev['title']}
                claimed.add(ev['id'])
                adopted += 1
                break

    added = updated = removed = kept = past = 0
    lines = []

    # ---- 增 / 改 ----
    for uid, exp in expected.items():
        frozen = (not args.include_past) and exp['start'].date() < today
        cur = emap.get(uid)
        ev = by_id.get(cur['id']) if cur else None
        if ev is None and cur:
            # 映射里有但日历里找不到（用户删了）→ 丢掉映射后按新建处理；
            # 历史事件不复活。
            emap.pop(uid, None)
            cur = None
        if frozen:
            past += 1
            continue
        if ev is None:
            if args.dry_run:
                added += 1
                lines.append('    + 新增  %s' % exp['label'])
                continue
            try:
                r = bridge('create', {
                    'calendar': cal,
                    'title': exp['summary'],
                    'start': exp['start'].strftime('%Y-%m-%d %H:%M'),
                    'end': exp['end'].strftime('%Y-%m-%d %H:%M'),
                    'location': exp['location'],
                    'notes': '南理工课表（自动同步）',
                })
                new_id = (r.get('event') or {}).get('id')
                if new_id:
                    emap[uid] = {'id': new_id, 'title': exp['summary']}
                added += 1
                lines.append('    + 新增  %s' % exp['label'])
            except Exception as ex:
                print('    ! 新建失败 %s：%s' % (exp['label'], ex))
            continue

        same = (ev['title'] == exp['summary']
                and ev['location'] == exp['location']
                and abs((ev['start'] - exp['start']).total_seconds()) <= TOL
                and abs((ev['end'] - exp['end']).total_seconds()) <= TOL)
        if same:
            kept += 1
            continue
        if args.dry_run:
            updated += 1
            lines.append('    ~ 更新  %s' % exp['label'])
            continue
        try:
            bridge('update', {
                'id': ev['id'],
                'title': exp['summary'],
                'start': exp['start'].strftime('%Y-%m-%d %H:%M'),
                'end': exp['end'].strftime('%Y-%m-%d %H:%M'),
                'location': exp['location'],
            })
            updated += 1
            lines.append('    ~ 更新  %s' % exp['label'])
        except Exception as ex:
            print('    ! 更新失败 %s：%s' % (exp['label'], ex))

    # ---- 删：映射里、落在本次窗口内、已不在期望集合里的 ----
    for uid in list(emap.keys()):
        if uid in expected:
            continue
        ev = by_id.get(emap[uid]['id'])
        if not ev:
            emap.pop(uid, None)
            continue
        if only is not None and uid not in expected:
            continue  # 限定课程时绝不删别的
        if not (lo <= ev['start'] <= hi):
            continue
        if (not args.include_past) and ev['start'].date() < today:
            continue
        if args.dry_run:
            removed += 1
            lines.append('    - 删除  %s %s' % (ev['start'].strftime('%m-%d %H:%M'), ev['title']))
            continue
        try:
            bridge('delete', {'id': ev['id']})
            emap.pop(uid, None)
            removed += 1
            lines.append('    - 删除  %s %s' % (ev['start'].strftime('%m-%d %H:%M'), ev['title']))
        except Exception as ex:
            print('    ! 删除失败 %s：%s' % (ev['title'], ex))

    if not args.dry_run:
        save_map(emap)

    total = added + updated + removed
    print('[sync] 检测到 %d 处差异，%s（新增 %d / 更新 %d / 删除 %d，未变 %d）%s'
          % (total,
             '待执行' if args.dry_run else '已对齐',
             added, updated, removed, kept,
             ('：（今天之前的 %d 条历史事件已冻结，一律不碰）' % past) if past else ''))
    if adopted and not args.quiet:
        print('[sync] 认领已有事件 %d 条（避免重复创建）' % adopted)
    for l in lines:
        print(l)
    return 10 if total else 0


if __name__ == '__main__':
    sys.exit(main())
