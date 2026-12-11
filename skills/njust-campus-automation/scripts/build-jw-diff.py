#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
按「以教务系统为准」把两边的冲突补进 data/extra_courses.json。

背景与取舍（2026-09-15 与用户确认）：
  · 学工（xg）与教务（bkjw）都能取到课表，两边偶尔不一致。
  · **冲突时以教务为准**（教务是教学安排的权威口径）。
  · 但两边的 courseNo 不同 → UID 不同，若让学工版本胜出，日历上会凭空
    「删旧+建新」；若两边都写，又会变成重复条目。所以用 extra_courses.json
    作为「教务口径覆盖清单」，同步时同一课时（课名+星期+周次）以它为准。
  · **节次（时间）保留学工**：学工给到具体节次，教务只到大节，学工更准。
    教师/教室用教务的。

做法：读学工 + 教务两份课表，找出「(课名,星期,周次) 相同但教师或教室不同」的
课时，生成覆盖条目并合并进 extra_courses.json。**已有条目原样保留**，只增不改。

用法:
  python3 scripts/build-jw-diff.py --sg <学工.json> --jw <教务.json> [--dry]
"""
import argparse
import collections
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import njust_config as cfg  # noqa: E402

DAJIE = {'第一大节': (1, 3), '第二大节': (4, 5), '第三大节': (6, 7),
         '第四大节': (8, 10), '第五大节': (11, 13), '中午': (14, 14)}

OUT = os.path.join(cfg.resolve_data_dir(), "extra_courses.json")


def expand(s):
    out = set()
    for p in (s or "").split(','):
        p = p.strip()
        if '-' in p:
            a, b = p.split('-')
            out.update(range(int(a), int(b) + 1))
        elif p.isdigit():
            out.add(int(p))
    return out


def parse_jw(rows):
    """教务课表 -> {(课名, 星期, 周次): (教师, 教室)}（大节已合并，只取教师/教室）"""
    recs = collections.defaultdict(lambda: collections.defaultdict(set))
    meta = {}
    for row in rows:
        if row.get('label') not in DAJIE:
            continue
        p1, p2 = DAJIE[row['label']]
        for wd, entries in enumerate(row.get('days', []), start=1):
            for e in entries:
                m = re.match(r'([\d,\-]+)\(周\)', e.get('weeks') or '')
                if not m:
                    continue
                for wk in expand(m.group(1)):
                    recs[(e['name'], wd)][wk].update(range(p1, p2 + 1))
                    meta[(e['name'], wd, wk)] = (e.get('teacher') or '', e.get('room') or '')
    return recs, meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sg', required=True, help='学工课表 JSON')
    ap.add_argument('--jw', required=True, help='教务课表 JSON')
    ap.add_argument('--dry', action='store_true')
    args = ap.parse_args()

    sg = json.load(open(args.sg, encoding='utf-8'))
    recs, meta = parse_jw(json.load(open(args.jw, encoding='utf-8')))
    path = os.path.normpath(OUT)
    extra = json.load(open(path, encoding='utf-8')) if os.path.exists(path) else []

    # 已有覆盖条目占用的课时
    covered = {(e['courseName'], int(e['weekday']), int(e['week'])) for e in extra}
    # 学工口径：(课名,星期,周次) -> (教师, 教室, 节次)
    sg_map = {}
    for e in sg:
        sg_map[(e['courseName'], int(e['weekday']), int(e['week']))] = (
            e.get('teacherName') or '', e.get('classroom') or '', e['classPeriod'])

    added = []
    for (name, wd, wk), (tch, room) in sorted(meta.items(), key=lambda x: (x[0][1], x[0][2], x[0][0])):
        key = (name, wd, wk)
        if key in covered:
            continue
        cur = sg_map.get(key)
        if cur is None:
            continue                      # 学工没有 → 不属于“冲突”，由 coverage 逻辑负责
        cur_tch, cur_room, period = cur
        if tch == cur_tch and room == cur_room:
            continue                      # 两边一致，无需覆盖
        added.append({'courseName': name, 'weekday': wd, 'classPeriod': period,
                      'week': wk, 'teacherName': tch, 'classroom': room,
                      'group': '', 'note': '教师/教室以教务为准'})

    print("教务与学工冲突、需要按教务覆盖的课时：%d 条" % len(added))
    agg = collections.defaultdict(set)
    for e in added:
        agg[(e['courseName'], e['weekday'], e['classPeriod'], e['classroom'], e['teacherName'])].add(e['week'])
    for k, ws in sorted(agg.items(), key=lambda x: (x[0][1], x[0][0])):
        print("   %-16s 周%s 节%s @%s 教师=%s 周次=%s" % (k[0], k[1], k[2], k[3], k[4], sorted(ws)))

    if not added:
        print("无需新增加条目，extra_courses.json 保持不变。")
        return 0
    if args.dry:
        return 0

    extra.extend(added)
    extra.sort(key=lambda e: (e['weekday'], e['courseName'], e['week']))
    cfg.atomic_write_json(path, extra, mode=0o644, indent=1)
    print("已写回 %s（%d -> %d 条）" % (path, len(extra) - len(added), len(extra)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
