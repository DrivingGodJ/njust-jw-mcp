#!/usr/bin/env bash
# 一键核查课表：抓最新课表 → 与本地「日历」比对 → 输出差异报告
#
# 用法:
#   scripts/check-schedule.sh [日历名]        # 默认「学习」
#   scripts/check-schedule.sh 学习 --weeks 13-14
#
# 依赖:
#   scripts/fetch-schedule-http.py   （免浏览器抓取，读 ~/.config/njust/auth-cache.json）
#   ~/.workbuddy/mcp-servers/local-calendar/cb.sh （读本地日历，走已授权的 CalendarBridge.app）
#
# 退出码: 0 无待修差异 / 1 有差异 / 2 抓取失败

set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/_common.sh"

CAL="${1:-$NJUST_CALENDAR}"
shift || true
WEEKS="all"
while [ $# -gt 0 ]; do
  case "$1" in
    --weeks) WEEKS="$2"; shift 2 ;;
    *) shift ;;
  esac
done

DIR="$NJUST_SCRIPTS_DIR"
CB="$NJUST_CB_SH"
TMP="$(mktemp -d /tmp/njust-check-XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

echo "==> 抓取课表（weeks=${WEEKS}）"
if ! "$DIR/fetch-schedule-http.py" --weeks "$WEEKS" --auto-recapture --out "$TMP/schedule.json" > "$TMP/fetch.log" 2>&1; then
  tail -5 "$TMP/fetch.log" >&2
  echo "抓取失败" >&2
  exit 2
fi
grep -E 'DONE|缓存年龄' "$TMP/fetch.log" | tail -2 | sed 's/^/    /'

echo "==> 读取日历「${CAL}」"
if ! "$CB" events "$(/usr/bin/python3 -c '
import json,sys
print(json.dumps({"start":"2026-08-01","end":"2027-02-28","calendar":sys.argv[1],"limit":2000}, ensure_ascii=False))
' "$CAL")" > "$TMP/cal.json" 2>"$TMP/cal.err"; then
  cat "$TMP/cal.err" >&2
  echo "读取日历失败" >&2
  exit 2
fi

echo "==> 比对"
/usr/bin/python3 - "$TMP/schedule.json" "$TMP/cal.json" "$NJUST_TERM_START" << 'PY'
import json, sys, datetime as dt

PERIODS = {1:("08:00","08:45"),2:("08:50","09:35"),3:("09:40","10:25"),4:("10:40","11:25"),
5:("11:30","12:15"),6:("14:00","14:45"),7:("14:50","15:35"),8:("15:50","16:35"),
9:("16:40","17:25"),10:("17:30","18:15"),11:("19:00","19:45"),12:("19:50","20:35"),
13:("20:40","21:25"),14:("19:00","20:40")}
W1 = dt.date.fromisoformat(sys.argv[3])
TZ = dt.timezone(dt.timedelta(hours=8))
WD = '一二三四五六日'
SKIP = {'晚自习'}

def wd(i): return '周' + WD[dt.date.fromisoformat(i).weekday()]

recs = json.load(open(sys.argv[1]))
api = {}
for r in recs:
    a, b = r['classPeriod'].split('-')
    p1, p2 = int(a), int(b)
    wday = int(r['weekday'])
    # 接口按 classWeek 过滤，每条记录只对应请求的那一周（r['week']）。
    # 千万不要展开 r['classWeek']——那是该门课的完整周次表，
    # 展开会把 12 月的课也算进「13-14 周」的比对窗口。
    wk = int(r['week'])
    d = W1 + dt.timedelta(days=(wk - 1) * 7 + (wday - 1))
    api[(d.isoformat(), PERIODS[p1][0])] = (r['courseName'], PERIODS[p2][1], r['classroom'], wk)

cal = json.load(open(sys.argv[2]))
if cal.get('ok') is False:
    print('日历返回错误:', cal.get('error'))
    sys.exit(2)

mine, manual = {}, {}
for e in cal.get('events') or []:
    s = dt.datetime.fromisoformat(e['start'].replace('Z', '+00:00')).astimezone(TZ)
    en = dt.datetime.fromisoformat(e['end'].replace('Z', '+00:00')).astimezone(TZ)
    k = (s.date().isoformat(), s.strftime('%H:%M'))
    if 'njust-' in e['id']:
        if e['title'] not in SKIP:
            mine[k] = (e['title'], en.strftime('%H:%M'))
    elif e['title'] not in SKIP:
        manual[k] = (e['title'], en.strftime('%H:%M'))

changed, covered, missing, extra = [], [], [], []

# 只比课表覆盖到的日期窗口，否则 --weeks 13-14 会把全学期的日历事件全算成「多出」
if api:
    lo, hi = min(k[0] for k in api), max(k[0] for k in api)
    mine = {k: v for k, v in mine.items() if lo <= k[0] <= hi}
    manual = {k: v for k, v in manual.items() if lo <= k[0] <= hi}

for k, a in sorted(api.items()):
    if k in mine:
        l = mine[k]
        if a[0] != l[0] or a[1] != l[1]:
            changed.append((k, a, l))
        continue
    d0 = dt.date.fromisoformat(k[0])
    hit = [(mk, v) for mk, v in manual.items()
           if abs((dt.date.fromisoformat(mk[0]) - d0).days) <= 1 and v[0][:6] == a[0][:6]]
    (covered if hit else missing).append((k, a, hit))
for k, l in sorted(mine.items()):
    if k not in api:
        extra.append((k, l))

print('课表 %d 条：对齐 %d / 时间不符 %d / 手动补过 %d / 真缺 %d / 日历多出 %d\n'
      % (len(api), len(api) - len(changed) - len(covered) - len(missing),
         len(changed), len(covered), len(missing), len(extra)))

if changed:
    print('【时间不符，需要修正】')
    for k, a, l in changed:
        print('  %s(%s) W%d  %s  课表 %s-%s  /  日历 %s-%s'
              % (k[0], wd(k[0]), a[3], a[0], k[1], a[1], k[1], l[1]))

if missing:
    print('\n【课表有、日历完全没有】')
    for k, a, _ in missing:
        print('  %s(%s) W%d  %s  %s-%s  @%s' % (k[0], wd(k[0]), a[3], a[0], k[1], a[1], a[2]))

if extra:
    print('\n【日历有、课表没有（一般是调课前的旧记录）】')
    for k, l in extra:
        print('  %s(%s)  %s  %s' % (k[0], wd(k[0]), k[1], l[0]))

if covered:
    print('\n【课表有、脚本没写过，但你手动补了】')
    for k, a, hit in covered:
        print('  %s(%s)  %s  %s   ← 手加: %s @%s'
              % (k[0], wd(k[0]), k[1], a[0], hit[0][1][0], hit[0][0]))

sys.exit(1 if (changed or extra) else 0)
PY
