#!/usr/bin/env python3
"""把考试安排同步进本地「学习」日历（iCloud 自动同步到手机）。

数据源优先级：
  1. 教务系统（bkjw，fetch-jw-data.py exams）——考试安排的权威源，纯 HTTP
  2. 学工网关（xg，exam-template.json 缓存）——教务不可用时的回退
写日历：~/Applications/CalendarBridge.app（已授权的 EventKit 桥），不经 AppleScript

幂等策略：
  - 先在目标窗口内读出已有事件；同一开始时刻且标题包含课程名 → 视为同一条，
    只更新「地点 / 备注 / 提醒」，**不改标题**（用户可能手工改过，如加「期中」）。
  - 找不到 → 新建，标题 `<课程名> 考试`。
  - 只碰自己建的：匹配条件必须同时满足「时刻相同 + 标题含课程名」。

用法：
  sync-exams.py --dry-run                 # 只看会做什么
  sync-exams.py                           # 实际执行
  sync-exams.py --calendar 学习 --alarm 60
  sync-exams.py --term 2026-2027-1 --dry-run
  sync-exams.py --include-past --allow-empty-delete
退出码：0 正常 / 2 认证失效 / 3 其他错误 / 4 学校维护（数据不可信，不做任何改动）
"""
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import njust_config as cfg  # noqa: E402

TPL = os.path.expanduser('~/.config/njust/exam-template.json')
EXAM_MAP = os.path.expanduser(
    os.environ.get('NJUST_EXAM_MAP') or '~/.config/njust/exam-event-map.json'
)
CB = cfg.get_cb_sh()
SKIP_HEADERS = {'referer', 'sec-ch-ua', 'sec-ch-ua-mobile', 'sec-ch-ua-platform',
                'origin', 'content-length', 'accept-encoding', 'connection'}

TAG_JW = '南理工教务'
TAG_XG = '南理学工+'
KNOWN_TAGS = (TAG_JW, TAG_XG)

MAINT_PAT = cfg.MAINT_PAT


def arg(name, default=None):
    if name in sys.argv:
        i = sys.argv.index(name)
        if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith('--'):
            return sys.argv[i + 1]
        return True
    return default


def _request():
    tpl = json.load(open(TPL))
    headers = {k: v for k, v in tpl['headers'].items() if k.lower() not in SKIP_HEADERS}
    body = tpl.get('postData') or '{}'
    req = urllib.request.Request(tpl['url'], data=body.encode(), headers=headers, method='POST')
    try:
        with cfg.no_redirect_opener().open(req, timeout=30) as r:
            return r.status, r.read().decode('utf-8')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace')


def fetch_exams(retry=True):
    if not os.path.exists(TPL):
        raise SystemExit('模板不存在：%s（需先用浏览器捕获一次考试接口）' % TPL)
    try:
        status, raw = _request()
    except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError, OSError) as e:
        print('[NET] 网络层故障：%s' % (getattr(e, 'reason', None) or e), file=sys.stderr)
        raise SystemExit(5)
    except Exception as e:
        print('[ERR] 请求失败：%s' % e, file=sys.stderr)
        raise SystemExit(3)
    # 5xx / 429 直接判维护，避免被当成认证失效去重捕（维护期重捕必然失败）
    if status >= 500 or status == 429:
        print('[MAINT] 服务端不可用（HTTP %d），判定为维护/异常，本次不同步' % status,
              file=sys.stderr)
        raise SystemExit(4)
    # 302 = 网关把失效 token 踢到统一错误页，按认证失效处理（先自愈，仍失败才算异常）
    if status in (301, 302, 303, 307, 401, 403):
        if retry and not bool(arg('--no-auto-recapture', False)):
            kind, code, detail = cfg.probe_xg_gateway()
            if kind == 'maintenance':
                print('[MAINT] 学工网关维护中（%s %s），跳过重捕' % (code, detail), file=sys.stderr)
                raise SystemExit(4)
            if kind == 'network':
                print('[NET] 学工网关网络故障（%s），跳过重捕' % detail, file=sys.stderr)
                raise SystemExit(5)
            print('[AUTH] 令牌失效（HTTP %d），尝试纯 HTTP 自愈…' % status, file=sys.stderr)
            mrc = cfg.mint_xg_http(copy_default_to=TPL, default_name='exam-template.json')
            if mrc != 0 and mrc != 4 and not cfg.no_browser():
                cap = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'capture-exam.sh')
                print('[AUTH] 纯 HTTP 失败，回退浏览器捕获…', file=sys.stderr)
                mrc = subprocess.run([cap], capture_output=True, text=True, timeout=180).returncode

            if mrc == 4:
                print('[MAINT] 学工网关/CAS 异常，跳过重捕', file=sys.stderr)
                raise SystemExit(4)

            class p:  # 兼容下方原有的 returncode 判断
                returncode = mrc
                stderr = ''
            if p.returncode == 0:
                try:
                    status, raw = _request()
                except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError, OSError) as e:
                    print('[NET] 网络层故障：%s' % (getattr(e, 'reason', None) or e), file=sys.stderr)
                    raise SystemExit(5)
                except Exception as e:
                    print('[ERR] 请求失败：%s' % e, file=sys.stderr)
                    raise SystemExit(3)
                if status >= 500 or status == 429:
                    print('[MAINT] 服务端不可用（HTTP %d），判定为维护/异常，本次不同步' % status,
                          file=sys.stderr)
                    raise SystemExit(4)
            else:
                print('[AUTH] 自动重捕失败：%s' % (p.stderr or '').strip()[:160], file=sys.stderr)
        if status in (301, 302, 303, 307, 401, 403):
            print('[AUTH] 认证失效（HTTP %d），需重新捕获考试接口' % status, file=sys.stderr)
            raise SystemExit(2)
    try:
        j = json.loads(raw)
    except Exception:
        hit = MAINT_PAT.search(raw)
        if hit:
            print('[MAINT] 返回维护页（命中「%s」，%d 字节），本次不同步'
                  % (hit.group(0), len(raw)), file=sys.stderr)
            raise SystemExit(4)
        print('[ERR] 返回非 JSON（HTTP %d）' % status, file=sys.stderr)
        raise SystemExit(3)
    msg = str(j.get('message') or j.get('msg') or '')
    if msg and MAINT_PAT.search(msg):
        print('[MAINT] 接口返回维护提示「%s」，本次不同步' % msg[:60], file=sys.stderr)
        raise SystemExit(4)
    return (j.get('data') or [])


def parse_window(exam):
    """从 examDate + examTime 推出 (start, end)。"""
    date_s = (exam.get('examDate') or '').strip()
    time_s = (exam.get('examTime') or '').strip()
    m = re.search(r'(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})\s*[~-]\s*(\d{1,2}):(\d{2})', time_s)
    if m:
        d = m.group(1)
        st = datetime.strptime('%s %s:%s' % (d, m.group(2), m.group(3)), '%Y-%m-%d %H:%M')
        en = datetime.strptime('%s %s:%s' % (d, m.group(4), m.group(5)), '%Y-%m-%d %H:%M')
        if en <= st:
            en += timedelta(days=1)
        return st, en
    m = re.search(r'(\d{1,2}):(\d{2})\s*[~-]\s*(\d{1,2}):(\d{2})', time_s)
    if m and date_s:
        st = datetime.strptime('%s %s:%s' % (date_s, m.group(1), m.group(2)), '%Y-%m-%d %H:%M')
        en = datetime.strptime('%s %s:%s' % (date_s, m.group(3), m.group(4)), '%Y-%m-%d %H:%M')
        if en <= st:
            en += timedelta(days=1)
        return st, en
    if date_s:
        st = datetime.strptime(date_s, '%Y-%m-%d').replace(hour=9)
        return st, st + timedelta(hours=2)
    return None, None


def bridge(command, args):
    p = subprocess.run([CB, command, json.dumps(args, ensure_ascii=False)],
                       capture_output=True, text=True, timeout=40)
    if p.returncode != 0:
        raise RuntimeError('CalendarBridge %s 失败：%s' % (command, (p.stderr or '').strip()[:200]))
    return json.loads(p.stdout or '{}')


def iso_to_local(s):
    # "2026-11-18T08:00:00Z" -> 本地时间（naive）
    try:
        return (datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ')
                .replace(tzinfo=timezone.utc)
                .astimezone()
                .replace(tzinfo=None))
    except Exception:
        return None


def is_same_exam(ev, course):
    """同一开始时刻下，判断这条事件是不是这场考试。
    用户手工建的很可能是「高数期中考试」这类简称，不能只靠课程全名匹配。"""
    t = (ev.get('title') or '')
    if course and course in t:
        return True
    # 手工条目通常带「考试 / 考」字样；课程表事件不会
    if '考试' in t or '考' in t:
        return True
    n = (ev.get('notes') or '')
    return any(tag in n for tag in KNOWN_TAGS)


def load_exam_map():
    if not os.path.exists(EXAM_MAP):
        return {}
    try:
        with open(EXAM_MAP, encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_exam_map(m):
    cfg.atomic_write_json(EXAM_MAP, m, mode=0o600, indent=1)


def fetch_exams_jw(term=None):
    """教务系统（bkjw）考试安排——**主源**（调课/考试以教务为准）。
    返回学工字段结构（examCourseName/examDate/examTime/examRoomName/seatNo/
    courseNo/examSessionName），教务不可用时返回 None 由调用方回退学工。
    cookie 失效先 auto-login.py bkjw 纯 HTTP 重建（无需浏览器）再试一次。"""
    here = os.path.dirname(os.path.abspath(__file__))
    script = os.path.join(here, 'fetch-jw-data.py')
    login = os.path.join(here, 'auto-login.py')

    def _run():
        cmd = [sys.executable, script, 'exams']
        if term:
            cmd += ['--semester', term]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        except Exception as e:
            print('[JW] 教务考试抓取异常：%s' % e, file=sys.stderr)
            return 1, '', ''
        return p.returncode, p.stdout, p.stderr

    rc, out, err = _run()
    if rc != 0:
        subprocess.run([sys.executable, login, 'bkjw'], capture_output=True,
                       text=True, timeout=90)
        rc, out, err = _run()
    if rc != 0:
        print('[JW] 教务考试接口不可用（exit %s）：%s'
              % (rc, (err or '').strip().splitlines()[-1][:120] if err else ''),
              file=sys.stderr)
        return None
    try:
        j = json.loads(out)
    except ValueError:
        print('[JW] 教务考试输出非 JSON，回退学工', file=sys.stderr)
        return None
    items = j.get('items') or []
    mapped = []
    for it in items:
        t = (it.get('考试时间') or '').strip()
        mapped.append({
            'examCourseName': (it.get('课程名称') or '').strip(),
            'examDate': t.split(' ')[0] if t else '',
            'examTime': t,
            'examRoomName': (it.get('考场') or '').strip(),
            'seatNo': (it.get('座位号') or '').strip(),
            'courseNo': (it.get('课程编号') or '').strip(),
            'examSessionName': (it.get('考试场次') or '').strip(),
            'source': 'jw',
        })
    return mapped


def main():
    dry = bool(arg('--dry-run', False))
    include_past = bool(arg('--include-past', False))
    allow_empty_delete = bool(arg('--allow-empty-delete', False))
    calendar = arg('--calendar', cfg.get_calendar())
    alarm = int(arg('--alarm', 60))
    term_filter = arg('--term', None)

    # 教务优先（考试安排的权威源）；教务不可用才回退学工。
    # 教务成功但 0 条 = 真的还没发布，不回退（学工旧数据会盖掉口径）。
    term = term_filter if (term_filter and term_filter is not True) else None
    exams = fetch_exams_jw(term)
    if exams is not None:
        print('[JW] 教务考试 %d 条（主源）' % len(exams), file=sys.stderr)
    else:
        print('[JW] 教务考试不可用，回退学工…', file=sys.stderr)
        exams = fetch_exams()
    if term_filter and term_filter is not True:
        # 学工记录带 schoolYearTerm 才过滤（教务记录按 --semester 查过，无该字段）
        if any(e.get('schoolYearTerm') for e in exams):
            exams = [e for e in exams if e.get('schoolYearTerm') == term_filter]

    exam_map = load_exam_map()
    plan = []
    for e in exams:
        st, en = parse_window(e)
        if not st:
            print('[WARN] 跳过无法解析时间的考试：%s %s' % (e.get('examCourseName'), e.get('examDate')), file=sys.stderr)
            continue
        course = (e.get('examCourseName') or '未命名课程').strip()
        src = 'jw' if e.get('source') == 'jw' else 'xg'
        tag = TAG_JW if src == 'jw' else TAG_XG
        plan.append({
            'course': course,
            'start': st,
            'end': en,
            'source': src,
            'location': (e.get('examRoomName') or '').strip(),
            'notes': '\n'.join(x for x in [
                '座位号 %s' % e['seatNo'] if e.get('seatNo') else None,
                '课程编号 %s' % e['courseNo'] if e.get('courseNo') else None,
                '教学班 %s' % e['examSessionName'] if e.get('examSessionName') else None,
                '来源：%s' % tag,
            ] if x),
            'raw': e,
        })

    if not plan and not exam_map:
        print(json.dumps({'result': 'no_exam', 'count': 0, 'deleted': 0}, ensure_ascii=False))
        return 0

    today = datetime.now().date()
    today_dt = datetime.combine(today, datetime.min.time())
    if plan:
        lo = min(today_dt, min(p['start'] for p in plan)) - timedelta(days=2)
        hi = max(max(p['end'] for p in plan), today_dt + timedelta(days=120)) + timedelta(days=3)
    else:
        lo = today_dt - timedelta(days=2)
        hi = today_dt + timedelta(days=120)

    # 读窗口内已有事件（不传 calendar 会读所有，这里限定目标日历）
    try:
        existing = bridge('events', {
            'calendar': calendar,
            'start': lo.strftime('%Y-%m-%d %H:%M'),
            'end': hi.strftime('%Y-%m-%d %H:%M'),
        }).get('events') or []
    except Exception as ex:
        print('[ERR] 读取日历失败：%s' % ex, file=sys.stderr)
        return 3

    existing_norm = []
    for ev in existing:
        st = iso_to_local(ev.get('start') or '')
        if st:
            existing_norm.append((st.replace(second=0, microsecond=0), ev))

    actions = []
    matched_ids = set()
    for p in plan:
        key = p['start'].replace(second=0, microsecond=0)
        hit = None
        for st, ev in existing_norm:
            eid = ev.get('id')
            if eid and eid in matched_ids:
                continue
            if abs((st - key).total_seconds()) <= 120 and is_same_exam(ev, p['course']):
                hit = ev
                break
        if hit:
            eid = hit.get('id')
            if eid:
                matched_ids.add(eid)
                if not dry:
                    exam_map[eid] = {
                        'course': p['course'],
                        'title': hit.get('title') or (p['course'] + ' 考试'),
                        'start': p['start'].strftime('%Y-%m-%d %H:%M'),
                        'source': p['source'],
                    }
            need = ((hit.get('location') or '') != p['location']
                    or (hit.get('notes') or '') != p['notes'])
            actions.append({'action': 'update' if need else 'skip', 'course': p['course'],
                            'id': eid, 'title': hit.get('title'),
                            'start': p['start'].strftime('%Y-%m-%d %H:%M')})
            if need and not dry:
                bridge('update', {'id': eid, 'location': p['location'],
                                  'notes': p['notes'], 'alarmMinutesBefore': alarm})
        else:
            title = p['course'] + ' 考试'
            act = {'action': 'create', 'course': p['course'],
                   'title': title,
                   'start': p['start'].strftime('%Y-%m-%d %H:%M'),
                   'end': p['end'].strftime('%Y-%m-%d %H:%M'),
                   'location': p['location']}
            if not dry:
                r = bridge('create', {
                    'calendar': calendar,
                    'title': title,
                    'start': p['start'].strftime('%Y-%m-%d %H:%M'),
                    'end': p['end'].strftime('%Y-%m-%d %H:%M'),
                    'location': p['location'],
                    'notes': p['notes'],
                    'alarmMinutesBefore': alarm,
                })
                new_id = (r.get('event') or {}).get('id') or r.get('id')
                if new_id:
                    act['id'] = new_id
                    matched_ids.add(new_id)
                    exam_map[new_id] = {
                        'course': p['course'],
                        'title': title,
                        'start': p['start'].strftime('%Y-%m-%d %H:%M'),
                        'source': p['source'],
                    }
            actions.append(act)

    # Reconcile: 删除窗口内由本脚本管理、已不在本轮考试计划里的事件（改期/取消）
    candidates = []
    for st, ev in existing_norm:
        eid = ev.get('id')
        if not eid or eid in matched_ids:
            continue
        if not (lo <= st <= hi):
            continue
        notes = ev.get('notes') or ''
        is_managed = (eid in exam_map) or any(('来源：%s' % t) in notes for t in KNOWN_TAGS)
        if not is_managed:
            continue
        if (not include_past) and st.date() < today:
            continue
        candidates.append((st, ev))

    if len(plan) == 0 and len(candidates) >= 3 and not allow_empty_delete:
        print('[WARN] 考试列表为空但待删除 %d 条已管理事件（>= 3），疑为数据源异常，跳过批量删除'
              % len(candidates), file=sys.stderr)
        candidates = []

    for st, ev in candidates:
        eid = ev['id']
        meta = exam_map.get(eid) if isinstance(exam_map.get(eid), dict) else {}
        actions.append({
            'action': 'delete',
            'course': meta.get('course') or (ev.get('title') or ''),
            'id': eid,
            'title': ev.get('title') or '',
            'start': st.strftime('%Y-%m-%d %H:%M'),
        })
        if not dry:
            bridge('delete', {'id': eid})
            exam_map.pop(eid, None)

    if not dry:
        save_exam_map(exam_map)

    deleted_count = sum(1 for a in actions if a['action'] == 'delete')
    if len(plan) == 0 and deleted_count == 0:
        print(json.dumps({'result': 'no_exam', 'count': 0, 'deleted': 0}, ensure_ascii=False))
        return 0

    summary = {
        'result': 'dry-run' if dry else 'done',
        'count': len(plan),
        'existingInWindow': len(existing_norm),
        'created': sum(1 for a in actions if a['action'] == 'create'),
        'updated': sum(1 for a in actions if a['action'] == 'update'),
        'skipped': sum(1 for a in actions if a['action'] == 'skip'),
        'deleted': deleted_count,
        'calendar': calendar,
        'actions': actions,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
