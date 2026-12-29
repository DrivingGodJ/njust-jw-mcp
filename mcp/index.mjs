#!/usr/bin/env node
/**
 * njust-jw — 南京理工大学「教务系统 + 智慧团委」MCP（v2）
 *
 * 数据源：bkjw.njust.edu.cn（强智科技，师生端）、zhtw.njust.edu.cn（智慧团委）
 * 认证：纯 HTTP，复用 ~/.config/njust/ 下的会话文件；失效时由脚本自动用 credential.json 重建
 *
 * 设计分工（定死，别改回去）：
 *   MCP = 查询 + 交互式操作。
 *   课表/考试→日历、成绩/培养方案→备忘录 这类无人值守、有副作用、耗时的定时同步，
 *   由配套的 njust-campus-automation skill（launchd 脚本）负责，**不包成 tool**。
 *   jw_status 是纯只读的快速自检，不属于同步任务。
 *
 * 脚本目录解析（resolveScriptsDir）让同一份代码在以下位置都能跑：
 *   仓库 mcp/index.mjs、仓库根 index.mjs 垫片、~/.workbuddy/mcp-servers/njust-jw/index.mjs（部署副本）
 */

import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import readline from 'node:readline';
import { execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';

// ───────────────────────── 路径与环境 ─────────────────────────

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ANCHOR = 'auto-login.py';
const FALLBACK_VERSION = '2.2.0';

function readVersion() {
  for (const p of [path.join(HERE, 'package.json'), path.join(HERE, '..', 'package.json')]) {
    try {
      const j = JSON.parse(fs.readFileSync(p, 'utf8'));
      if (j && j.name === 'njust-jw-mcp' && typeof j.version === 'string') return j.version;
    } catch { /* 部署副本旁边没有 package.json，用兜底版本 */ }
  }
  return FALLBACK_VERSION;
}
const VERSION = readVersion();

function hasAnchor(dir) {
  try { return fs.statSync(path.join(dir, ANCHOR)).isFile(); } catch { return false; }
}

/**
 * 脚本目录优先级（每个候选都必须含 auto-login.py 才算数）：
 *   1. $NJUST_JW_SCRIPTS
 *   2. <HERE>/scripts                                  （部署副本旁的软链接）
 *   3. <HERE>/../skills/njust-campus-automation/scripts （仓库布局）
 *   4. <HERE>/../scripts                               （仓库根的兼容软链接）
 * 都不满足时：返回环境变量（若设置了）或第一个候选，由调用处报「脚本目录不存在」。
 */
function resolveScriptsDir(env = process.env, here = HERE) {
  const candidates = [];
  if (env.NJUST_JW_SCRIPTS) candidates.push({ dir: path.resolve(env.NJUST_JW_SCRIPTS), source: 'env:NJUST_JW_SCRIPTS' });
  candidates.push(
    { dir: path.join(here, 'scripts'), source: 'sibling:scripts' },
    { dir: path.resolve(here, '../skills/njust-campus-automation/scripts'), source: 'repo:skills/njust-campus-automation/scripts' },
    { dir: path.resolve(here, '../scripts'), source: 'repo:scripts' },
  );
  for (const c of candidates) {
    if (hasAnchor(c.dir)) return { ...c, ok: true, tried: candidates.map((x) => x.dir) };
  }
  return { ...candidates[0], ok: false, tried: candidates.map((x) => x.dir) };
}

const SCRIPTS = resolveScriptsDir();
const SKILL = SCRIPTS.dir;

const PYTHON = process.env.NJUST_PYTHON || (fs.existsSync('/usr/bin/python3') ? '/usr/bin/python3' : 'python3');
const ZSH = '/bin/zsh';

const FETCH = path.join(SKILL, 'fetch-jw-schedule.py');
const FETCH_DATA = path.join(SKILL, 'fetch-jw-data.py');
const AUTO_LOGIN = path.join(SKILL, ANCHOR);
const CAPTURE = path.join(SKILL, 'jw-capture.sh');
const FETCH_ZHTW = path.join(SKILL, 'fetch-zhtw.py');
const CAPTURE_ZHTW = path.join(SKILL, 'capture-zhtw.sh');
const OPEN_APP = path.join(SKILL, 'open-campus-app.sh');
const REPAIR_SSO = path.join(SKILL, 'repair-sso.sh');
const DOCTOR = path.join(SKILL, 'doctor.sh');
const REFRESH_ZHTW = path.join(SKILL, 'refresh-zhtw-menu.py');
const MINT_XG = path.join(SKILL, 'mint-xg-token.py');
const NCONFIG = path.join(SKILL, 'njust_config.py');
const NO_BROWSER = () => process.env.NJUST_NO_BROWSER === '1';

const HOME = os.homedir();
const CONFIG_DIR = path.join(HOME, '.config', 'njust');
const LOG_DIR = path.join(HOME, 'Library', 'Logs', 'njust-schedule-sync');
const ZHTW_CACHE = path.join(CONFIG_DIR, 'zhtw-menu.json');

const WD = ['一', '二', '三', '四', '五', '六', '日'];
const ACTIVITY_STATUS = { yrz: '预热中', zmz: '招募中', jxz: '进行中', yjs: '已结束', all: '全部' };
const SLOTS = ['010203', '0405', '0607', '080910', '111213'];
const SEMESTER_RE = '^\\d{4}-\\d{4}-[123]$';

/** 子进程环境：保证 ~/.local/bin（ego-browser）与常见系统目录在 PATH 里，并把脚本目录显式传下去。 */
function buildChildEnv() {
  const want = [path.join(HOME, '.local', 'bin'), '/usr/local/bin', '/opt/homebrew/bin', '/usr/bin', '/bin'];
  const have = (process.env.PATH || '').split(':').filter(Boolean);
  const merged = [...have];
  for (const d of want) if (!merged.includes(d)) merged.push(d);
  return {
    ...process.env,
    PATH: merged.join(':'),
    NJUST_JW_SCRIPTS: SKILL,
    PYTHONDONTWRITEBYTECODE: '1',
  };
}
const CHILD_ENV = buildChildEnv();

// ───────────────────────── 错误模型 ─────────────────────────

class ToolError extends Error {
  constructor(kind, message, { hint, exitCode, retryable, detail } = {}) {
    super(message);
    this.kind = kind;
    this.hint = hint;
    this.exitCode = exitCode;
    this.retryable = retryable;
    this.detail = detail;
  }
}

function tail(s, n = 1500) {
  s = String(s || '').trim();
  return s.length > n ? '…' + s.slice(-n) : s;
}

const HINTS = {
  jw: 'jw_refresh_login 重建登录态后重试一次；仍失败说明密码变更或 CAS 改版，需人工处理（见 skill 的 doctor.sh）。',
  zhtw: '智慧团委模块令牌已支持纯 HTTP 自动刷新（jw_zhtw_capture / refresh-zhtw-menu.py，无需浏览器）；仍失败可先 jw_refresh_login。',
  sso: '需要人工介入：密码可能已变更或 CAS 改版，请在浏览器登录一次，或运行 skill 的 setup.sh 更新凭据。',
  capture: '浏览器抓取依赖 ego lite 已登录；请先在 ego lite 中完成一次登录。',
  open: '需要人工在 ego lite 中登录一次。',
};

/** 把脚本的退出码/输出翻译成结构化错误。family 决定「认证失败」该提示哪个修复动作。 */
function failFromRun(r, family = 'jw') {
  const text = tail(r.stderr || r.stdout) || `退出码 ${r.code}`;
  if (r.timedOut) {
    return new ToolError('timeout', `脚本超时（${family}）`, { exitCode: r.code, retryable: true, detail: text, hint: '网络较慢或浏览器卡住，可稍后重试。' });
  }
  if (r.spawnError === 'ENOENT') {
    return new ToolError('spawn_failed', `找不到可执行文件：${text}`, {
      exitCode: r.code, retryable: false, detail: text,
      hint: `检查 NJUST_PYTHON / 脚本目录（${SKILL}），或运行 jw_status 查看环境。`,
    });
  }
  if (/credential\.json/.test(text) && /没有|缺|not found|missing/i.test(text)) {
    return new ToolError('missing_credential', '缺少或不完整的 ~/.config/njust/credential.json', {
      exitCode: r.code, retryable: false, detail: text,
      hint: '运行 skill 的 scripts/setup.sh 写入凭据（权限 0600），或手工创建 {"studentNo":"…","password":"…"}。',
    });
  }
  switch (r.code) {
    case 2:
      return new ToolError('auth_failed', '认证失败（会话/令牌失效）', {
        exitCode: 2, retryable: true, detail: text, hint: HINTS[family] || HINTS.jw,
      });
    case 4:
      return new ToolError('maintenance', '学校系统维护中（网关 503 / 维护页），数据不可信', {
        exitCode: 4, retryable: false, detail: text,
        hint: '不要重试，也不要 jw_repair_sso / jw_refresh_login——这不是登录问题。过一阵再查。',
      });
    case 5:
      return new ToolError('network_error', '网络错误（连接中断 / 超时 / DNS）', {
        exitCode: 5, retryable: true, detail: text,
        hint: '检查网络、代理（Clash/Tailscale DNS）后稍后重试；可用 jw_status probe=true 做连通性诊断。',
      });
    case 3:
      return new ToolError('script_error', '脚本执行失败', { exitCode: 3, retryable: false, detail: text });
    default:
      return new ToolError('script_error', `脚本异常退出（退出码 ${r.code}）`, { exitCode: r.code, retryable: false, detail: text });
  }
}

function invalid(msg) {
  return new ToolError('invalid_argument', msg, { retryable: false });
}

// ───────────────────────── 子进程与临时文件 ─────────────────────────

const children = new Set();
const tempDirs = new Set();

function run(cmd, args, timeout = 60000) {
  return new Promise((resolve) => {
    const child = execFile(
      cmd,
      args,
      { timeout, maxBuffer: 8 * 1024 * 1024, env: CHILD_ENV, killSignal: 'SIGKILL' },
      (err, stdout, stderr) => {
        children.delete(child);
        let code = 0;
        let spawnError = null;
        if (err) {
          if (typeof err.code === 'number') code = err.code;
          else if (err.code === 'ENOENT' || err.code === 'EACCES') { code = 127; spawnError = err.code; }
          else code = 1;
        }
        resolve({
          code,
          stdout: stdout || '',
          stderr: stderr || (spawnError ? String(err.message) : ''),
          timedOut: !!(err && err.killed && err.signal),
          spawnError,
        });
      },
    );
    children.add(child);
  });
}

/** 在私有临时目录里跑 fn(outPath)；无论成功、失败还是 JSON 解析异常，目录都会被清掉。 */
async function withTempJson(prefix, fn) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), `njust-jw-${prefix.replace(/[^\w-]/g, '_')}-`));
  tempDirs.add(dir);
  try {
    return await fn(path.join(dir, 'out.json'));
  } finally {
    tempDirs.delete(dir);
    try { fs.rmSync(dir, { recursive: true, force: true }); } catch { /* ignore */ }
  }
}

function readJsonOut(file, family) {
  let raw;
  try { raw = fs.readFileSync(file, 'utf8'); } catch {
    throw new ToolError('bad_output', `脚本没有产出结果文件（${family}）`, { retryable: false });
  }
  try { return JSON.parse(raw); } catch (e) {
    throw new ToolError('bad_output', `脚本输出不是合法 JSON：${e.message}`, { retryable: false, detail: tail(raw, 300) });
  }
}

function ensureScript(file) {
  if (!fs.existsSync(file)) {
    throw new ToolError('scripts_not_found', `脚本不存在：${file}`, {
      retryable: false,
      detail: `已尝试的脚本目录：${SCRIPTS.tried.join(' | ')}`,
      hint: '设置环境变量 NJUST_JW_SCRIPTS 指向 skills/njust-campus-automation/scripts，或用 jw_status 查看解析结果。',
    });
  }
}

async function fetchSchedule({ autoCapture = true } = {}) {
  ensureScript(FETCH);
  return withTempJson('schedule', async (out) => {
    const args = [FETCH, '--out', out];
    if (autoCapture) args.push('--auto-capture');
    const r = await run(PYTHON, args, 120000);
    if (r.code !== 0) throw failFromRun(r, 'jw');
    return { data: readJsonOut(out, 'schedule'), log: tail(r.stderr) };
  });
}

async function fetchData(kind, extraArgs = [], autoCapture = true) {
  ensureScript(FETCH_DATA);
  return withTempJson(kind, async (out) => {
    const args = [FETCH_DATA, kind, '--out', out, ...extraArgs];
    if (autoCapture) args.push('--auto-capture');
    const r = await run(PYTHON, args, 120000);
    if (r.code !== 0) throw failFromRun(r, 'jw');
    return { data: readJsonOut(out, kind), log: tail(r.stderr) };
  });
}

/**
 * 智慧团委客户端。注意这不是同一个后台：
 *   - 每个功能页在菜单里都自带一个 `me`（base64 uuid），请求必须带 `?.me=<该模块的 me>`；
 *     只带登录会话一律返回 {"code":-99,"msg":"您没有权限操作！"}。
 *   - 两批接口分页参数名不同：社团/组织那批用 pageIndex/pageSize，志愿活动那批用 page/limit。
 * 脚本本身负责这些，这里只管调。
 */
async function fetchZhtw(cmd, extraArgs = []) {
  ensureScript(FETCH_ZHTW);
  return withTempJson(`zhtw-${cmd}`, async (out) => {
    const r = await run(PYTHON, [FETCH_ZHTW, cmd, '--json', out, ...extraArgs], 120000);
    if (r.code !== 0) throw failFromRun(r, 'zhtw');
    const data = readJsonOut(out, 'zhtw');
    // 脚本会先把人类可读表格打到 stdout，最后一行是「已写入 xxx」，这里去掉
    const table = r.stdout.split('\n').filter((l) => !l.startsWith('已写入')).join('\n').trim();
    return { data, table, log: tail(r.stderr) };
  });
}

// ───────────────────────── 课表格式化 ─────────────────────────

function expandWeeks(courses, weeks) {
  if (!weeks || !weeks.length) return courses;
  const want = new Set(weeks.map(Number));
  return courses.filter((c) => c.classWeek.some((w) => want.has(Number(w))));
}

function formatText(courses, weeks) {
  if (!courses.length) return '（没有匹配的课程）';
  const lines = [];
  const byDay = new Map();
  for (const c of courses) {
    if (!byDay.has(c.weekday)) byDay.set(c.weekday, []);
    byDay.get(c.weekday).push(c);
  }
  for (const d of [...byDay.keys()].sort((a, b) => a - b)) {
    lines.push(`周${WD[d - 1]}：`);
    for (const c of byDay.get(d).sort((a, b) => a.classPeriod.localeCompare(b.classPeriod))) {
      const w = c.classWeek.length > 8
        ? `${c.classWeek[0]}-${c.classWeek[c.classWeek.length - 1]}周等${c.classWeek.length}周`
        : `${c.classWeek.join(',')}周`;
      lines.push(`  ${c.classPeriod}  ${c.courseName}  [${w}]  ${c.teacherName || ''} ${c.classroom || ''}`.replace(/\s+$/, ''));
    }
  }
  if (weeks && weeks.length) lines.unshift(`（已筛选第 ${weeks.join(',')} 周）`);
  return lines.join('\n');
}

function formatWeeksCompact(weeks) {
  if (!Array.isArray(weeks) || !weeks.length) return '';
  if (weeks.length <= 6) return `${weeks.join(',')}周`;
  return `${weeks[0]}-${weeks[weeks.length - 1]}周等${weeks.length}周`;
}

function formatXkCourses(data) {
  if (data.blocked) return `无法进入该选课轮次：${data.notice || '教务系统拒绝进入'}`;
  const lines = [];
  const head = [data.title || data.round?.stageType || '选课中心'];
  head.push(`可选 ${data.totalMatched ?? 0}/${data.totalAvailable ?? 0} 条（展示 ${data.count ?? 0} 条）`);
  if (data.conflictCount != null) head.push(`冲突 ${data.conflictCount} 条`);
  head.push(`已选 ${data.selectedCount ?? 0} 门`);
  lines.push(`（${head.join('，')}）`);
  for (const it of data.available || []) {
    const tag = !it.selectable
      ? '[不可选]'
      : it.conflict
        ? `[冲突: ${(it.conflictsWith || []).map((c) => c.courseName).join('、') || '时间重叠'}]`
        : '[无冲突]';
    const rem = it.remaining !== '' && it.remaining != null ? `余${it.remaining}` : '';
    const cap = it.capacity !== '' && it.capacity != null ? `/${it.capacity}` : '';
    const wkText = String(it.weeksText || '').replace(/<br\s*\/?>/gi, ' / ');
    const tmText = String(it.timeText || '').replace(/<br\s*\/?>/gi, ' / ');
    const place = it.classroom || it.campusExtra || '';
    lines.push(`- ${tag} ${it.courseName} (${it.jx0404id})  ${it.credits}学分  ${rem}${cap}  ${it.teacherName}  ${wkText}周 ${tmText}  ${place}`);
  }
  if ((data.selected || []).length) {
    lines.push('已选课程：');
    for (const s of data.selected) {
      const sTime = String(s.timeText || '').replace(/<br\s*\/?>/gi, ' / ');
      lines.push(`- ${s.canDrop ? '[可退]' : '[锁定]'} ${s.courseName} (${s.jx0404id})  ${s.credits}学分  ${s.teacherName}  ${sTime}  ${s.classroom}`);
    }
  }
  return lines.join('\n');
}

function formatCourseSearch(data) {
  const items = data.items || [];
  if (!items.length) return '（没有匹配的课程）';
  const checked = !!data.conflictChecked;
  const lines = [];
  const header = [`学期 ${data.semester || ''}`.trim(), `匹配 ${data.totalMatched ?? items.length} 条（返回 ${data.count ?? items.length} 条）`];
  if (checked) header.push(`冲突 ${data.conflictCount ?? 0} 条`);
  else if (data.conflictCheckSkipped) header.push(`未做冲突检测：${data.conflictCheckSkipped}`);
  lines.push(`（${header.filter(Boolean).join('，')}）`);

  for (const item of items) {
    const day = item.weekdayLabel || (item.weekday ? `周${WD[item.weekday - 1]}` : '');
    const time = [day, item.classPeriod].filter(Boolean).join(' ');
    const weekStr = item.weeksText || (item.weeks?.length ? `(${formatWeeksCompact(item.weeks)})` : '');
    let conflictTag = '';
    if (checked) {
      if (item.conflict) {
        const desc = (item.conflictsWith || [])
          .map((c) => {
            const wk = c.overlapWeeks?.length ? ` ${formatWeeksCompact(c.overlapWeeks)}` : '';
            return `${c.courseName || '未知课程'}${c.classPeriod ? ` ${c.classPeriod}` : ''}${wk}`;
          })
          .join('；');
        conflictTag = `[冲突: ${desc || '时间重叠'}]`;
      } else {
        conflictTag = '[无冲突]';
      }
    }
    const parts = [
      conflictTag,
      item.courseName || '',
      time,
      weekStr,
      item.teacherName || '',
      item.classroom || '',
    ].filter(Boolean);
    lines.push(`- ${parts.join('  ')}`);
  }
  return lines.join('\n');
}

// ───────────────────────── 工具定义 ─────────────────────────

const READ_REMOTE = { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true };
const ACT_REMOTE = { readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: true };

const TOOLS = [
  {
    name: 'jw_schedule',
    title: '教务课表',
    description:
      '抓取南理工教务系统（bkjw）本学期课表。返回课程名、星期、节次、起止周、教师、教室。' +
      '教务数据比「南理学工+」准（学工会漏第 10 节、缺体育/英语等课）。',
    inputSchema: {
      type: 'object',
      properties: {
        weeks: {
          type: 'array',
          items: { type: 'integer', minimum: 1, maximum: 30 },
          maxItems: 30,
          description: '只看指定周次（1-30 的整数），如 [13,14]。省略则返回全学期。',
        },
        format: { type: 'string', enum: ['text', 'json'], description: 'text 适合人看，json 适合后续处理。默认 text。' },
      },
      additionalProperties: false,
    },
    annotations: { title: '教务课表', ...READ_REMOTE },
  },
  {
    name: 'jw_grades',
    title: '课程成绩',
    description:
      '查询南理工教务系统的课程成绩。返回开课学期、课程编号、课程名、成绩、学分、课程性质等。可按学期或课程名过滤。',
    inputSchema: {
      type: 'object',
      properties: {
        semester: { type: 'string', pattern: SEMESTER_RE, description: '开课学期，如 "2027-2028-1"。省略则返回全部学期。' },
        course: { type: 'string', maxLength: 100, description: '课程名称关键词，模糊匹配。' },
      },
      additionalProperties: false,
    },
    annotations: { title: '课程成绩', ...READ_REMOTE },
  },
  {
    name: 'jw_exams',
    title: '考试安排',
    description: '查询南理工教务系统的考试安排。返回考试场次、课程、考试时间、考场、座位号。',
    inputSchema: { type: 'object', properties: {}, additionalProperties: false },
    annotations: { title: '考试安排', ...READ_REMOTE },
  },
  {
    name: 'jw_profile',
    title: '学籍卡片',
    description:
      '读取南理工教务系统里的学籍卡片：院系、专业、班级、学号、姓名、性别、入学日期、政治面貌等。身份证号/电话等敏感字段已打码。',
    inputSchema: { type: 'object', properties: {}, additionalProperties: false },
    annotations: { title: '学籍卡片', ...READ_REMOTE },
  },
  {
    name: 'jw_modules',
    title: '教务功能菜单',
    description:
      '列出教务系统当前账号可用的全部功能菜单及其路径。想接入新功能时先用它看有哪些模块，再决定抓哪一页。',
    inputSchema: { type: 'object', properties: {}, additionalProperties: false },
    annotations: { title: '教务功能菜单', ...READ_REMOTE },
  },
  {
    name: 'jw_plan',
    title: '培养方案 / 执行计划',
    description:
      '查询培养方案 / 执行计划里每个学期的课程和学分。默认按学籍的入学年份推 4 个学年、逐学期列出课程清单与学分小计。' +
      '只问某一学期就传 semester。注意学校官方的「专业培养方案」文档只编到大二下，而执行计划排到大四，两者会差一两门未排课。',
    inputSchema: {
      type: 'object',
      properties: {
        semester: { type: 'string', pattern: SEMESTER_RE, description: '只查这一个学期，如 "2027-2028-1"。省略则查从入学年起 years 个学年。' },
        years: { type: 'integer', minimum: 1, maximum: 8, description: '查几个学年，默认 4。' },
        startYear: { type: 'integer', minimum: 2000, maximum: 2100, description: '起始学年，如 2026。省略则按学籍卡片里的入学日期自动判断。' },
        detail: { type: 'boolean', description: 'true 返回课程编号/学时/考核方式/开课单位等完整字段；默认只给课程名和学分。' },
      },
      additionalProperties: false,
    },
    annotations: { title: '培养方案 / 执行计划', ...READ_REMOTE },
  },
  {
    name: 'jw_classrooms',
    title: '教室占用 / 空闲教室',
    description:
      '查全校性教室课表 / 空闲教室。返回每个教室的占用格子；指定 weekday + slot 时额外返回该时段空闲的教室列表。' +
      'slot 取值：010203（1-3节）/0405/0607/080910/111213。',
    inputSchema: {
      type: 'object',
      properties: {
        week: { type: 'integer', minimum: 1, maximum: 30, description: '周次（1-30），如 13。必填。' },
        semester: { type: 'string', pattern: SEMESTER_RE, description: '学年学期，省略则按当前日期推算。' },
        campus: { type: 'string', enum: ['4y', '01'], description: '4y=江阴校区（默认），01=孝陵卫。' },
        match: { type: 'string', maxLength: 50, description: '只保留教室名含该关键词的，如「致真」。' },
        weekday: { type: 'integer', minimum: 1, maximum: 7, description: '1-7，查某天是否有空教室。' },
        slot: { type: 'string', enum: SLOTS, description: '010203/0405/0607/080910/111213。' },
      },
      required: ['week'],
      additionalProperties: false,
    },
    annotations: { title: '教室占用 / 空闲教室', ...READ_REMOTE },
  },
  {
    name: 'jw_xk_rounds',
    title: '选课轮次查询',
    description:
      '纯只读查询教务系统当前开放的正选与预选轮次（含时间范围、jx0502zbid/jx0502id/xklb 与系统提示公告）。',
    inputSchema: { type: 'object', properties: {}, additionalProperties: false },
    annotations: { title: '选课轮次查询', ...READ_REMOTE },
  },
  {
    name: 'jw_xk_courses',
    title: '选课中心可选与已选课程',
    description:
      '纯只读查询指定开放选课轮次的可选课程、实时余量、已选课程与时间冲突标注。' +
      '可传 round（关键词，如「通识」「必修」「专业选修」「个性」）或 jx0502zbid（从 jw_xk_rounds 获取）。',
    inputSchema: {
      type: 'object',
      properties: {
        round: { type: 'string', maxLength: 50, description: '选课轮次关键词，如「通识」「必修」「专业选修」「个性」。' },
        jx0502zbid: { type: 'string', maxLength: 30, description: '选课轮次主 ID（从 jw_xk_rounds 获取）。' },
        jx0502id: { type: 'string', maxLength: 30, description: '可选，轮次 jx0502id。' },
        xklb: { type: 'string', maxLength: 20, description: '可选，选课类别 xklb。' },
        course: { type: 'string', maxLength: 100, description: '课程名称或课程编号关键词。' },
        teacher: { type: 'string', maxLength: 50, description: '教师姓名关键词。' },
        classroom: { type: 'string', maxLength: 50, description: '教室/校区关键词。' },
        onlyAvailable: { type: 'boolean', description: '是否仅显示可选且余量大于 0 的课程，默认 false。' },
        onlyNoConflict: { type: 'boolean', description: '是否仅显示与已选课无冲突的课程，默认 false。' },
        includeSelected: { type: 'boolean', description: '是否返回已选课程列表，默认 true。' },
        limit: { type: 'integer', minimum: 1, maximum: 200, description: '返回可选课程上限（1-200），默认 50。' },
        format: { type: 'string', enum: ['json', 'text'], description: '返回格式：json（默认）或 text。' },
      },
      additionalProperties: false,
    },
    annotations: { title: '选课中心可选与已选课程', ...READ_REMOTE },
  },
  {
    name: 'jw_xk_enroll',
    title: '选课提交（需二次确认）',
    description:
      '向教务系统提交单次选课（POST processXk）。' +
      '安全规则：默认 confirm=false 仅预览课程详情、实时余量与冲突，绝不提交；' +
      '必须经用户明确确认具体教学班后才可传 confirm=true 执行单次提交。严禁循环或并发抢课。',
    inputSchema: {
      type: 'object',
      properties: {
        jx0404id: { type: 'string', maxLength: 40, description: '目标教学班 ID（从 jw_xk_courses 获取）。必填。' },
        round: { type: 'string', maxLength: 50, description: '选课轮次关键词，如「通识」「必修」「专业选修」「个性」。' },
        jx0502zbid: { type: 'string', maxLength: 30, description: '选课轮次主 ID。' },
        jx0502id: { type: 'string', maxLength: 30, description: '可选，轮次 jx0502id。' },
        xklb: { type: 'string', maxLength: 20, description: '可选，选课类别 xklb。' },
        confirm: { type: 'boolean', description: '默认 false（仅预览不提交）；经用户明确确认后传 true 才执行单次选课。' },
      },
      required: ['jx0404id'],
      additionalProperties: false,
    },
    annotations: { title: '选课提交（需二次确认）', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
  },
  {
    name: 'jw_xk_drop',
    title: '退选课程（高危，需二次确认）',
    description:
      '向教务系统提交单次退选（POST processTx）。高危操作：退选后可能无法重新选回！' +
      '默认 confirm=false 仅预览课程信息与 canDrop；必须获得用户明确二次确认后才可传 confirm=true 执行单次退选。',
    inputSchema: {
      type: 'object',
      properties: {
        jx0404id: { type: 'string', maxLength: 40, description: '要退选的已选教学班 ID。必填。' },
        round: { type: 'string', maxLength: 50, description: '选课轮次关键词（如「通识」「必修」）。' },
        jx0502zbid: { type: 'string', maxLength: 30, description: '选课轮次主 ID。' },
        jx0502id: { type: 'string', maxLength: 30, description: '可选，轮次 jx0502id。' },
        xklb: { type: 'string', maxLength: 20, description: '可选，选课类别 xklb。' },
        confirm: { type: 'boolean', description: '默认 false（仅预览不退选）；经用户明确二次确认后传 true 才执行单次退选。' },
      },
      required: ['jx0404id'],
      additionalProperties: false,
    },
    annotations: { title: '退选课程（高危，需二次确认）', readOnlyHint: false, destructiveHint: true, idempotentHint: false, openWorldHint: true },
  },
  {
    name: 'jw_course_search',
    title: '全校课程查询与冲突检测',
    description:
      '纯只读查询全校课程课表，并默认与当前个人课表做时间冲突检测（星期/节次/周次重叠）。' +
      '至少需要提供 course / teacher / classroom / dept / studentDept / attribute 之一。' +
      '仅作选课辅助查询，不执行选课或退课。',
    inputSchema: {
      type: 'object',
      properties: {
        semester: { type: 'string', pattern: SEMESTER_RE, description: '学年学期，如 "2027-2028-1"。省略则按当前学期查询。' },
        course: { type: 'string', maxLength: 100, description: '课程名关键词。' },
        teacher: { type: 'string', maxLength: 50, description: '教师姓名关键词（本地筛选）。' },
        classroom: { type: 'string', maxLength: 50, description: '教室关键词（本地筛选）。' },
        dept: { type: 'string', maxLength: 20, description: '开课院系代码（kkyx）。' },
        studentDept: { type: 'string', maxLength: 20, description: '上课院系代码（skyx）。' },
        attribute: { type: 'string', enum: ['1', '2', '3', '4', '5', '6', '9'], description: '课程属性代码（zzdKcSX）：1/2/3/4/5/6/9。' },
        weekday: { type: 'integer', minimum: 1, maximum: 7, description: '星期几（1-7）。' },
        weekStart: { type: 'integer', minimum: 1, maximum: 30, description: '起始周次（1-30）。' },
        weekEnd: { type: 'integer', minimum: 1, maximum: 30, description: '结束周次（1-30）。' },
        periodStart: { type: 'integer', minimum: 1, maximum: 13, description: '起始节次（1-13）。' },
        periodEnd: { type: 'integer', minimum: 1, maximum: 13, description: '结束节次（1-13）。' },
        checkConflicts: { type: 'boolean', description: '是否与当前个人课表做冲突检测，默认 true。' },
        onlyNoConflict: { type: 'boolean', description: '是否仅返回无冲突课程，默认 false。' },
        limit: { type: 'integer', minimum: 1, maximum: 200, description: '返回条数上限（1-200），默认 50。' },
        format: { type: 'string', enum: ['json', 'text'], description: '返回格式：json（默认）或 text（带冲突标记的列表）。' },
      },
      additionalProperties: false,
    },
    annotations: { title: '全校课程查询与冲突检测', ...READ_REMOTE },
  },
  {
    name: 'jw_page',
    title: '教务通用页面抓取',
    description:
      '通用入口：抓教务系统任意站内页面（必须 /njlgdx/ 开头），返回标题、表格、页面内链接和正文摘要。' +
      '想接入新功能先用 jw_modules 或本工具看有哪些模块，再用它取数据。POST 用于提交查询表单。',
    inputSchema: {
      type: 'object',
      properties: {
        path: { type: 'string', maxLength: 500, description: '站内路径，必须以 /njlgdx/ 开头，如 /njlgdx/pyfa/zxjh_query_find' },
        method: { type: 'string', enum: ['GET', 'POST'], description: '默认 GET。' },
        data: { type: 'string', maxLength: 4000, description: 'POST 表单，形如 a=1&b=2。' },
      },
      required: ['path'],
      additionalProperties: false,
    },
    // POST 理论上可能有服务端副作用，所以如实标注为非只读。
    annotations: { title: '教务通用页面抓取', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
  },
  {
    name: 'jw_refresh_login',
    title: '重建教务登录态',
    description:
      '重建教务登录态。默认走纯 HTTP 自动登录：用 credential.json 里的账号密码登录 CAS，' +
      '拿 CASTGC（30 天），再经 indexsso.jsp 换到教务 session，全程不开浏览器、不需要验证码，约 3-4 秒。' +
      '只有自动登录失败时才回退到打开浏览器抓 cookie。',
    inputSchema: {
      type: 'object',
      properties: {
        space: { type: 'string', maxLength: 100, description: '仅在回退浏览器时使用的 ego 任务空间名，默认「南理工教务」' },
      },
      additionalProperties: false,
    },
    annotations: { title: '重建教务登录态', ...ACT_REMOTE },
  },
  {
    name: 'jw_clubs',
    title: '智慧团委：社团',
    description:
      '智慧团委：查社团。默认返回全校社团名单（81 个，含类别、指导单位、负责人、人数）；' +
      'mine=true 返回「我加入的社团」。可按类别（思想政治 / 学术科技 / 创新创业 / 文化体育 / 志愿公益）或关键词过滤。' +
      '注意：这不是教务系统，数据来自 zhtw.njust.edu.cn。',
    inputSchema: {
      type: 'object',
      properties: {
        mine: { type: 'boolean', description: '只看我加入的社团，默认 false（全校）' },
        category: { type: 'string', maxLength: 50, description: '类别过滤，如「学术科技」' },
        search: { type: 'string', maxLength: 100, description: '关键词，匹配名称 / 指导单位 / 负责人 / 类别' },
        format: { type: 'string', enum: ['json', 'text'], description: '默认 json；text 额外返回对齐表格' },
      },
      additionalProperties: false,
    },
    annotations: { title: '智慧团委：社团', ...READ_REMOTE },
  },
  {
    name: 'jw_activities',
    title: '智慧团委：志愿活动',
    description:
      '智慧团委：查志愿活动。默认查「招募中」（zmz）；status 可选 yrz 预热中 / zmz 招募中 / jxz 进行中 / yjs 已结束 / all 全部。' +
      'mine=true 返回我报名或已参加的活动。全库共 6444 个，按状态 + 关键词收窄再查。',
    inputSchema: {
      type: 'object',
      properties: {
        status: { type: 'string', enum: ['yrz', 'zmz', 'jxz', 'yjs', 'all'], description: '默认 zmz；mine 时默认 all' },
        mine: { type: 'boolean', description: '只看我报名 / 已参加的活动，默认 false' },
        search: { type: 'string', maxLength: 100, description: '项目名称关键词' },
        limit: { type: 'integer', minimum: 1, description: '返回条数，默认 20，上限 100（超出按 100 处理）' },
        format: { type: 'string', enum: ['json', 'text'], description: '默认 json；text 额外返回对齐表格' },
      },
      additionalProperties: false,
    },
    annotations: { title: '智慧团委：志愿活动', ...READ_REMOTE },
  },
  {
    name: 'jw_volunteer_hours',
    title: '智慧团委：志愿时长',
    description: '智慧团委：查我的志愿时长。逐条给出活动名、服务小时数、审核状态、认定时间，并附合计小时数。',
    inputSchema: {
      type: 'object',
      properties: {
        format: { type: 'string', enum: ['json', 'text'], description: '默认 json；text 额外返回对齐表格' },
      },
      additionalProperties: false,
    },
    annotations: { title: '智慧团委：志愿时长', ...READ_REMOTE },
  },
  {
    name: 'jw_zhtw_capture',
    title: '抓取智慧团委模块令牌',
    description:
      '刷新智慧团委的模块令牌（每个功能页的 me 参数，缓存在 ~/.config/njust/zhtw-menu.json）。' +
      '纯 HTTP（POST /zhtw/ctx）自动刷新，无需浏览器，约 3 秒；仅在接口改版时才回退浏览器。' +
      '查询工具遇到令牌失效也会自动刷新，一般不用手动调。',
    inputSchema: {
      type: 'object',
      properties: {
        space: { type: 'string', maxLength: 100, description: 'ego 任务空间名，默认「南理工课表同步」' },
      },
      additionalProperties: false,
    },
    annotations: { title: '抓取智慧团委模块令牌', ...ACT_REMOTE },
  },
  {
    name: 'jw_open_app',
    title: '打开校园应用',
    description:
      '在 ego lite 里打开任意校园应用（复用已登录的 SSO，不再逐页点菜单）。可指定深层链接，也可截图。' +
      '返回 JSON 含 status / taskSpace / page，status 为 needs_user_login 时需要人工登录一次。',
    inputSchema: {
      type: 'object',
      properties: {
        space: { type: 'string', maxLength: 100, description: 'ego 任务空间名，默认「南理工课表同步」' },
        app: { type: 'string', maxLength: 100, description: '校园应用名，默认「教务系统（师生端）」' },
        deeplink: { type: 'string', maxLength: 1000, description: '可选深层链接（http/https），进入应用后再跳转' },
        screenshot: { type: 'string', maxLength: 500, description: '可选的绝对路径，进入后截图到该位置' },
      },
      additionalProperties: false,
    },
    annotations: { title: '打开校园应用', ...ACT_REMOTE },
  },
  {
    name: 'jw_repair_sso',
    title: '学工 SSO 自愈',
    description:
      '学工（xg）自愈：纯 HTTP 用密码链路重建 CASTGC 并重铸学工网关令牌（auth-cache / exam-template），无需浏览器，几秒完成；' +
      '仅纯 HTTP 失败且未设 NJUST_NO_BROWSER=1 时才回退浏览器注入。若学校网关维护（503）则不要用，重试也没用。',
    inputSchema: {
      type: 'object',
      properties: {
        space: { type: 'string', maxLength: 100, description: 'ego 任务空间名，默认「南理工课表同步」' },
      },
      additionalProperties: false,
    },
    annotations: { title: '学工 SSO 自愈', ...ACT_REMOTE },
  },
  {
    name: 'jw_status',
    title: '本地环境与会话自检',
    description:
      '快速、纯只读的本地自检（默认零网络、零副作用）：~/.config/njust/ 下凭据/会话/缓存文件是否存在、权限是否 0600、多久没更新；' +
      '最近一次课表同步 / 成绩巡检日志的 RESULT；解析到的脚本目录与 Python。绝不读取或返回任何密码、cookie、令牌内容。' +
      '排障先调它。probe=true 时额外运行 doctor.sh --json 做连通性诊断（会访问学校服务器，较慢）。',
    inputSchema: {
      type: 'object',
      properties: {
        probe: { type: 'boolean', description: '默认 false。true 时运行 doctor.sh --json（需要 skill 脚本里有 doctor.sh）。' },
      },
      additionalProperties: false,
    },
    annotations: { title: '本地环境与会话自检', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true },
  },
];

const TOOL_BY_NAME = new Map(TOOLS.map((t) => [t.name, t]));

// ───────────────────────── 入参校验 ─────────────────────────

// eslint-disable-next-line no-control-regex
const CONTROL_RE = /[\u0000-\u001f\u007f]/;

function validateValue(v, s, p, errs) {
  switch (s.type) {
    case 'string': {
      if (typeof v !== 'string') { errs.push(`${p} 必须是字符串`); return; }
      if (CONTROL_RE.test(v)) errs.push(`${p} 含控制字符`);
      if (s.maxLength != null && v.length > s.maxLength) errs.push(`${p} 过长（上限 ${s.maxLength} 字符）`);
      if (s.enum && !s.enum.includes(v)) errs.push(`${p} 只能是 ${s.enum.join(' / ')}`);
      if (s.pattern && !new RegExp(s.pattern).test(v)) errs.push(`${p} 格式不对（应匹配 ${s.pattern}）`);
      return;
    }
    case 'integer':
    case 'number': {
      if (typeof v !== 'number' || !Number.isFinite(v)) { errs.push(`${p} 必须是数字`); return; }
      if (s.type === 'integer' && !Number.isInteger(v)) { errs.push(`${p} 必须是整数`); return; }
      if (s.minimum != null && v < s.minimum) errs.push(`${p} 不能小于 ${s.minimum}`);
      if (s.maximum != null && v > s.maximum) errs.push(`${p} 不能大于 ${s.maximum}`);
      return;
    }
    case 'boolean':
      if (typeof v !== 'boolean') errs.push(`${p} 必须是布尔值`);
      return;
    case 'array': {
      if (!Array.isArray(v)) { errs.push(`${p} 必须是数组`); return; }
      if (s.maxItems != null && v.length > s.maxItems) errs.push(`${p} 元素过多（上限 ${s.maxItems}）`);
      if (s.items) v.forEach((x, i) => validateValue(x, s.items, `${p}[${i}]`, errs));
      return;
    }
    default:
  }
}

function validateArgs(tool, args) {
  if (args === null || typeof args !== 'object' || Array.isArray(args)) throw invalid('arguments 必须是对象');
  const schema = tool.inputSchema;
  const errs = [];
  for (const k of schema.required || []) {
    if (args[k] === undefined || args[k] === null) errs.push(`缺少必填参数 ${k}`);
  }
  for (const [k, v] of Object.entries(args)) {
    const s = schema.properties[k];
    if (!s) { errs.push(`未知参数 ${k}`); continue; }
    if (v === undefined || v === null) continue;
    validateValue(v, s, k, errs);
  }
  if (errs.length) throw invalid(`参数无效：${errs.join('；')}`);

  // 工具特有的规则
  if (tool.name === 'jw_page' && args.path !== undefined) {
    const p = args.path;
    if (!p.startsWith('/njlgdx/')) errs.push('path 必须以 /njlgdx/ 开头');
    if (p.includes('..')) errs.push('path 不能含 ..');
    if (/\s/.test(p)) errs.push('path 不能含空白字符');
    if (p.includes('\\') || p.includes('//') || /%2e|%2f|%5c|%00/i.test(p)) errs.push('path 含不允许的转义/分隔符');
  }
  if (tool.name === 'jw_open_app') {
    if (args.screenshot !== undefined && !path.isAbsolute(args.screenshot)) errs.push('screenshot 必须是绝对路径');
    if (args.deeplink !== undefined && !/^https?:\/\//i.test(args.deeplink)) errs.push('deeplink 必须是 http(s):// 链接');
  }
  if (tool.name === 'jw_xk_courses' || tool.name === 'jw_xk_enroll' || tool.name === 'jw_xk_drop') {
    const hasRound = ['round', 'jx0502zbid']
      .some((k) => typeof args[k] === 'string' && args[k].trim().length > 0);
    if (!hasRound) errs.push('至少需要提供 round 或 jx0502zbid 之一');
  }
  if (tool.name === 'jw_course_search') {
    const hasFilter = ['course', 'teacher', 'classroom', 'dept', 'studentDept', 'attribute']
      .some((k) => typeof args[k] === 'string' && args[k].trim().length > 0);
    if (!hasFilter) errs.push('至少需要提供 course / teacher / classroom / dept / studentDept / attribute 之一');
    if (args.weekStart != null && args.weekEnd != null && args.weekStart > args.weekEnd) {
      errs.push('weekStart 不能大于 weekEnd');
    }
    if (args.periodStart != null && args.periodEnd != null && args.periodStart > args.periodEnd) {
      errs.push('periodStart 不能大于 periodEnd');
    }
  }
  if (errs.length) throw invalid(`参数无效：${errs.join('；')}`);
}

// ───────────────────────── jw_status（纯只读，不读取任何密钥内容） ─────────────────────────

const STATUS_FILES = [
  { name: 'credential.json', role: 'credential', secret: true, advice: '缺失：运行 skill 的 scripts/setup.sh 写入凭据' },
  { name: 'cas-jar.txt', role: 'session', secret: true, advice: '缺失或过期：jw_refresh_login 重建 CAS 会话（有效期约 30 天）' },
  { name: 'jw-cookie.json', role: 'session', secret: true, advice: '缺失：jw_refresh_login 重建教务会话' },
  { name: 'auth-cache.json', role: 'cache', secret: true, advice: null },
  { name: 'grades-snapshot.json', role: 'cache', secret: true, advice: null },
  { name: 'zhtw-menu.json', role: 'cache', secret: true, advice: '缺失：首次查询会自动纯 HTTP 刷新，也可手动调 jw_zhtw_capture（无需浏览器）' },
  { name: 'exam-template.json', role: 'cache', secret: false, advice: null },
  { name: 'plan-cache.json', role: 'cache', secret: false, advice: null },
  { name: 'config.json', role: 'config', secret: false, advice: null },
];

function humanAge(sec) {
  if (sec < 90) return `${sec} 秒`;
  if (sec < 5400) return `${Math.round(sec / 60)} 分钟`;
  if (sec < 172800) return `${Math.round(sec / 3600)} 小时`;
  return `${Math.round(sec / 86400)} 天`;
}

function statFile(dir, spec) {
  const out = { name: spec.name, role: spec.role, exists: false };
  try {
    const st = fs.statSync(path.join(dir, spec.name));
    if (!st.isFile()) return out;
    const mode = st.mode & 0o777;
    const ageSeconds = Math.max(0, Math.round((Date.now() - st.mtimeMs) / 1000));
    Object.assign(out, {
      exists: true,
      mode: mode.toString(8).padStart(4, '0'),
      permsOk: spec.secret ? (mode & 0o077) === 0 : true,
      sizeBytes: st.size,
      modified: new Date(st.mtimeMs).toISOString(),
      ageSeconds,
      age: humanAge(ageSeconds),
    });
  } catch { /* 不存在 */ }
  return out;
}

function latestResult(prefix) {
  let files;
  try { files = fs.readdirSync(LOG_DIR); } catch { return null; }
  const re = new RegExp(`^${prefix}-\\d{4}-\\d{2}-\\d{2}\\.log$`);
  const latest = files.filter((f) => re.test(f)).sort().pop();
  if (!latest) return null;
  const file = path.join(LOG_DIR, latest);
  const info = { file: latest, result: null, resultLine: null, browserFallback: false };
  try {
    const st = fs.statSync(file);
    info.modified = new Date(st.mtimeMs).toISOString();
    info.age = humanAge(Math.max(0, Math.round((Date.now() - st.mtimeMs) / 1000)));
    const fd = fs.openSync(file, 'r');
    try {
      const len = Math.min(st.size, 65536);
      const buf = Buffer.alloc(len);
      fs.readSync(fd, buf, 0, len, st.size - len);
      const lines = buf.toString('utf8').split('\n');
      for (let i = lines.length - 1; i >= 0; i--) {
        const m = /RESULT=([A-Za-z_]+)/.exec(lines[i]);
        if (m) { info.result = m[1]; info.resultLine = lines[i].trim().slice(0, 200); break; }
      }
      if (!info.result) {
        for (let i = lines.length - 1; i >= 0; i--) {
          const m = /=== 结束（退出码 (\d+)） ===/.exec(lines[i]);
          if (m) {
            info.result = m[1] === '0' ? 'ok' : 'error';
            info.resultLine = lines[i].trim().slice(0, 200);
            break;
          }
        }
      }
      info.browserFallback = lines.some((l) => l.includes('获取: 浏览器'));
    } finally {
      fs.closeSync(fd);
    }
  } catch { /* 读不了就只报文件名 */ }
  return info;
}

async function jwStatus(args) {
  const issues = [];
  const hints = [];

  const scripts = {
    dir: SKILL,
    source: SCRIPTS.source,
    ok: SCRIPTS.ok,
    doctorAvailable: fs.existsSync(DOCTOR),
  };
  if (!SCRIPTS.ok) {
    scripts.tried = SCRIPTS.tried;
    issues.push('scripts_dir_not_found');
    hints.push('找不到脚本目录：设置 NJUST_JW_SCRIPTS 指向 skills/njust-campus-automation/scripts');
  } else {
    scripts.missing = ['fetch-jw-schedule.py', 'fetch-jw-data.py', 'fetch-zhtw.py', 'jw-capture.sh', 'capture-zhtw.sh', 'open-campus-app.sh', 'repair-sso.sh']
      .filter((f) => !fs.existsSync(path.join(SKILL, f)));
    if (scripts.missing.length) issues.push('scripts_incomplete');
  }

  const python = { path: PYTHON, exists: path.isAbsolute(PYTHON) ? fs.existsSync(PYTHON) : null, source: process.env.NJUST_PYTHON ? 'env:NJUST_PYTHON' : 'default' };
  if (python.exists === false) { issues.push('python_not_found'); hints.push(`Python 不存在：${PYTHON}（可设 NJUST_PYTHON）`); }

  const files = STATUS_FILES.map((f) => statFile(CONFIG_DIR, f));
  for (const [i, f] of files.entries()) {
    const spec = STATUS_FILES[i];
    if (!f.exists) {
      if (spec.advice) {
        if (spec.role === 'credential' || spec.name === 'jw-cookie.json') issues.push(`missing:${f.name}`);
        hints.push(`${f.name} ${spec.advice}`);
      }
    } else if (!f.permsOk) {
      issues.push(`permissions:${f.name}`);
      hints.push(`${f.name} 权限是 ${f.mode}，应为 0600：chmod 600 ~/.config/njust/${f.name}`);
    }
  }
  const jar = files.find((f) => f.name === 'cas-jar.txt');
  if (jar?.exists && jar.ageSeconds > 30 * 86400) { issues.push('stale:cas-jar.txt'); hints.push('cas-jar.txt 超过 30 天未更新，CASTGC 很可能已过期：jw_refresh_login'); }

  const logs = { dir: LOG_DIR, sync: latestResult('sync'), grades: latestResult('grades') };
  for (const [k, v] of Object.entries(logs)) {
    if (k === 'dir' || !v || !v.result) continue;
    if (['maintenance'].includes(v.result)) hints.push(`${k} 最近一次 RESULT=maintenance：学校系统维护中，等待恢复，别反复修复`);
    else if (['need_login', 'need_repair', 'error'].includes(v.result)) { issues.push(`${k}_result:${v.result}`); hints.push(`${k} 最近一次 RESULT=${v.result}`); }
    if (v.browserFallback) hints.push(`${k} 日志出现「获取: 浏览器」：HTTP 链路静默回退到了浏览器，建议排查`);
  }

  const out = {
    ok: issues.length === 0,
    server: { name: 'njust-jw', version: VERSION, node: process.version, platform: `${process.platform}-${process.arch}` },
    scripts,
    python,
    configDir: CONFIG_DIR,
    files,
    logs,
    issues,
    hints,
    note: '本工具只检查文件存在性/权限/时间，不读取任何凭据或令牌内容。',
  };

  if (args.probe) {
    if (!scripts.doctorAvailable) {
      out.probe = { ran: false, reason: `doctor.sh 不存在：${DOCTOR}` };
    } else {
      const r = await run(ZSH, [DOCTOR, '--json'], 90000);
      let parsed = null;
      try { parsed = JSON.parse(r.stdout); } catch { /* 非 JSON 则回显尾部 */ }
      out.probe = parsed
        ? { ran: true, exitCode: r.code, report: parsed }
        : { ran: true, exitCode: r.code, output: tail(r.stdout || r.stderr, 3000) };
    }
  }
  return out;
}

// ───────────────────────── 工具实现 ─────────────────────────

async function callTool(name, args) {
  if (name === 'jw_schedule') {
    const { data, log } = await fetchSchedule({ autoCapture: true });
    const courses = expandWeeks(data.courses || [], args.weeks);
    if (args.format === 'json') {
      return { count: courses.length, total: data.count, fetchedAt: data.fetchedAt, courses, log };
    }
    return { count: courses.length, total: data.count, fetchedAt: data.fetchedAt, text: formatText(courses, args.weeks), log };
  }

  if (name === 'jw_grades') {
    const extra = [];
    if (args.semester) extra.push('--semester', args.semester);
    if (args.course) extra.push('--course', args.course);
    const { data, log } = await fetchData('grades', extra);
    return {
      count: data.count,
      columns: data.columns,
      semesters: [...new Set((data.items || []).map((x) => x['开课学期']).filter(Boolean))],
      items: data.items,
      fetchedAt: data.fetchedAt,
      log,
    };
  }

  if (name === 'jw_exams') {
    const { data, log } = await fetchData('exams');
    return { count: data.count, columns: data.columns, items: data.items, fetchedAt: data.fetchedAt, log };
  }

  if (name === 'jw_profile') {
    const { data, log } = await fetchData('profile');
    return { profile: data.profile, fetchedAt: data.fetchedAt, log };
  }

  if (name === 'jw_modules') {
    const { data, log } = await fetchData('modules');
    return { count: data.count, modules: data.modules, fetchedAt: data.fetchedAt, log };
  }

  if (name === 'jw_plan') {
    const extra = [];
    if (args.semester) extra.push('--semester', args.semester);
    if (args.years) extra.push('--years', String(args.years));
    if (args.startYear) extra.push('--start-year', String(args.startYear));
    const { data, log } = await fetchData('plan', extra);
    const detail = !!args.detail;
    const terms = (data.terms || []).map((t) => ({
      semester: t.semester,
      count: t.count,
      credits: t.credits,
      courses: (t.courses || []).map((c) =>
        detail
          ? { code: c['课程编号'], name: c['课程名称'], credits: c['学分'], hours: c['总学时'], exam: c['考核方式'], dept: c['开课单位'] }
          : { name: c['课程名称'], credits: c['学分'] }),
    }));
    return {
      totalCourses: data.count,
      totalCredits: data.totalCredits,
      terms,
      emptyTerms: data.emptyTerms || [],
      fetchedAt: data.fetchedAt,
      log,
    };
  }

  if (name === 'jw_classrooms') {
    const extra = ['--week', String(args.week)];
    if (args.semester) extra.push('--semester', args.semester);
    if (args.campus) extra.push('--campus', args.campus);
    if (args.match) extra.push('--match', args.match);
    if (args.weekday) extra.push('--weekday', String(args.weekday));
    if (args.slot) extra.push('--slot', args.slot);
    const { data, log } = await fetchData('classrooms', extra);
    return {
      week: data.week,
      campus: data.campus,
      count: data.count,
      query: data.query,
      freeCount: data.freeCount,
      freeRooms: data.freeRooms,
      items: data.items,
      log,
    };
  }

  if (name === 'jw_xk_rounds') {
    const { data, log } = await fetchData('xk-rounds');
    return {
      hasOpenRound: data.hasOpenRound,
      count: data.count,
      formalCount: data.formalCount,
      preselectCount: data.preselectCount,
      formal: data.formal,
      preselect: data.preselect,
      notices: data.notices,
      fetchedAt: data.fetchedAt,
      log,
    };
  }

  if (name === 'jw_xk_courses') {
    const extra = [];
    if (args.round) extra.push('--round', args.round);
    if (args.jx0502zbid) extra.push('--zbid', args.jx0502zbid);
    if (args.jx0502id) extra.push('--xkid', args.jx0502id);
    if (args.xklb) extra.push('--xklb', args.xklb);
    if (args.course) extra.push('--course', args.course);
    if (args.teacher) extra.push('--teacher', args.teacher);
    if (args.classroom) extra.push('--classroom', args.classroom);
    if (args.onlyAvailable === true) extra.push('--only-available');
    if (args.onlyNoConflict === true) extra.push('--only-no-conflict');
    if (args.includeSelected === false) extra.push('--no-selected');
    if (args.limit != null) extra.push('--limit', String(args.limit));
    const { data, log } = await fetchData('xk-courses', extra);
    if (args.format === 'text') {
      return {
        round: data.round,
        blocked: !!data.blocked,
        notice: data.notice || '',
        totalAvailable: data.totalAvailable,
        totalMatched: data.totalMatched,
        count: data.count,
        conflictCount: data.conflictCount,
        selectedCount: data.selectedCount,
        text: formatXkCourses(data),
        fetchedAt: data.fetchedAt,
        log,
      };
    }
    return { ...data, log };
  }

  if (name === 'jw_xk_enroll' || name === 'jw_xk_drop') {
    const extra = ['--jx0404id', args.jx0404id];
    if (args.round) extra.push('--round', args.round);
    if (args.jx0502zbid) extra.push('--zbid', args.jx0502zbid);
    if (args.jx0502id) extra.push('--xkid', args.jx0502id);
    if (args.xklb) extra.push('--xklb', args.xklb);
    if (args.confirm === true) extra.push('--confirm');
    const kind = name === 'jw_xk_enroll' ? 'xk-enroll' : 'xk-drop';
    const { data, log } = await fetchData(kind, extra);
    return { ...data, log };
  }

  if (name === 'jw_course_search') {
    const extra = [];
    if (args.semester) extra.push('--semester', args.semester);
    if (args.course) extra.push('--course', args.course);
    if (args.teacher) extra.push('--teacher', args.teacher);
    if (args.classroom) extra.push('--classroom', args.classroom);
    if (args.dept) extra.push('--dept', args.dept);
    if (args.studentDept) extra.push('--student-dept', args.studentDept);
    if (args.attribute) extra.push('--attr', args.attribute);
    if (args.weekday != null) extra.push('--weekday', String(args.weekday));
    if (args.weekStart != null) extra.push('--week-start', String(args.weekStart));
    if (args.weekEnd != null) extra.push('--week-end', String(args.weekEnd));
    if (args.periodStart != null) extra.push('--period-start', String(args.periodStart));
    if (args.periodEnd != null) extra.push('--period-end', String(args.periodEnd));
    if (args.limit != null) extra.push('--limit', String(args.limit));
    if (args.checkConflicts !== false) extra.push('--check-conflicts');
    if (args.onlyNoConflict === true) extra.push('--only-no-conflict');
    const { data, log } = await fetchData('courses', extra);
    const meta = {
      semester: data.semester,
      totalMatched: data.totalMatched,
      count: data.count,
      conflictChecked: data.conflictChecked,
      conflictCount: data.conflictCount,
      ...(data.conflictCheckSkipped ? { conflictCheckSkipped: data.conflictCheckSkipped } : {}),
    };
    if (args.format === 'text') {
      return { ...meta, text: formatCourseSearch(data), fetchedAt: data.fetchedAt, log };
    }
    return { ...meta, items: data.items || [], fetchedAt: data.fetchedAt, log };
  }

  if (name === 'jw_page') {
    const extra = ['--path', args.path];
    if (args.method) extra.push('--method', args.method);
    if (args.data) extra.push('--data', args.data);
    const { data, log } = await fetchData('page', extra);
    return { path: data.path, title: data.title, tables: data.tables, links: data.links, text: data.text, log };
  }

  if (name === 'jw_refresh_login') {
    // 首选：纯 Python 自动登录（密码 → CAS → CASTGC → indexsso.jsp → 教务 session）
    ensureScript(AUTO_LOGIN);
    const a = await run(PYTHON, [AUTO_LOGIN, 'all', '--force'], 120000);
    if (a.code === 0) {
      return { ok: true, method: 'auto-login', message: tail(a.stderr || a.stdout) };
    }
    // 维护 / 网络问题换浏览器也没用，直接报
    if (a.code === 4 || a.code === 5 || a.timedOut) throw failFromRun(a, 'sso');
    // 兜底：打开浏览器（只有密码登录也被挡住时才走这条）
    if (NO_BROWSER() || !fs.existsSync(CAPTURE)) throw failFromRun(a, 'sso');
    const b = await run(ZSH, [CAPTURE, args.space || '南理工教务'], 130000);
    if (b.code !== 0) {
      const e = failFromRun(a, 'sso');
      e.detail = `自动登录：${e.detail || ''}\n浏览器回退（退出码 ${b.code}）：${tail(b.stderr || b.stdout, 600)}`;
      throw e;
    }
    return { ok: true, method: 'browser', message: tail(b.stdout) };
  }

  if (name === 'jw_clubs') {
    const mine = !!args.mine;
    const extra = [];
    if (!mine) {
      if (args.category) extra.push('--category', args.category);
      if (args.search) extra.push('--search', args.search);
    }
    const { data, table, log } = await fetchZhtw(mine ? 'my' : 'clubs', extra);
    let items = data.items || [];
    // 「我的社团」接口不吃过滤参数，这里在本地补
    if (mine) {
      const cat = String(args.category || '').trim();
      const kw = String(args.search || '').trim();
      if (cat) items = items.filter((r) => String(r['类别'] || '').includes(cat));
      if (kw) {
        const KEYS = ['名称', '指导单位', '负责人', '类别'];
        items = items.filter((r) => KEYS.some((k) => String(r[k] || '').includes(kw)));
      }
    }
    const byCategory = {};
    for (const r of items) {
      const k = r['类别'] || '未分类';
      byCategory[k] = (byCategory[k] || 0) + 1;
    }
    const out = { scope: mine ? 'my' : 'all', count: items.length, byCategory, items, log };
    // 本地过滤过就别再给未过滤的表格，免得对不上
    if (args.format === 'text' && (!mine || items.length === (data.items || []).length)) out.text = table;
    return out;
  }

  if (name === 'jw_activities') {
    const mine = !!args.mine;
    const status = String(args.status || (mine ? 'all' : 'zmz'));
    const extra = ['--status', status];
    if (args.search) extra.push('--search', args.search);
    const limit = Math.max(1, Math.min(100, args.limit || 20));
    extra.push('--limit', String(limit));
    const { data, table, log } = await fetchZhtw(mine ? 'my-activity' : 'activities', extra);
    const out = {
      scope: mine ? 'my' : 'all',
      status,
      statusLabel: ACTIVITY_STATUS[status],
      count: data.count,
      total: data.total,
      items: data.items || [],
      log,
    };
    if (args.format === 'text') out.text = table;
    return out;
  }

  if (name === 'jw_volunteer_hours') {
    const { data, table, log } = await fetchZhtw('hours');
    const out = { xuehao: data.xuehao, count: data.count, totalHours: data.totalHours, items: data.items || [], log };
    if (args.format === 'text') out.text = table;
    return out;
  }

  if (name === 'jw_zhtw_capture') {
    const readCache = () => {
      try {
        const cached = JSON.parse(fs.readFileSync(ZHTW_CACHE, 'utf8'));
        return Object.keys(cached.modules || {});
      } catch { return null; }
    };
    // 首选：纯 HTTP 刷新（/zhtw/ctx），不需要浏览器
    let httpFail = null;
    if (fs.existsSync(REFRESH_ZHTW)) {
      const h = await run(PYTHON, [REFRESH_ZHTW], 90000);
      if (h.code === 0) {
        const modules = readCache();
        return { ok: true, method: 'http', cache: ZHTW_CACHE, moduleCount: modules ? modules.length : null, modules, log: tail(h.stdout || h.stderr, 2000) };
      }
      if (h.code === 4 || h.code === 5 || h.timedOut) throw failFromRun(h, 'zhtw');
      httpFail = h;
    }
    // 兜底：浏览器抓取（仅在允许且脚本存在时）
    if (NO_BROWSER() || !fs.existsSync(CAPTURE_ZHTW)) {
      if (httpFail) throw failFromRun(httpFail, 'zhtw');
      ensureScript(REFRESH_ZHTW);
    }
    const r = await run(ZSH, [CAPTURE_ZHTW, args.space || '南理工课表同步'], 180000);
    if (r.code !== 0) throw failFromRun(r, 'capture');
    const modules = readCache();
    return { ok: true, method: 'browser', cache: ZHTW_CACHE, moduleCount: modules ? modules.length : null, modules, log: tail(r.stdout, 2000) };
  }

  if (name === 'jw_open_app') {
    ensureScript(OPEN_APP);
    // 脚本是纯位置参数：space app deeplink screenshot。只给 screenshot 时 deeplink 必须占位为 ''，
    // 否则 screenshot 会错位成 deeplink。
    const argv = [OPEN_APP, args.space || '南理工课表同步', args.app || '教务系统（师生端）'];
    if (args.deeplink || args.screenshot) argv.push(args.deeplink || '');
    if (args.screenshot) argv.push(args.screenshot);
    const r = await run(ZSH, argv, 150000);
    if (r.spawnError || r.timedOut) throw failFromRun(r, 'open');
    const out = r.stdout.trim();
    let data = null;
    const lastJson = out.split('\n').reverse().find((l) => l.trim().startsWith('{'));
    if (lastJson) { try { data = JSON.parse(lastJson); } catch { /* 非 JSON 行忽略 */ } }
    return {
      ok: r.code === 0 && (!data || (data.status !== 'needs_user_login' && data.status !== 'error')),
      exitCode: r.code,
      status: data?.status ?? null,
      space: data?.taskSpace ?? null,
      page: data?.page ?? null,
      screenshot: data?.screenshot ?? null,
      output: out.slice(-2000),
      log: tail(r.stderr),
    };
  }

  if (name === 'jw_repair_sso') {
    // 首选：纯 HTTP（CAS 密码登录 → 学工网关铸令牌），不需要浏览器
    if (fs.existsSync(AUTO_LOGIN) && fs.existsSync(MINT_XG)) {
      if (fs.existsSync(NCONFIG)) {
        const p = await run(PYTHON, [NCONFIG, 'probe-xg'], 20000);
        if (p.code === 4) return { ok: false, exitCode: 4, kind: 'maintenance', retryable: false, hint: '学校网关维护中（503），不要重试，稍后再查', output: '', log: tail(p.stderr) };
        if (p.code === 5) return { ok: false, exitCode: 5, kind: 'network_error', retryable: true, hint: '网络错误，稍后重试', output: '', log: tail(p.stderr) };
      }
      const a = await run(PYTHON, [AUTO_LOGIN, 'cas'], 120000);
      if (a.code === 4 || a.code === 5 || a.timedOut) throw failFromRun(a, 'sso');
      if (a.code === 0) {
        const m = await run(PYTHON, [MINT_XG, '--json'], 90000);
        if (m.code === 0) {
          return { ok: true, method: 'http', exitCode: 0, kind: 'ok', retryable: false, hint: '已通过纯 HTTP 重建 CAS 与学工令牌（无需浏览器）', output: tail(m.stdout, 1500), log: tail(a.stderr || m.stderr, 1500) };
        }
        if (m.code === 4 || m.code === 5 || m.timedOut) throw failFromRun(m, 'sso');
      }
      if (NO_BROWSER()) throw failFromRun(a.code === 0 ? { code: 3, stdout: '', stderr: '纯 HTTP 铸学工令牌失败' } : a, 'sso');
    }
    // 兜底：浏览器路径
    if (NO_BROWSER()) throw new ToolError('scripts_not_found', '纯 HTTP 自愈脚本缺失且已禁用浏览器（NJUST_NO_BROWSER=1）', { retryable: false });
    ensureScript(REPAIR_SSO);
    const r = await run(ZSH, [REPAIR_SSO, args.space || '南理工课表同步'], 150000);
    if (r.spawnError || r.timedOut) throw failFromRun(r, 'sso');
    const hint = {
      0: '已修好（浏览器兜底）',
      2: '需要人工介入（密码变更 / CAS 改版）',
      3: '其他失败',
      4: '学校网关维护中（503），不要重试，稍后再查',
      5: '网络错误，稍后重试',
    }[r.code] || null;
    return {
      ok: r.code === 0,
      method: 'browser',
      exitCode: r.code,
      kind: { 0: 'ok', 2: 'auth_failed', 3: 'script_error', 4: 'maintenance', 5: 'network_error' }[r.code] || 'script_error',
      retryable: r.code === 5,
      hint,
      output: tail(r.stdout, 2500),
      log: tail(r.stderr),
    };
  }

  if (name === 'jw_status') return jwStatus(args);

  throw new ToolError('unknown_tool', `未知工具：${name}`);
}

// ───────────────────────── JSON-RPC / MCP ─────────────────────────

const SUPPORTED_PROTOCOLS = ['2025-06-18', '2025-03-26', '2024-11-05'];

const INSTRUCTIONS =
  '南京理工大学教务系统（bkjw）：课表、成绩、考试安排、学籍、培养方案、空闲教室、功能菜单。' +
  '选课完整流程：先 jw_xk_rounds 看开放轮次 → jw_xk_courses 查可选课、实时余量与冲突 → jw_xk_enroll/jw_xk_drop 默认 confirm=false 预览 → 经用户明确确认具体教学班后才传 confirm=true 单次提交（严禁循环抢课或未确认退课）。' +
  'jw_course_search 可按条件查询全校课程课表并对比当前课表做冲突检测。' +
  '数据比「南理学工+」准确。登录态可用 jw_refresh_login 纯 HTTP 全自动重建，不需要浏览器。' +
  '另含智慧团委（zhtw）：jw_clubs 社团、jw_activities 志愿活动、jw_volunteer_hours 志愿时长；' +
  '智慧团委模块令牌与学工令牌均已支持纯 HTTP 自动刷新（jw_zhtw_capture / jw_repair_sso），查询失效时脚本会自愈，整条链路无需浏览器；设 NJUST_NO_BROWSER=1 可彻底禁用浏览器兜底。' +
  '排障先调 jw_status（纯只读自检：凭据/会话文件、权限、最近同步结果）。' +
  '错误是结构化 JSON：kind=auth_failed 提示 jw_refresh_login；kind=maintenance 表示学校维护中，不要重试或修复；kind=network_error 可稍后重试。' +
  '课表/考试→日历、成绩/培养方案→备忘录 的定时同步是 launchd 任务，由配套的 njust-campus-automation skill 负责' +
  '（scripts/setup.sh 首次配置、scripts/doctor.sh 全面诊断），不经过 MCP。';

function send(msg) {
  process.stdout.write(JSON.stringify(msg) + '\n');
}
function sendError(id, code, message) {
  send({ jsonrpc: '2.0', id: id ?? null, error: { code, message } });
}

function errorResult(e, tool) {
  let payload;
  if (e instanceof ToolError) {
    payload = {
      error: {
        kind: e.kind,
        message: e.message,
        ...(e.exitCode != null ? { exitCode: e.exitCode } : {}),
        ...(e.retryable != null ? { retryable: e.retryable } : {}),
        ...(e.hint ? { hint: e.hint } : {}),
        ...(e.detail ? { detail: e.detail } : {}),
        tool,
      },
    };
  } else {
    payload = { error: { kind: 'internal_error', message: String(e?.message || e), tool } };
  }
  return { content: [{ type: 'text', text: JSON.stringify(payload, null, 1) }], isError: true };
}

async function handle(msg) {
  if (msg === null || typeof msg !== 'object' || Array.isArray(msg)) {
    sendError(null, -32600, 'Invalid Request');
    return;
  }
  const { id, method, params } = msg;
  const hasId = id !== undefined && id !== null;

  if (typeof method !== 'string') {
    // 客户端发来的响应（有 result/error）直接忽略；其余是非法请求
    if ('result' in msg || 'error' in msg) return;
    sendError(hasId ? id : null, -32600, 'Invalid Request: missing method');
    return;
  }

  if (method === 'initialize') {
    const asked = params?.protocolVersion;
    send({
      jsonrpc: '2.0',
      id,
      result: {
        protocolVersion: SUPPORTED_PROTOCOLS.includes(asked) ? asked : SUPPORTED_PROTOCOLS[0],
        capabilities: { tools: { listChanged: false } },
        serverInfo: { name: 'njust-jw', title: '南理工教务 + 智慧团委', version: VERSION },
        instructions: INSTRUCTIONS,
      },
    });
    return;
  }

  if (method.startsWith('notifications/')) return;
  if (method === 'ping') { send({ jsonrpc: '2.0', id, result: {} }); return; }

  if (method === 'tools/list') {
    send({ jsonrpc: '2.0', id, result: { tools: TOOLS } });
    return;
  }

  if (method === 'tools/call') {
    const name = params?.name;
    if (typeof name !== 'string') { sendError(id, -32602, 'Invalid params: name 必须是字符串'); return; }
    const tool = TOOL_BY_NAME.get(name);
    if (!tool) { sendError(id, -32602, `Unknown tool: ${name}`); return; }
    try {
      const args = params.arguments ?? {};
      validateArgs(tool, args);
      const payload = await callTool(name, args);
      send({ jsonrpc: '2.0', id, result: { content: [{ type: 'text', text: JSON.stringify(payload, null, 1) }], isError: false } });
    } catch (e) {
      send({ jsonrpc: '2.0', id, result: errorResult(e, name) });
    }
    return;
  }

  if (hasId) sendError(id, -32601, `Method not found: ${method}`);
}

// ───────────────────────── 启动与收尾 ─────────────────────────

function cleanup() {
  for (const c of children) { try { c.kill('SIGKILL'); } catch { /* ignore */ } }
  for (const d of tempDirs) { try { fs.rmSync(d, { recursive: true, force: true }); } catch { /* ignore */ } }
}

let shuttingDown = false;
function shutdown(code = 0) {
  if (shuttingDown) return;
  shuttingDown = true;
  cleanup();
  process.exit(code);
}
process.on('SIGINT', () => shutdown(0));
process.on('SIGTERM', () => shutdown(0));
process.on('exit', cleanup);
process.stdout.on('error', (e) => { if (e.code === 'EPIPE') shutdown(0); });

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', (line) => {
  const t = line.trim();
  if (!t) return;
  let msg;
  try {
    msg = JSON.parse(t);
  } catch {
    sendError(null, -32700, 'Parse error');
    return;
  }
  handle(msg).catch((e) => {
    if (msg && msg.id !== undefined && msg.id !== null) sendError(msg.id, -32603, String(e?.message || e));
  });
});
