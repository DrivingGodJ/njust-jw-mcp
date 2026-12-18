#!/bin/zsh
# [DEPRECATED] 课表与考试已改为教务（bkjw）为主源，extra_courses.json 仅在回退学工/浏览器时使用，
# 本脚本依赖浏览器且不再被主流程需要；保留仅供历史回溯，不建议再运行。
#
# 重新生成 data/extra_courses.json —— 即「教务系统里有、学工系统里没有」的课程。
#
# 为什么需要：日历主数据来自「南理学工+」的课表接口，但体育、通用英语、
# 国防特色通识教育、大学生心理健康教育指导这类课在学工接口里查不到，
# 只存在于教务系统（bkjw）。这些课被单独存成 extra_courses.json，
# 同步时用 --extra 带上，日常同步才不会把它们当成多余事件删掉。
#
# 教务系统调课（改周次/换教室）后跑一次本脚本即可刷新。
#
# 用法:
#   scripts/refresh-extra-courses.sh
#
# 环境变量:
#   NJUST_SYNC_SPACE   学工课表任务空间（默认「南理工课表同步」）
#   NJUST_JW_SPACE     教务系统任务空间（默认「南理工教务读课表」）
#   NJUST_PYTHON       指定 python3
#
# 退出码: 0 成功 / 2 需要人工登录 / 3 其他失败

set -u

source "$(cd "$(dirname "$0")" && pwd)/_common.sh"

SG_SPACE="$NJUST_EGO_SPACE"
JW_SPACE="$NJUST_JW_SPACE"
TMP="$(mktemp -d /tmp/njust-refresh-XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

SG_JSON="$TMP/sg.json"
JW_JSON="$TMP/jw.json"
OUT="$NJUST_DATA_DIR/extra_courses.json"

echo "① 打开「南理学工+」课表页…"
r1="$("$SKILL_DIR/scripts/open-campus-app.sh" "$SG_SPACE" '南理学工+' \
      'https://xg.njust.edu.cn/courseSchedule/course/list' 2>&1)"
if ! printf '%s' "$r1" | grep -q '"status":"ok"'; then
  printf '%s\n' "$r1" | grep -q 'needs_user_login' && { echo "RESULT=need_login 校园门户需要人工登录"; exit 2; }
  echo "RESULT=error 打开学工课表页失败："; printf '%s\n' "$r1" | tail -3; exit 3
fi

echo "② 抓取学工全学期课表（1-21 周）…"
"$SKILL_DIR/scripts/fetch-schedule.sh" "$SG_SPACE" "$SG_JSON" '1-21' >/dev/null || {
  echo "RESULT=error 抓取学工课表失败"; exit 3; }

echo "③ 打开「教务系统（师生端）」课表页…"
r2="$("$SKILL_DIR/scripts/open-campus-app.sh" "$JW_SPACE" '教务系统（师生端）' \
      'http://bkjw.njust.edu.cn/njlgdx/xskb/xskb_list.do?Ves632DSdyV=NEW_XSD_PYGL' 2>&1)"
if ! printf '%s' "$r2" | grep -q '"status":"ok"'; then
  printf '%s\n' "$r2" | grep -q 'needs_user_login' && { echo "RESULT=need_login 校园门户需要人工登录"; exit 2; }
  echo "RESULT=error 打开教务系统失败："; printf '%s\n' "$r2" | tail -3; exit 3
fi

echo "④ 抓取教务课表（含教师/教室）…"
"$SKILL_DIR/scripts/fetch-schedule-jw.sh" "$JW_SPACE" "$JW_JSON" >/dev/null || {
  echo "RESULT=error 抓取教务课表失败"; exit 3; }

echo "⑤ 比对，生成 extra_courses.json…"
"$PY" - "$SG_JSON" "$JW_JSON" "$OUT" "$NJUST_SCRIPTS_DIR" <<'PYEOF'
# -*- coding: utf-8 -*-
import json, re, sys, collections
sys.path.insert(0, sys.argv[4])
import njust_config as cfg

sg_path, jw_path, out_path = sys.argv[1], sys.argv[2], sys.argv[3]

DAJIE = {'第一大节': (1, 3), '第二大节': (4, 5), '第三大节': (6, 7),
         '第四大节': (8, 10), '第五大节': (11, 13), '中午': (14, 14)}

def expand(s):
    out = set()
    for p in s.split(','):
        p = p.strip()
        if '-' in p:
            a, b = p.split('-'); out.update(range(int(a), int(b) + 1))
        elif p.isdigit():
            out.add(int(p))
    return out

def to_ranges(ps):
    ps = sorted(ps); out = []; s = e = ps[0]
    for x in ps[1:]:
        if x == e + 1: e = x
        else: out.append((s, e)); s = e = x
    out.append((s, e)); return out

rows = json.load(open(jw_path, encoding='utf-8'))
recs = collections.defaultdict(lambda: collections.defaultdict(set))
for row in rows:
    if row.get('label') not in DAJIE: continue
    p1, p2 = DAJIE[row['label']]
    for wd, entries in enumerate(row.get('days', []), start=1):
        for e in entries:
            m = re.match(r'([\d,\-]+)\(周\)', e.get('weeks') or '')
            if not m: continue
            key = (e['name'], wd, e.get('group', ''), e.get('teacher', ''), e.get('room', ''))
            for wk in expand(m.group(1)):
                recs[key][wk].update(range(p1, p2 + 1))

jw = []
for (name, wd, grp, tch, room), wkmap in recs.items():
    for wk, ps in wkmap.items():
        for a, b in to_ranges(ps):
            jw.append({'courseName': name, 'weekday': wd,
                       'classPeriod': '%02d-%02d' % (a, b), 'week': wk,
                       'teacherName': tch, 'classroom': room, 'group': grp})

sg = json.load(open(sg_path, encoding='utf-8'))
have = {(e['courseName'], int(e['weekday']), int(e['week'])) for e in sg}

extra = [e for e in jw if (e['courseName'], e['weekday'], e['week']) not in have]
extra.sort(key=lambda e: (e['weekday'], e['courseName'], e['week']))

cfg.atomic_write_json(out_path, extra, mode=0o644, indent=1)

print("学工 %d 条 / 教务 %d 条 / 教务独有 %d 条" % (len(sg), len(jw), len(extra)))
agg = collections.defaultdict(set)
for e in extra:
    agg[(e['courseName'], e['weekday'], e['classPeriod'])].add(e['week'])
for (n, w, c), ws in sorted(agg.items(), key=lambda x: (x[0][1], x[0][2])):
    print("  %-22s 周%d 节%s  周次=%s" % (n, w, c, sorted(ws)))
PYEOF

rc=$?
if [ $rc -ne 0 ]; then
  echo "RESULT=error 解析/比对失败（退出码 ${rc}）"
  exit 3
fi
echo "RESULT=ok 已更新 $OUT"
echo
echo "提示：新补充的课需要用下面这条写进日历（已在日历里的会跳过，不会重复）："
EXC=""
[ -f "$NJUST_DATA_DIR/exclusions.json" ] && EXC=" --exclude \"$NJUST_DATA_DIR/exclusions.json\""
echo "  $PY \"$SKILL_DIR/scripts/njust_schedule_to_ics.py\" --json \"$OUT\" --all --upload --out /tmp/njust-extra-ics$EXC"
