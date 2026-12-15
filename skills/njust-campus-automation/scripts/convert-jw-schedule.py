#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把教务课表（fetch-jw-schedule.py 的输出）展开成学工逐周记录格式。

学工接口每条记录对应「某周某天某节的一次课」（week, weekday, classPeriod,
courseName, teacherName, classroom），而教务课表是每门课带 classWeek 数组。
学工不可用时（zovecenter 宕机等），日历同步用本转换器吃教务数据。

用法:
    convert-jw-schedule.py --in jw-schedule.json --weeks 17,18 --out schedule.json

退出码: 0 成功 / 4 目标周 0 条课程（与 fetch-schedule-http 的兜底闸门同语义，
        数据不可信，不往下游传空集）
"""

import argparse
import json
import sys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", required=True, help="教务课表 JSON")
    ap.add_argument("--weeks", required=True, help="逗号分隔周次，如 17,18")
    ap.add_argument("--out", required=True, help="输出路径（学工逐周格式）")
    a = ap.parse_args()

    weeks = [int(x) for x in a.weeks.split(",") if x.strip()]
    d = json.load(open(a.inp, encoding="utf-8"))
    courses = d.get("courses") if isinstance(d, dict) else d
    if not isinstance(courses, list):
        sys.stderr.write("输入格式不对：没有 courses 数组\n")
        return 3

    out = []
    for c in courses:
        cweeks = c.get("classWeek") or []
        for w in weeks:
            if w in cweeks:
                out.append({
                    "week": w,
                    "weekday": c.get("weekday"),
                    "classPeriod": c.get("classPeriod"),
                    "courseName": c.get("courseName"),
                    "teacherName": c.get("teacherName") or "",
                    "classroom": c.get("classroom") or "",
                    "source": "jw-fallback",
                })

    if not out:
        sys.stderr.write("教务课表在第 %s 周没有可展开的课程（0 条），判定数据不可信\n"
                         % ",".join(str(w) for w in weeks))
        return 4

    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("教务 %d 门课 → 第 %s 周 %d 条记录" % (len(courses), ",".join(map(str, weeks)), len(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
