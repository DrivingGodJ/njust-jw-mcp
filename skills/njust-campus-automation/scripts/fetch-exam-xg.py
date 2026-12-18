#!/usr/bin/env python3
"""学工（xg）考试信息纯 HTTP 直取。用法：
  fetch-exam-xg.py                 # 全部考试
  fetch-exam-xg.py --json out.json
模板来自 ~/.config/njust/exam-template.json（capture 自浏览器，含 H-Zove-Token）。
401 时需重新捕获：ego lite 打开 /courseSchedule/exam/list 后重跑捕获流程。
"""
import json, os, re, ssl, sys, urllib.error, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import njust_config as cfg  # noqa: E402

TPL = os.path.expanduser('~/.config/njust/exam-template.json')
SKIP = {'referer', 'sec-ch-ua', 'sec-ch-ua-mobile', 'sec-ch-ua-platform',
        'origin', 'content-length', 'accept-encoding', 'connection'}

MAINT_PAT = cfg.MAINT_PAT


def main(_retried=False):
    out_path = None
    if '--json' in sys.argv:
        out_path = sys.argv[sys.argv.index('--json') + 1]
    if not os.path.exists(TPL):
        print('模板不存在，需先用浏览器捕获一次', file=sys.stderr)
        return 2
    tpl = json.load(open(TPL))
    headers = {k: v for k, v in tpl['headers'].items() if k.lower() not in SKIP}
    body = tpl.get('postData')
    if not body:
        return 3
    req = urllib.request.Request(tpl['url'], data=body.encode(), headers=headers, method='POST')
    try:
        with cfg.no_redirect_opener().open(req, timeout=30) as r:
            raw = r.read().decode('utf-8')
            status = r.status
    except urllib.error.HTTPError as e:
        status = e.code
        raw = e.read().decode('utf-8', 'replace')
    except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError, OSError) as e:
        print('网络层故障: %s' % (getattr(e, 'reason', None) or e), file=sys.stderr)
        return 5
    except Exception as e:
        print('请求失败: %s' % e, file=sys.stderr)
        return 3
    if status in (401, 403) or (status in (301, 302)):
        if '--auto-recapture' in sys.argv and not _retried:
            kind, code, detail = cfg.probe_xg_gateway()
            if kind == 'maintenance':
                print('学工网关维护中，跳过重铸', file=sys.stderr)
                return 4
            if kind == 'network':
                print('学工网关网络故障，跳过重铸', file=sys.stderr)
                return 5
            if cfg.mint_xg_http(copy_default_to=TPL, default_name='exam-template.json') == 0:
                return main(_retried=True)
        print('认证失效（HTTP %d），需重新捕获' % status, file=sys.stderr)
        return 2
    if status >= 500 or status == 429:
        print('服务端不可用（HTTP %d），判定为维护/异常，本次不同步' % status, file=sys.stderr)
        return 4
    try:
        j = json.loads(raw)
    except Exception:
        hit = MAINT_PAT.search(raw)
        if hit:
            print('返回维护页（命中「%s」，%d 字节），判定为维护/异常，本次不同步'
                  % (hit.group(0), len(raw)), file=sys.stderr)
            return 4
        print('返回非 JSON（HTTP %d）' % status, file=sys.stderr)
        return 3
    # JSON 包着维护提示（网关有时会返回 200 + 业务错误码）
    msg = str(j.get('message') or j.get('msg') or '')
    if msg and MAINT_PAT.search(msg):
        print('接口返回维护提示「%s」，本次不同步' % msg[:60], file=sys.stderr)
        return 4
    data = j.get('data') or []
    items = [{
        'course': d.get('examCourseName'),
        'courseNo': d.get('courseNo'),
        'session': d.get('examSessionName'),
        'date': d.get('examDate'),
        'time': d.get('examTime'),
        'room': d.get('examRoomName'),
        'seat': d.get('seatNo'),
        'remark': d.get('examRemark'),
        'term': d.get('schoolYearTerm'),
    } for d in data]
    res = {'source': 'xg', 'kind': 'exams', 'count': len(items), 'items': items}
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if out_path:
        open(out_path, 'w').write(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
