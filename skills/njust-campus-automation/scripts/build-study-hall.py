#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成 data/study_hall.json —— 晚自习。

规则（2026-09-15 与用户逐条确认）：
  · 时段：19:20–21:25（不在官方节次体系里，用 startTime/endTime 直写）
  · 星期：周日 ~ 周四（weekday 7,1,2,3,4）
  · 周次：第 4–19 周。**第 1–3 周不排**（8/24–9/13 为夏季学期 / 军事训练期）
  · 停排日期 SKIP_DATES：临时停 + 国庆假期
  · 照常排日期 FORCE_DATES：虽落在中秋/国庆假期区间，但用户确认要上

用法:
  python3 scripts/build-study-hall.py            # 重新生成
  python3 scripts/build-study-hall.py --dry      # 只打印结果不写文件

改完记得跑一次同步，日历才会跟着变：
  python3 scripts/njust_schedule_to_ics.py --sync --json <课表.json> --weeks 1-21 \
      --calendar work --out "" --extra data/extra_courses.json \
      --extra data/study_hall.json --exclude data/exclusions.json
"""
import argparse
import json
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import njust_config as cfg  # noqa: E402

WEEK1_MONDAY = cfg.get_term_start_date()   # 第 1 周周一（默认 2026-08-24）
WEEKS = range(4, 20)                      # 第 4–19 周
WEEKDAYS = (7, 1, 2, 3, 4)                # 周日、周一、周二、周三、周四
START_TIME, END_TIME = "19:20", "21:25"
CLASS_PERIOD = "19:20-21:25"              # 仅作为 UID 的一部分，不参与时间计算

# 这些日期不上晚自习
SKIP_DATES = {
    date(2026, 9, 24),   # 周四 第5周 —— 用户确认临时无晚自习
    date(2026, 9, 30),   # 周三 第6周 —— 用户确认临时无晚自习
    date(2026, 10, 1),   # 周四 第6周 —— 国庆
    date(2026, 10, 4),   # 周日 第6周 —— 国庆
    date(2026, 10, 5),   # 周一 第7周 —— 国庆
    date(2026, 10, 6),   # 周二 第7周 —— 国庆
}

# 这些日期照常上（落在假期区间内，但用户确认要上）
FORCE_DATES = {
    date(2026, 9, 27),   # 周日 第5周 —— 中秋假期内的周日
    date(2026, 10, 7),   # 周三 第7周 —— 国庆最后一天
}

OUT = os.path.join(cfg.resolve_data_dir(), "study_hall.json")

WD_CN = "一二三四五六日"


def build():
    rows = []
    for wd in WEEKDAYS:
        for wk in WEEKS:
            day = WEEK1_MONDAY + timedelta(days=(wk - 1) * 7 + (wd - 1))
            if day in SKIP_DATES and day not in FORCE_DATES:
                continue
            rows.append({
                "courseName": "晚自习",
                "weekday": wd,
                "classPeriod": CLASS_PERIOD,
                "week": wk,
                "startTime": START_TIME,
                "endTime": END_TIME,
                "teacherName": "",
                "classroom": "",
            })
    rows.sort(key=lambda e: (e["weekday"], e["week"]))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="只打印不写文件")
    args = ap.parse_args()

    rows = build()
    days = sorted(WEEK1_MONDAY + timedelta(days=(e["week"] - 1) * 7 + (e["weekday"] - 1)) for e in rows)
    print("共 %d 条，%s ~ %s" % (len(rows), days[0], days[-1]))
    print("不上晚自习的日期：" + "、".join(
        "%s(%s)" % (d, WD_CN[d.weekday()]) for d in sorted(SKIP_DATES - FORCE_DATES)))
    print("假期里照常上的日期：" + "、".join(
        "%s(%s)" % (d, WD_CN[d.weekday()]) for d in sorted(FORCE_DATES)))

    if args.dry:
        return
    path = os.path.normpath(OUT)
    cfg.atomic_write_json(path, rows, mode=0o644, indent=1)
    print("已写入 " + path)


if __name__ == "__main__":
    sys.exit(main())
