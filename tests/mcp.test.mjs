// MCP 服务器协议与行为测试（node:test，零依赖，不访问网络）。
// 脚本目录一律用临时 mock（NJUST_JW_SCRIPTS），HOME 也指向临时目录，所以结果是确定的。
import test, { before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import readline from 'node:readline';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SERVER = path.join(ROOT, 'mcp', 'index.mjs');
const SHIM = path.join(ROOT, 'index.mjs');

const EXPECTED_TOOLS = [
  'jw_schedule', 'jw_grades', 'jw_exams', 'jw_profile', 'jw_modules', 'jw_plan', 'jw_classrooms',
  'jw_xk_rounds', 'jw_xk_courses', 'jw_xk_enroll', 'jw_xk_drop', 'jw_course_search', 'jw_page',
  'jw_refresh_login', 'jw_clubs', 'jw_activities', 'jw_volunteer_hours', 'jw_zhtw_capture', 'jw_open_app',
  'jw_repair_sso', 'jw_status',
];

let sandbox; // 临时根目录
let mockScripts; // 假的脚本目录
let fakeHome;
let tmpDir; // 服务器的 TMPDIR，用于检查临时文件泄漏

function write(file, content, mode = 0o755) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, content, { mode });
}

before(() => {
  sandbox = fs.mkdtempSync(path.join(os.tmpdir(), 'njust-mcp-test-'));
  mockScripts = path.join(sandbox, 'scripts');
  fakeHome = path.join(sandbox, 'home');
  tmpDir = path.join(sandbox, 'tmp');
  fs.mkdirSync(fakeHome, { recursive: true });
  fs.mkdirSync(tmpDir, { recursive: true });

  // 锚文件（resolveScriptsDir 靠它认目录）
  write(path.join(mockScripts, 'auto-login.py'), 'exit ${MOCK_LOGIN_EXIT:-0}\n');
  // 测试里 NJUST_PYTHON=/bin/sh，所以 *.py 实际是 sh 脚本，不依赖 python
  write(
    path.join(mockScripts, 'fetch-jw-data.py'),
    `out=""; prev=""
for a in "$@"; do [ "$prev" = "--out" ] && out="$a"; prev="$a"; done
case "\${MOCK_MODE:-ok}" in
  ok) printf '{"count":1,"columns":["开课学期"],"items":[{"开课学期":"2027-2028-1"}],"fetchedAt":"t","args":"%s"}' "$*" > "$out" ;;
  badjson) printf 'not json{' > "$out" ;;
  exit2) echo "cookie 已失效" >&2; exit 2 ;;
  exit4) echo "教务 HTTP 503（疑似维护/过载）" >&2; exit 4 ;;
  exit5) echo "连接被重置" >&2; exit 5 ;;
  nocred) echo "没有 /x/.config/njust/credential.json（需要 studentNo / password）" >&2; exit 1 ;;
esac
`,
  );
  write(
    path.join(mockScripts, 'open-campus-app.sh'),
    `#!/bin/zsh
printf '{"status":"ok","taskSpace":"%s","page":"%s","screenshot":"%s","argc":%d}\\n' "$1" "$3" "$4" "$#"
`,
  );
  write(path.join(mockScripts, 'doctor.sh'), `#!/bin/zsh\necho '{"ok":true,"checks":3}'\n`);
});

after(() => {
  fs.rmSync(sandbox, { recursive: true, force: true });
});

class Client {
  constructor(env = {}, entry = SERVER) {
    this.nextId = 1;
    this.pending = new Map();
    this.exited = new Promise((resolve) => {
      this.proc = spawn(process.execPath, [entry], {
        env: {
          ...process.env,
          HOME: fakeHome,
          TMPDIR: tmpDir,
          NJUST_JW_SCRIPTS: mockScripts,
          NJUST_PYTHON: '/bin/sh',
          ...env,
        },
        stdio: ['pipe', 'pipe', 'pipe'],
      });
      this.proc.on('exit', (code, signal) => resolve({ code, signal }));
    });
    this.stderr = '';
    this.proc.stderr.on('data', (d) => { this.stderr += d; });
    readline.createInterface({ input: this.proc.stdout }).on('line', (line) => {
      const msg = JSON.parse(line);
      const key = String(msg.id);
      const p = this.pending.get(key);
      if (p) { this.pending.delete(key); p(msg); }
    });
  }

  raw(line, id) {
    return new Promise((resolve) => {
      this.pending.set(String(id), resolve);
      this.proc.stdin.write(line + '\n');
    });
  }

  request(method, params) {
    const id = this.nextId++;
    return this.raw(JSON.stringify({ jsonrpc: '2.0', id, method, params }), id);
  }

  async call(name, args) {
    const r = await this.request('tools/call', { name, arguments: args });
    return r;
  }

  async close() {
    this.proc.stdin.end();
    return this.exited;
  }
}

const textOf = (resp) => resp.result.content[0].text;
const errOf = (resp) => JSON.parse(textOf(resp)).error;

test('initialize 返回版本、能力与 skill 说明', async () => {
  const c = new Client();
  try {
    const r = await c.request('initialize', { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 't', version: '0' } });
    const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, 'mcp', 'package.json'), 'utf8'));
    assert.equal(r.result.serverInfo.name, 'njust-jw');
    assert.equal(r.result.serverInfo.version, pkg.version);
    assert.equal(pkg.version, '2.2.0');
    assert.equal(r.result.protocolVersion, '2025-06-18');
    assert.ok(r.result.capabilities.tools);
    assert.match(r.result.instructions, /njust-campus-automation/);
    assert.match(r.result.instructions, /jw_status/);
    // 不认识的协议版本：回退到服务器最新
    const r2 = await c.request('initialize', { protocolVersion: '1999-01-01' });
    assert.equal(r2.result.protocolVersion, '2025-06-18');
  } finally { await c.close(); }
});

test('根 package.json 与 mcp/package.json 版本一致，shim 指向 mcp/', () => {
  const root = JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8'));
  const mcp = JSON.parse(fs.readFileSync(path.join(ROOT, 'mcp', 'package.json'), 'utf8'));
  assert.equal(root.version, mcp.version);
  assert.equal(root.bin['njust-jw-mcp'], './mcp/index.mjs');
  assert.equal(root.main, './mcp/index.mjs');
  assert.match(fs.readFileSync(SHIM, 'utf8'), /import '\.\/mcp\/index\.mjs';/);
});

test('ping 与 notifications 不报错', async () => {
  const c = new Client();
  try {
    c.proc.stdin.write(JSON.stringify({ jsonrpc: '2.0', method: 'notifications/initialized' }) + '\n');
    const r = await c.request('ping');
    assert.deepEqual(r.result, {});
  } finally { await c.close(); }
});

test('tools/list：21 个工具、annotations 与 schema 完整', async () => {
  const c = new Client();
  try {
    const { result } = await c.request('tools/list');
    const names = result.tools.map((t) => t.name);
    assert.deepEqual([...names].sort(), [...EXPECTED_TOOLS].sort());
    assert.equal(names.length, 21);
    for (const t of result.tools) {
      assert.equal(typeof t.description, 'string', t.name);
      assert.equal(t.inputSchema.type, 'object', t.name);
      assert.equal(t.inputSchema.additionalProperties, false, t.name);
      const a = t.annotations;
      for (const k of ['readOnlyHint', 'destructiveHint', 'idempotentHint', 'openWorldHint']) {
        assert.equal(typeof a[k], 'boolean', `${t.name}.${k}`);
      }
    }
    const by = Object.fromEntries(result.tools.map((t) => [t.name, t]));
    // 查询类只读；交互/重建/写操作非只读；jw_status 只读
    for (const n of ['jw_schedule', 'jw_grades', 'jw_exams', 'jw_profile', 'jw_modules', 'jw_plan', 'jw_classrooms', 'jw_xk_rounds', 'jw_xk_courses', 'jw_course_search', 'jw_clubs', 'jw_activities', 'jw_volunteer_hours', 'jw_status']) {
      assert.equal(by[n].annotations.readOnlyHint, true, n);
    }
    for (const n of ['jw_refresh_login', 'jw_zhtw_capture', 'jw_open_app', 'jw_repair_sso', 'jw_page', 'jw_xk_enroll', 'jw_xk_drop']) {
      assert.equal(by[n].annotations.readOnlyHint, false, n);
    }
    assert.equal(by.jw_xk_enroll.annotations.destructiveHint, false);
    assert.equal(by.jw_xk_drop.annotations.destructiveHint, true);
    assert.deepEqual(by.jw_classrooms.inputSchema.required, ['week']);
    assert.deepEqual(by.jw_classrooms.inputSchema.properties.slot.enum, ['010203', '0405', '0607', '080910', '111213']);
    assert.deepEqual(by.jw_page.inputSchema.required, ['path']);
    assert.deepEqual(by.jw_activities.inputSchema.properties.status.enum, ['yrz', 'zmz', 'jxz', 'yjs', 'all']);
    // 定时同步不能被包成 tool
    assert.ok(!names.some((n) => /sync|calendar|launchd|grades_sync/.test(n)));
  } finally { await c.close(); }
});

test('畸形 JSON 行 → -32700（id 为 null），随后仍可正常服务', async () => {
  const c = new Client();
  try {
    const r = await c.raw('{this is not json', null);
    assert.equal(r.error.code, -32700);
    assert.equal(r.id, null);
    const ok = await c.request('ping');
    assert.deepEqual(ok.result, {});
  } finally { await c.close(); }
});

test('未知方法 → -32601；非法请求 → -32600', async () => {
  const c = new Client();
  try {
    const r = await c.request('no/such/method');
    assert.equal(r.error.code, -32601);
    const bad = await c.raw(JSON.stringify([1, 2]), null);
    assert.equal(bad.error.code, -32600);
  } finally { await c.close(); }
});

test('未知工具 → -32602', async () => {
  const c = new Client();
  try {
    const r = await c.call('jw_nope', {});
    assert.equal(r.error.code, -32602);
    assert.match(r.error.message, /jw_nope/);
  } finally { await c.close(); }
});

test('入参校验：jw_page path', async () => {
  const c = new Client();
  try {
    for (const bad of ['/etc/passwd', '/njlgdx/../secret', '/njlgdx/a b', '/njlgdx/a\tb', '/njlgdx/a\nb', 'njlgdx/x', '/njlgdx/%2e%2e/x', '/njlgdx//x']) {
      const r = await c.call('jw_page', { path: bad });
      assert.equal(r.result.isError, true, JSON.stringify(bad));
      assert.equal(errOf(r).kind, 'invalid_argument', JSON.stringify(bad));
    }
    const miss = await c.call('jw_page', {});
    assert.equal(errOf(miss).kind, 'invalid_argument');
    const ok = await c.call('jw_page', { path: '/njlgdx/pyfa/zxjh_query_find' });
    // 校验通过后才会进脚本（mock 脚本能跑通，没有 title 也无所谓）
    assert.equal(ok.result.isError, false);
  } finally { await c.close(); }
});

test('入参校验：jw_classrooms / jw_schedule / jw_activities', async () => {
  const c = new Client();
  try {
    const cases = [
      ['jw_classrooms', { week: 13, slot: '0102' }],
      ['jw_classrooms', { week: 13, weekday: 0 }],
      ['jw_classrooms', { week: 13, weekday: 8 }],
      ['jw_classrooms', { week: 0 }],
      ['jw_classrooms', { week: 31 }],
      ['jw_classrooms', { week: 1.5 }],
      ['jw_classrooms', { week: '13' }],
      ['jw_classrooms', {}],
      ['jw_classrooms', { week: 3, campus: 'xx' }],
      ['jw_schedule', { weeks: [0] }],
      ['jw_schedule', { weeks: [31] }],
      ['jw_schedule', { weeks: [1.2] }],
      ['jw_schedule', { weeks: 'all' }],
      ['jw_schedule', { format: 'xml' }],
      ['jw_activities', { status: 'bogus' }],
      ['jw_grades', { semester: '2027' }],
      ['jw_grades', { whatever: 1 }],
    ];
    for (const [name, args] of cases) {
      const r = await c.call(name, args);
      assert.equal(r.result.isError, true, `${name} ${JSON.stringify(args)}`);
      assert.equal(errOf(r).kind, 'invalid_argument', `${name} ${JSON.stringify(args)}`);
    }
    // 合法边界值能放行到脚本
    const edge = await c.call('jw_classrooms', { week: 30, weekday: 7, slot: '111213' });
    assert.equal(edge.result.isError, false);
    const argv = JSON.parse(textOf(edge));
    assert.ok(argv.count >= 0);
  } finally { await c.close(); }
});

test('jw_grades 把参数原样传给脚本', async () => {
  const c = new Client();
  try {
    const r = await c.call('jw_grades', { semester: '2027-2028-1', course: '高数' });
    assert.equal(r.result.isError, false);
    const p = JSON.parse(textOf(r));
    assert.equal(p.count, 1);
    assert.deepEqual(p.semesters, ['2027-2028-1']);
  } finally { await c.close(); }
});

test('退出码分类：2 认证 / 4 维护 / 5 网络 / 缺凭据', async () => {
  const run = async (mode) => {
    const c = new Client({ MOCK_MODE: mode });
    try { return errOf(await c.call('jw_exams', {})); } finally { await c.close(); }
  };
  const a = await run('exit2');
  assert.equal(a.kind, 'auth_failed');
  assert.equal(a.exitCode, 2);
  assert.equal(a.retryable, true);
  assert.match(a.hint, /jw_refresh_login/);

  const m = await run('exit4');
  assert.equal(m.kind, 'maintenance');
  assert.equal(m.exitCode, 4);
  assert.equal(m.retryable, false);
  assert.match(m.hint, /不要重试/);

  const n = await run('exit5');
  assert.equal(n.kind, 'network_error');
  assert.equal(n.retryable, true);

  const cr = await run('nocred');
  assert.equal(cr.kind, 'missing_credential');
  assert.match(cr.hint, /setup\.sh/);
});

test('临时文件不泄漏：脚本失败或输出非法 JSON 时也清理', async () => {
  for (const mode of ['badjson', 'exit2', 'ok']) {
    const c = new Client({ MOCK_MODE: mode });
    try {
      const r = await c.call('jw_profile', {});
      if (mode === 'badjson') assert.equal(errOf(r).kind, 'bad_output');
    } finally { await c.close(); }
  }
  assert.deepEqual(fs.readdirSync(tmpDir), []);
});

test('脚本缺失 → scripts_not_found 结构化错误', async () => {
  const partial = fs.mkdtempSync(path.join(sandbox, 'partial-'));
  write(path.join(partial, 'auto-login.py'), 'exit 0\n'); // 只有锚文件，缺 fetch-jw-data.py
  const c = new Client({ NJUST_JW_SCRIPTS: partial });
  try {
    const e = errOf(await c.call('jw_exams', {}));
    assert.equal(e.kind, 'scripts_not_found');
    assert.match(e.message, /fetch-jw-data\.py/);
    assert.match(e.hint, /NJUST_JW_SCRIPTS/);
  } finally { await c.close(); }
});

test('部署副本场景：mcp/index.mjs 复制到别处，靠旁边的 scripts 软链接找到脚本', async () => {
  const deploy = fs.mkdtempSync(path.join(sandbox, 'deploy-'));
  fs.copyFileSync(SERVER, path.join(deploy, 'index.mjs'));
  fs.symlinkSync(mockScripts, path.join(deploy, 'scripts'));
  const c = new Client({ NJUST_JW_SCRIPTS: '' }, path.join(deploy, 'index.mjs'));
  try {
    const s = JSON.parse(textOf(await c.call('jw_status', {})));
    assert.equal(s.scripts.ok, true);
    assert.equal(s.scripts.source, 'sibling:scripts');
    assert.equal(s.server.version, '2.2.0'); // 旁边没有 package.json 时用兜底版本
  } finally { await c.close(); }
});

test('jw_open_app 参数顺序：只给 screenshot 时 deeplink 用空串占位', async () => {
  const c = new Client();
  try {
    const only = JSON.parse(textOf(await c.call('jw_open_app', { screenshot: '/tmp/x.png' })));
    assert.equal(only.ok, true);
    assert.equal(only.page, '', 'deeplink 位置应为空串');
    assert.equal(only.screenshot, '/tmp/x.png', 'screenshot 必须落在 argv[4]');

    const both = JSON.parse(textOf(await c.call('jw_open_app', { deeplink: 'https://bkjw.njust.edu.cn/x', screenshot: '/tmp/y.png', space: 'S', app: 'A' })));
    assert.equal(both.space, 'S');
    assert.equal(both.page, 'https://bkjw.njust.edu.cn/x');
    assert.equal(both.screenshot, '/tmp/y.png');

    const none = JSON.parse(textOf(await c.call('jw_open_app', {})));
    assert.equal(none.status, 'ok');
    assert.equal(JSON.parse(none.output).argc, 2, '不带 deeplink/screenshot 时只传 2 个位置参数');
  } finally { await c.close(); }
});

test('jw_open_app 入参校验：screenshot 必须绝对路径，deeplink 必须 http(s)', async () => {
  const c = new Client();
  try {
    assert.equal(errOf(await c.call('jw_open_app', { screenshot: 'rel/x.png' })).kind, 'invalid_argument');
    assert.equal(errOf(await c.call('jw_open_app', { deeplink: 'file:///etc/passwd' })).kind, 'invalid_argument');
  } finally { await c.close(); }
});

test('jw_status：只读自检，不泄漏密钥内容，识别权限与最近 RESULT', async () => {
  const cfg = path.join(fakeHome, '.config', 'njust');
  write(path.join(cfg, 'credential.json'), '{"studentNo":"000","password":"SUPERSECRET-PW"}', 0o644);
  write(path.join(cfg, 'jw-cookie.json'), '{"cookies":[{"value":"SECRET-COOKIE"}]}', 0o600);
  const logs = path.join(fakeHome, 'Library', 'Logs', 'njust-schedule-sync');
  write(path.join(logs, 'sync-2026-12-09.log'), '[t] RESULT=updated\n', 0o644);
  write(path.join(logs, 'sync-2026-12-10.log'), '[t] 获取: 浏览器\n[2026-12-10 12:00:01] RESULT=maintenance\n', 0o644);
  write(path.join(logs, 'grades-2026-12-10.log'), '[t] RESULT=nochange\n', 0o644);

  const c = new Client();
  try {
    const r = await c.call('jw_status', {});
    assert.equal(r.result.isError, false);
    const text = textOf(r);
    assert.ok(!text.includes('SUPERSECRET'));
    assert.ok(!text.includes('SECRET-COOKIE'));
    const s = JSON.parse(text);
    assert.equal(s.server.version, '2.2.0');
    assert.equal(s.scripts.dir, mockScripts);
    assert.equal(s.scripts.ok, true);
    assert.equal(s.python.path, '/bin/sh');
    const by = Object.fromEntries(s.files.map((f) => [f.name, f]));
    assert.equal(by['credential.json'].exists, true);
    assert.equal(by['credential.json'].mode, '0644');
    assert.equal(by['credential.json'].permsOk, false);
    assert.equal(by['jw-cookie.json'].mode, '0600');
    assert.equal(by['jw-cookie.json'].permsOk, true);
    assert.equal(by['zhtw-menu.json'].exists, false);
    assert.ok(s.issues.includes('permissions:credential.json'));
    assert.equal(s.ok, false);
    assert.equal(s.logs.sync.file, 'sync-2026-12-10.log');
    assert.equal(s.logs.sync.result, 'maintenance');
    assert.equal(s.logs.sync.browserFallback, true);
    assert.equal(s.logs.grades.result, 'nochange');
    assert.equal(s.probe, undefined, '默认不探测');
    assert.ok(s.hints.some((h) => /zhtw-menu\.json/.test(h)));

    // probe=true 才跑 doctor.sh --json
    const p = JSON.parse(textOf(await c.call('jw_status', { probe: true })));
    assert.equal(p.probe.ran, true);
    assert.deepEqual(p.probe.report, { ok: true, checks: 3 });

    assert.equal(errOf(await c.call('jw_status', { probe: 'yes' })).kind, 'invalid_argument');
  } finally { await c.close(); }
});

test('jw_status：grades-snapshot.json 权限检查与 grades-*.log 结束退出码兜底解析', async () => {
  const customHome = fs.mkdtempSync(path.join(sandbox, 'home-r7-'));
  const cfg = path.join(customHome, '.config', 'njust');
  write(path.join(cfg, 'credential.json'), '{"studentNo":"000","password":"x"}', 0o600);
  write(path.join(cfg, 'jw-cookie.json'), '{"cookies":[]}', 0o600);
  write(path.join(cfg, 'grades-snapshot.json'), '{"2026-2027-1|高数":"95"}', 0o644);
  const logs = path.join(customHome, 'Library', 'Logs', 'njust-schedule-sync');
  write(path.join(logs, 'grades-2026-12-11.log'), '[t] 无新成绩\n=== 结束（退出码 0） ===\n', 0o644);

  const c1 = new Client({ HOME: customHome });
  try {
    const s1 = JSON.parse(textOf(await c1.call('jw_status', {})));
    const snap1 = s1.files.find((f) => f.name === 'grades-snapshot.json');
    assert.equal(snap1.exists, true);
    assert.equal(snap1.mode, '0644');
    assert.equal(snap1.permsOk, false);
    assert.ok(s1.issues.includes('permissions:grades-snapshot.json'));
    assert.equal(s1.ok, false);
    assert.equal(s1.logs.grades.file, 'grades-2026-12-11.log');
    assert.equal(s1.logs.grades.result, 'ok');
    assert.match(s1.logs.grades.resultLine, /退出码 0/);
  } finally { await c1.close(); }

  fs.chmodSync(path.join(cfg, 'grades-snapshot.json'), 0o600);
  write(path.join(logs, 'grades-2026-12-12.log'), '[t] 失败\n=== 结束（退出码 3） ===\n', 0o644);

  const c2 = new Client({ HOME: customHome });
  try {
    const s2 = JSON.parse(textOf(await c2.call('jw_status', {})));
    const snap2 = s2.files.find((f) => f.name === 'grades-snapshot.json');
    assert.equal(snap2.mode, '0600');
    assert.equal(snap2.permsOk, true);
    assert.ok(!s2.issues.includes('permissions:grades-snapshot.json'));
    assert.equal(s2.logs.grades.file, 'grades-2026-12-12.log');
    assert.equal(s2.logs.grades.result, 'error');
    assert.ok(s2.issues.includes('grades_result:error'));
  } finally { await c2.close(); }
});

test('resolveScriptsDir：从 mcp/ 与根 index.mjs 垫片启动都能找到脚本目录', async () => {
  // 不设环境变量，让它在仓库里自己找。仓库脚本若尚未就位（并行重构中），ok 可能为 false，此时只验证结构。
  for (const entry of [SERVER, SHIM]) {
    const c = new Client({ NJUST_JW_SCRIPTS: '' }, entry);
    try {
      const s = JSON.parse(textOf(await c.call('jw_status', {})));
      const anchored = fs.existsSync(path.join(ROOT, 'skills', 'njust-campus-automation', 'scripts', 'auto-login.py'))
        || fs.existsSync(path.join(ROOT, 'scripts', 'auto-login.py'));
      assert.equal(s.scripts.ok, anchored, entry);
      if (anchored) assert.ok(fs.existsSync(path.join(s.scripts.dir, 'auto-login.py')));
    } finally { await c.close(); }
  }
});

test('SIGTERM 干净退出', async () => {
  const c = new Client();
  await c.request('ping');
  c.proc.kill('SIGTERM');
  const { code, signal } = await c.exited;
  assert.ok(code === 0 || signal === null, `code=${code} signal=${signal}`);
  assert.equal(code, 0);
});

// ───────── 纯 HTTP 优先（不依赖浏览器）─────────
function makeHttpFirstScripts(tag) {
  const dir = fs.mkdtempSync(path.join(sandbox, `${tag}-`));
  const marker = path.join(dir, 'browser-called');
  write(path.join(dir, 'auto-login.py'), 'exit ${MOCK_LOGIN_EXIT:-0}\n');
  write(path.join(dir, 'njust_config.py'), 'exit ${MOCK_PROBE_EXIT:-0}\n');
  write(path.join(dir, 'mint-xg-token.py'), 'echo \'{"ok": true}\'; exit ${MOCK_MINT_EXIT:-0}\n');
  write(path.join(dir, 'refresh-zhtw-menu.py'), 'echo "已刷新 3 个模块"; exit ${MOCK_ZHTW_EXIT:-0}\n');
  write(path.join(dir, 'repair-sso.sh'), `#!/bin/zsh\ntouch "${marker}"\n`);
  write(path.join(dir, 'capture-zhtw.sh'), `#!/bin/zsh\ntouch "${marker}"\n`);
  return { dir, marker };
}

test('jw_zhtw_capture / jw_repair_sso 优先纯 HTTP，成功时绝不调用浏览器脚本', async () => {
  const { dir, marker } = makeHttpFirstScripts('httpfirst');
  const c = new Client({ NJUST_JW_SCRIPTS: dir });
  try {
    const z = JSON.parse(textOf(await c.call('jw_zhtw_capture', {})));
    assert.equal(z.ok, true);
    assert.equal(z.method, 'http');
    const r = JSON.parse(textOf(await c.call('jw_repair_sso', {})));
    assert.equal(r.ok, true);
    assert.equal(r.method, 'http');
    assert.equal(fs.existsSync(marker), false, '不应调用 repair-sso.sh / capture-zhtw.sh');
  } finally { await c.close(); }
});

test('jw_repair_sso 维护/网络先于自愈返回，NJUST_NO_BROWSER=1 时纯 HTTP 失败不回退浏览器', async () => {
  const { dir, marker } = makeHttpFirstScripts('nobrowser');
  let c = new Client({ NJUST_JW_SCRIPTS: dir, MOCK_PROBE_EXIT: '4' });
  try {
    const m = JSON.parse(textOf(await c.call('jw_repair_sso', {})));
    assert.equal(m.ok, false);
    assert.equal(m.kind, 'maintenance');
  } finally { await c.close(); }

  c = new Client({ NJUST_JW_SCRIPTS: dir, MOCK_MINT_EXIT: '3', NJUST_NO_BROWSER: '1' });
  try {
    const e = errOf(await c.call('jw_repair_sso', {}));
    assert.equal(e.kind, 'script_error');
  } finally { await c.close(); }

  c = new Client({ NJUST_JW_SCRIPTS: dir, MOCK_ZHTW_EXIT: '3', NJUST_NO_BROWSER: '1' });
  try {
    const e = errOf(await c.call('jw_zhtw_capture', {}));
    assert.equal(e.kind, 'script_error');
  } finally { await c.close(); }

  c = new Client({ NJUST_JW_SCRIPTS: dir, MOCK_LOGIN_EXIT: '2', NJUST_NO_BROWSER: '1' });
  try {
    const e = errOf(await c.call('jw_refresh_login', {}));
    assert.equal(e.kind, 'auth_failed');
  } finally { await c.close(); }
  assert.equal(fs.existsSync(marker), false, '禁用浏览器时不得调用浏览器脚本');
});

test('jw_xk_courses / jw_xk_enroll / jw_xk_drop：校验与两段式确认透传', async () => {
  const dir = fs.mkdtempSync(path.join(sandbox, 'xk-ops-'));
  const argvLog = path.join(dir, 'argv.txt');
  write(path.join(dir, 'auto-login.py'), 'exit 0\n');
  write(
    path.join(dir, 'fetch-jw-data.py'),
    `out=""; prev=""; kind="$1"
for a in "$@"; do [ "$prev" = "--out" ] && out="$a"; prev="$a"; done
printf '%s\\n' "$@" > "${argvLog}"
case "$kind" in
  xk-courses)
    printf '{"round":{"jx0502zbid":"507"},"blocked":false,"notice":"","totalAvailable":1,"totalMatched":1,"count":1,"conflictCount":0,"available":[{"jx0404id":"A1","courseName":"测试课","credits":"2.0","remaining":10,"capacity":40,"teacherName":"张老师","weeksText":"1-8","timeText":"星期二(08-10小节)","classroom":"致真B101","selectable":true,"conflict":false,"conflictsWith":[]}],"selectedCount":0,"selected":[],"fetchedAt":"t"}' > "$out"
    ;;
  xk-enroll)
    printf '{"ok":true,"preview":true,"submitted":false,"action":"enroll","fetchedAt":"t"}' > "$out"
    ;;
  xk-drop)
    printf '{"ok":true,"preview":true,"submitted":false,"action":"drop","fetchedAt":"t"}' > "$out"
    ;;
  *)
    printf '{}' > "$out"
    ;;
esac
`,
  );

  const c = new Client({ NJUST_JW_SCRIPTS: dir });
  try {
    // 缺 round / jx0502zbid 应拒
    assert.equal(errOf(await c.call('jw_xk_courses', {})).kind, 'invalid_argument');
    assert.equal(errOf(await c.call('jw_xk_enroll', { jx0404id: 'A1' })).kind, 'invalid_argument');
    assert.equal(errOf(await c.call('jw_xk_drop', { round: '通识' })).kind, 'invalid_argument');

    // jw_xk_courses 文本输出
    const lc = await c.call('jw_xk_courses', { round: '通识', onlyAvailable: true, format: 'text' });
    assert.equal(lc.result.isError, false);
    assert.match(JSON.parse(textOf(lc)).text, /\[无冲突\] 测试课 \(A1\)/);

    // jw_xk_enroll 默认 confirm=false 绝不传 --confirm
    const ep = await c.call('jw_xk_enroll', { round: '通识', jx0404id: 'A1' });
    assert.equal(ep.result.isError, false);
    let argv = fs.readFileSync(argvLog, 'utf8').trim().split('\n');
    assert.equal(argv[0], 'xk-enroll');
    assert.ok(!argv.includes('--confirm'));

    // jw_xk_enroll 显式 confirm=true 才传 --confirm
    const ec = await c.call('jw_xk_enroll', { round: '通识', jx0404id: 'A1', confirm: true });
    assert.equal(ec.result.isError, false);
    argv = fs.readFileSync(argvLog, 'utf8').trim().split('\n');
    assert.ok(argv.includes('--confirm'));

    // jw_xk_drop 默认不传 --confirm，显式 confirm=true 才传
    await c.call('jw_xk_drop', { jx0502zbid: '507', jx0404id: 'S1' });
    argv = fs.readFileSync(argvLog, 'utf8').trim().split('\n');
    assert.equal(argv[0], 'xk-drop');
    assert.ok(!argv.includes('--confirm'));

    await c.call('jw_xk_drop', { jx0502zbid: '507', jx0404id: 'S1', confirm: true });
    argv = fs.readFileSync(argvLog, 'utf8').trim().split('\n');
    assert.ok(argv.includes('--confirm'));
  } finally { await c.close(); }
});

test('jw_xk_rounds 与 jw_course_search：校验、参数透传与只读输出', async () => {
  const dir = fs.mkdtempSync(path.join(sandbox, 'xk-'));
  const argvLog = path.join(dir, 'argv.txt');
  write(path.join(dir, 'auto-login.py'), 'exit 0\n');
  write(
    path.join(dir, 'fetch-jw-data.py'),
    `out=""; prev=""; kind="$1"
for a in "$@"; do [ "$prev" = "--out" ] && out="$a"; prev="$a"; done
printf '%s\\n' "$@" > "${argvLog}"
case "$kind" in
  xk-rounds)
    cat > "$out" <<'JSON'
{"source":"jw","kind":"xk-rounds","fetchedAt":"t-xk","hasOpenRound":true,"count":2,"formalCount":1,"preselectCount":1,"formal":[{"semester":"2026-2027-2","category":"正选","stage":"第一阶段"}],"preselect":[{"semester":"2026-2027-2","category":"预选","jx0502id":"P1"}],"notices":["请按时选课"]}
JSON
    ;;
  courses)
    cat > "$out" <<'JSON'
{"semester":"2026-2027-1","totalMatched":2,"count":2,"conflictChecked":true,"conflictCount":1,"fetchedAt":"t-c","items":[{"courseName":"通识甲","weekday":1,"weekdayLabel":"周一","slot":"0607","classPeriod":"06-07","teacherName":"张老师","classroom":"致真A101","weeks":[4,5],"weeksText":"(4-5周)","conflict":true,"conflictsWith":[{"courseName":"高数","classPeriod":"06-07","overlapWeeks":[4]}]},{"courseName":"通识乙","weekday":3,"weekdayLabel":"周三","slot":"080910","classPeriod":"08-10","teacherName":"李老师","classroom":"致新B202","weeks":[4,5],"weeksText":"(4-5周)","conflict":false,"conflictsWith":[]}]}
JSON
    ;;
  *)
    printf '{}' > "$out"
    ;;
esac
`,
  );

  const c = new Client({ NJUST_JW_SCRIPTS: dir });
  try {
    // 1. jw_xk_rounds 正常调用
    const xr = await c.call('jw_xk_rounds', {});
    assert.equal(xr.result.isError, false);
    const xk = JSON.parse(textOf(xr));
    assert.equal(xk.hasOpenRound, true);
    assert.equal(xk.count, 2);
    assert.equal(xk.formalCount, 1);
    assert.equal(xk.preselectCount, 1);
    assert.deepEqual(xk.notices, ['请按时选课']);
    assert.equal(xk.fetchedAt, 't-xk');
    assert.equal(fs.readFileSync(argvLog, 'utf8').split('\n')[0], 'xk-rounds');

    // 2. jw_course_search 入参校验
    const badCases = [
      {},
      { course: '   ' },
      { weekday: 1 },
      { course: '高数', weekStart: 10, weekEnd: 5 },
      { course: '高数', periodStart: 8, periodEnd: 6 },
      { course: '高数', attribute: '8' },
      { course: '高数', limit: 201 },
    ];
    for (const args of badCases) {
      const r = await c.call('jw_course_search', args);
      assert.equal(r.result.isError, true, JSON.stringify(args));
      assert.equal(errOf(r).kind, 'invalid_argument', JSON.stringify(args));
    }

    // 3. 合法参数透传（默认包含 --check-conflicts）
    const ok = await c.call('jw_course_search', {
      semester: '2026-2027-1',
      course: '通识',
      teacher: '张',
      classroom: '致真',
      dept: '01',
      studentDept: '02',
      attribute: '9',
      weekday: 1,
      weekStart: 4,
      weekEnd: 10,
      periodStart: 6,
      periodEnd: 8,
      onlyNoConflict: true,
      limit: 20,
      format: 'text',
    });
    assert.equal(ok.result.isError, false);
    const passed = fs.readFileSync(argvLog, 'utf8').trim().split('\n');
    assert.equal(passed[0], 'courses');
    for (const flag of [
      '--semester', '2026-2027-1',
      '--course', '通识',
      '--teacher', '张',
      '--classroom', '致真',
      '--dept', '01',
      '--student-dept', '02',
      '--attr', '9',
      '--weekday', '1',
      '--week-start', '4',
      '--week-end', '10',
      '--period-start', '6',
      '--period-end', '8',
      '--limit', '20',
      '--check-conflicts',
      '--only-no-conflict',
    ]) {
      assert.ok(passed.includes(flag), `missing arg ${flag} in ${JSON.stringify(passed)}`);
    }
    const parsed = JSON.parse(textOf(ok));
    assert.equal(parsed.conflictChecked, true);
    assert.equal(parsed.conflictCount, 1);
    assert.match(parsed.text, /\[冲突: 高数 06-07 4周\]/);
    assert.match(parsed.text, /\[无冲突\]/);

    // 4. checkConflicts: false 时不传 --check-conflicts
    const noCheck = await c.call('jw_course_search', { course: '通识', checkConflicts: false });
    assert.equal(noCheck.result.isError, false);
    const passed2 = fs.readFileSync(argvLog, 'utf8').trim().split('\n');
    assert.ok(!passed2.includes('--check-conflicts'));
  } finally { await c.close(); }
});
