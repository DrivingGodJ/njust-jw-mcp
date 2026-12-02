#!/usr/bin/env node
/**
 * njust-jw — 南京理工大学「教务系统」MCP
 *
 * 数据源：bkjw.njust.edu.cn（强智科技，师生端）
 * 认证：纯 HTTP，复用 ~/.config/njust/jw-cookie.json 里的 JSESSIONID + MOD_AUTH_CAS
 *       失效时才用浏览器刷新一次（浏览器持有 CASTGC，打开即自动 SSO，通常不用输密码）
 *
 * 为什么用教务而不是「南理学工+」：学工接口会漏掉第 10 节（如 06-09 vs 教务的 06-10），
 * 且缺体育、通用英语、国防特色通识教育这类课。教务是准的。
 *
 * 覆盖范围（实测同一份 cookie 全通，不需要门户、不需要验证码）：
 *   课表 xskb_list / 成绩 cjcx_list / 考试 xsksap_list / 学籍 grxx/xsxx / 菜单 main.jsp
 *
 * 智慧团委（zhtw.njust.edu.cn）是另一套后台：CAS 换票后每个功能页还要带自己的 me 令牌。
 * 令牌只能借一次浏览器从 Pinia 里读出来（capture-zhtw.sh），之后长期复用。
 */

import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import readline from 'node:readline';
import { execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';

// 脚本目录优先级：环境变量 > 仓库自带 scripts/
const HERE = path.dirname(fileURLToPath(import.meta.url));
const SKILL = process.env.NJUST_JW_SCRIPTS || path.join(HERE, 'scripts');

const PYTHON = process.env.NJUST_PYTHON || '/usr/bin/python3';
const FETCH = path.join(SKILL, 'fetch-jw-schedule.py');
const FETCH_DATA = path.join(SKILL, 'fetch-jw-data.py');
const AUTO_LOGIN = path.join(SKILL, 'auto-login.py');
const CAPTURE = path.join(SKILL, 'jw-capture.sh');

// 智慧团委（zhtw.njust.edu.cn）
const FETCH_ZHTW = path.join(SKILL, 'fetch-zhtw.py');
const CAPTURE_ZHTW = path.join(SKILL, 'capture-zhtw.sh');
const ZHTW_CACHE = path.join(os.homedir(), '.config', 'njust', 'zhtw-menu.json');

// 交互式操作（从原 skill 收编）。注意：课表/考试/成绩/培养方案的定时同步走 launchd，
// 是 scripts/ 下独立运行的程序，不经过 MCP——那类活长期阻塞、要轮询日志，不适合做成 tool。
const OPEN_APP = path.join(SKILL, 'open-campus-app.sh');  // 打开任意校园应用
const REPAIR_SSO = path.join(SKILL, 'repair-sso.sh');     // 学工 SSO 自愈

const WD = ['一', '二', '三', '四', '五', '六', '日'];
const ACTIVITY_STATUS = { yrz: '预热中', zmz: '招募中', jxz: '进行中', yjs: '已结束', all: '全部' };

function run(cmd, args, timeout = 60000) {
  return new Promise((resolve) => {
    execFile(cmd, args, { timeout, maxBuffer: 8 * 1024 * 1024 }, (err, stdout, stderr) => {
      resolve({ code: err ? (err.code ?? 1) : 0, stdout: stdout || '', stderr: stderr || '' });
    });
  });
}

async function fetchSchedule({ autoCapture = true } = {}) {
  const out = path.join(os.tmpdir(), `jw-${process.pid}-${Date.now()}.json`);
  const args = [FETCH, '--out', out];
  if (autoCapture) args.push('--auto-capture');
  const r = await run(PYTHON, args, 120000);
  if (r.code !== 0) {
    const msg = (r.stderr || r.stdout || '').trim() || `退出码 ${r.code}`;
    throw new Error(msg);
  }
  const data = JSON.parse(fs.readFileSync(out, 'utf8'));
  try { fs.unlinkSync(out); } catch {}
  return { data, log: r.stderr.trim() };
}

async function fetchData(kind, extraArgs = [], autoCapture = true) {
  const out = path.join(os.tmpdir(), `jw-${kind}-${process.pid}-${Date.now()}.json`);
  const args = [FETCH_DATA, kind, '--out', out, ...extraArgs];
  if (autoCapture) args.push('--auto-capture');
  const r = await run(PYTHON, args, 120000);
  if (r.code !== 0) {
    const msg = (r.stderr || r.stdout || '').trim() || `退出码 ${r.code}`;
    throw new Error(msg);
  }
  const data = JSON.parse(fs.readFileSync(out, 'utf8'));
  try { fs.unlinkSync(out); } catch {}
  return { data, log: r.stderr.trim() };
}

/**
 * 智慧团委客户端。注意这不是同一个后台：
 *   - 每个功能页在菜单里都自带一个 `me`（base64 uuid），请求必须带 `?.me=<该模块的 me>`；
 *     只带登录会话一律返回 {"code":-99,"msg":"您没有权限操作！"}。
 *   - 两批接口分页参数名不同：社团/组织那批用 pageIndex/pageSize，志愿活动那批用 page/limit。
 * 脚本本身负责这些，这里只管调。
 */
async function fetchZhtw(cmd, extraArgs = []) {
  const out = path.join(os.tmpdir(), `zhtw-${cmd}-${process.pid}-${Date.now()}.json`);
  const args = [FETCH_ZHTW, cmd, '--json', out, ...extraArgs];
  const r = await run(PYTHON, args, 120000);
  if (r.code !== 0) {
    const msg = (r.stderr || r.stdout || '').trim() || `退出码 ${r.code}`;
    throw new Error(msg);
  }
  let data;
  try {
    data = JSON.parse(fs.readFileSync(out, 'utf8'));
  } finally {
    try { fs.unlinkSync(out); } catch {}
  }
  // 脚本会先把人类可读表格打到 stdout，最后一行是「已写入 xxx」，这里去掉
  const table = r.stdout.split('\n').filter((l) => !l.startsWith('已写入')).join('\n').trim();
  return { data, table, log: r.stderr.trim() };
}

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

const TOOLS = [
  {
    name: 'jw_schedule',
    description:
      '抓取南理工教务系统（bkjw）本学期课表。返回课程名、星期、节次、起止周、教师、教室。' +
      '教务数据比「南理学工+」准（学工会漏第 10 节、缺体育/英语等课）。',
    inputSchema: {
      type: 'object',
      properties: {
        weeks: {
          type: 'array',
          items: { type: 'number' },
          description: '只看指定周次，如 [13,14]。省略则返回全学期。',
        },
        format: {
          type: 'string',
          enum: ['text', 'json'],
          description: 'text 适合人看，json 适合后续处理。默认 text。',
        },
      },
      additionalProperties: false,
    },
  },
  {
    name: 'jw_grades',
    description:
      '查询南理工教务系统的课程成绩。返回开课学期、课程编号、课程名、成绩、学分、课程性质等。' +
      '可按学期或课程名过滤。',
    inputSchema: {
      type: 'object',
      properties: {
        semester: { type: 'string', description: '开课学期，如 "2027-2028-1"。省略则返回全部学期。' },
        course: { type: 'string', description: '课程名称关键词，模糊匹配。' },
      },
      additionalProperties: false,
    },
  },
  {
    name: 'jw_exams',
    description: '查询南理工教务系统的考试安排。返回考试场次、课程、考试时间、考场、座位号。',
    inputSchema: { type: 'object', properties: {}, additionalProperties: false },
  },
  {
    name: 'jw_profile',
    description:
      '读取南理工教务系统里的学籍卡片：院系、专业、班级、学号、姓名、性别、入学日期、政治面貌等。' +
      '身份证号/电话等敏感字段已打码。',
    inputSchema: { type: 'object', properties: {}, additionalProperties: false },
  },
  {
    name: 'jw_modules',
    description:
      '列出教务系统当前账号可用的全部功能菜单及其路径。想接入新功能时先用它看有哪些模块，' +
      '再决定抓哪一页。',
    inputSchema: { type: 'object', properties: {}, additionalProperties: false },
  },
  {
    name: 'jw_plan',
    description:
      '查询培养方案 / 执行计划里每个学期的课程和学分。默认按学籍的入学年份推 4 个学年、逐学期列出课程清单与学分小计。' +
      '只问某一学期就传 semester。注意学校官方的「专业培养方案」文档只编到大二下，而执行计划排到大四，两者会差一两门未排课。',
    inputSchema: {
      type: 'object',
      properties: {
        semester: {
          type: 'string',
          description: '只查这一个学期，如 "2027-2028-1"。省略则查从入学年起 years 个学年。',
        },
        years: { type: 'number', description: '查几个学年，默认 4。' },
        startYear: { type: 'number', description: '起始学年，如 2026。省略则按学籍卡片里的入学日期自动判断。' },
        detail: {
          type: 'boolean',
          description: 'true 返回课程编号/学时/考核方式/开课单位等完整字段；默认只给课程名和学分。',
        },
      },
      additionalProperties: false,
    },
  },
  {
    name: 'jw_classrooms',
    description:
      '查全校性教室课表 / 空闲教室。返回每个教室的占用格子；指定 weekday + slot 时额外返回该时段空闲的教室列表。' +
      'slot 取值：010203（1-3节）/0405/0607/080910/111213。',
    inputSchema: {
      type: 'object',
      properties: {
        week: { type: 'number', description: '周次，如 13。必填。' },
        semester: { type: 'string', description: '学年学期，省略则按当前日期推算。' },
        campus: { type: 'string', enum: ['4y', '01'], description: '4y=江阴校区（默认），01=孝陵卫。' },
        match: { type: 'string', description: '只保留教室名含该关键词的，如「致真」。' },
        weekday: { type: 'number', description: '1-7，查某天是否有空教室。' },
        slot: { type: 'string', description: '010203/0405/0607/080910/111213。' },
      },
      required: ['week'],
      additionalProperties: false,
    },
  },
  {
    name: 'jw_page',
    description:
      '通用入口：抓教务系统任意站内页面（必须 /njlgdx/ 开头），返回标题、表格、页面内链接和正文摘要。' +
      '想接入新功能先用 jw_modules 或本工具看有哪些模块，再用它取数据。',
    inputSchema: {
      type: 'object',
      properties: {
        path: { type: 'string', description: '站内路径，如 /njlgdx/pyfa/zxjh_query_find' },
        method: { type: 'string', enum: ['GET', 'POST'], description: '默认 GET。' },
        data: { type: 'string', description: 'POST 表单，形如 a=1&b=2。' },
      },
      required: ['path'],
      additionalProperties: false,
    },
  },
  {
    name: 'jw_refresh_login',
    description:
      '重建教务登录态。默认走纯 HTTP 自动登录：用 credential.json 里的账号密码登录 CAS，' +
      '拿 CASTGC（30 天），再经 indexsso.jsp 换到教务 session，全程不开浏览器、不需要验证码，约 3-4 秒。' +
      '只有自动登录失败时才回退到打开浏览器抓 cookie。',
    inputSchema: {
      type: 'object',
      properties: {
        space: { type: 'string', description: '仅在回退浏览器时使用的 ego 任务空间名，默认「南理工教务」' },
      },
      additionalProperties: false,
    },
  },
  {
    name: 'jw_clubs',
    description:
      '智慧团委：查社团。默认返回全校社团名单（81 个，含类别、指导单位、负责人、人数）；' +
      'mine=true 返回「我加入的社团」。可按类别（思想政治 / 学术科技 / 创新创业 / 文化体育 / 志愿公益）或关键词过滤。' +
      '注意：这不是教务系统，数据来自 zhtw.njust.edu.cn。',
    inputSchema: {
      type: 'object',
      properties: {
        mine: { type: 'boolean', description: '只看我加入的社团，默认 false（全校）' },
        category: { type: 'string', description: '类别过滤，如「学术科技」' },
        search: { type: 'string', description: '关键词，匹配名称 / 指导单位 / 负责人 / 类别' },
        format: { type: 'string', enum: ['json', 'text'], description: '默认 json；text 额外返回对齐表格' },
      },
      additionalProperties: false,
    },
  },
  {
    name: 'jw_activities',
    description:
      '智慧团委：查志愿活动。默认查「招募中」（zmz）；status 可选 yrz 预热中 / zmz 招募中 / jxz 进行中 / yjs 已结束 / all 全部。' +
      'mine=true 返回我报名或已参加的活动。全库共 6444 个，按状态 + 关键词收窄再查。',
    inputSchema: {
      type: 'object',
      properties: {
        status: { type: 'string', enum: ['yrz', 'zmz', 'jxz', 'yjs', 'all'], description: '默认 zmz；mine 时默认 all' },
        mine: { type: 'boolean', description: '只看我报名 / 已参加的活动，默认 false' },
        search: { type: 'string', description: '项目名称关键词' },
        limit: { type: 'number', description: '返回条数，默认 20，上限 100' },
        format: { type: 'string', enum: ['json', 'text'], description: '默认 json；text 额外返回对齐表格' },
      },
      additionalProperties: false,
    },
  },
  {
    name: 'jw_volunteer_hours',
    description:
      '智慧团委：查我的志愿时长。逐条给出活动名、服务小时数、审核状态、认定时间，并附合计小时数。',
    inputSchema: {
      type: 'object',
      properties: {
        format: { type: 'string', enum: ['json', 'text'], description: '默认 json；text 额外返回对齐表格' },
      },
      additionalProperties: false,
    },
  },
  {
    name: 'jw_zhtw_capture',
    description:
      '重抓智慧团委的模块令牌（每个功能页的 me 参数，缓存在 ~/.config/njust/zhtw-menu.json）。' +
      '首次使用、换设备、或 jw_clubs / jw_activities 报「缓存里没有 xx 的令牌」时跑一次。' +
      '纯 HTTP 无法自动发现这些令牌，必须借一次浏览器读页面状态，约 10 秒。',
    inputSchema: {
      type: 'object',
      properties: {
        space: { type: 'string', description: 'ego 任务空间名，默认「南理工课表同步」' },
      },
      additionalProperties: false,
    },
  },
  {
    name: 'jw_open_app',
    description:
      '在 ego lite 里打开任意校园应用（复用已登录的 SSO，不再逐页点菜单）。可指定深层链接，也可截图。' +
      '返回 JSON 含 status / taskSpace / page，status 为 needs_user_login 时需要人工登录一次。',
    inputSchema: {
      type: 'object',
      properties: {
        space: { type: 'string', description: 'ego 任务空间名，默认「南理工课表同步」' },
        app: { type: 'string', description: '校园应用名，默认「教务系统（师生端）」' },
        deeplink: { type: 'string', description: '可选深层链接，进入应用后再跳转' },
        screenshot: { type: 'string', description: '可选的绝对路径，进入后截图到该位置' },
      },
      additionalProperties: false,
    },
  },
  {
    name: 'jw_repair_sso',
    description:
      '学工（xg）SSO 自愈：用密码链路重建 CASTGC 再注入浏览器，避免每天人工在 ego lite 点一次登录。' +
      '课表同步报 need_login 时用它。约 45 秒。',
    inputSchema: {
      type: 'object',
      properties: {
        space: { type: 'string', description: 'ego 任务空间名，默认「南理工课表同步」' },
      },
      additionalProperties: false,
    },
  },
];

async function callTool(name, args) {
  if (name === 'jw_schedule') {
    const { data, log } = await fetchSchedule({ autoCapture: true });
    const courses = expandWeeks(data.courses || [], args.weeks);
    if (args.format === 'json') {
      return {
        count: courses.length,
        total: data.count,
        fetchedAt: data.fetchedAt,
        courses,
        log,
      };
    }
    return {
      count: courses.length,
      total: data.count,
      fetchedAt: data.fetchedAt,
      text: formatText(courses, args.weeks),
      log,
    };
  }

  if (name === 'jw_grades') {
    const extra = [];
    if (args.semester) extra.push('--semester', String(args.semester));
    if (args.course) extra.push('--course', String(args.course));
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
    if (args.semester) extra.push('--semester', String(args.semester));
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
          ? {
              code: c['课程编号'],
              name: c['课程名称'],
              credits: c['学分'],
              hours: c['总学时'],
              exam: c['考核方式'],
              dept: c['开课单位'],
            }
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
    if (args.semester) extra.push('--semester', String(args.semester));
    if (args.campus) extra.push('--campus', String(args.campus));
    if (args.match) extra.push('--match', String(args.match));
    if (args.weekday) extra.push('--weekday', String(args.weekday));
    if (args.slot) extra.push('--slot', String(args.slot));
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

  if (name === 'jw_page') {
    const extra = ['--path', String(args.path)];
    if (args.method) extra.push('--method', String(args.method));
    if (args.data) extra.push('--data', String(args.data));
    const { data, log } = await fetchData('page', extra);
    return {
      path: data.path,
      title: data.title,
      tables: data.tables,
      links: data.links,
      text: data.text,
      log,
    };
  }

  if (name === 'jw_refresh_login') {
    // 首选：纯 Python 自动登录（密码 → CAS → CASTGC → indexsso.jsp → 教务 session）
    const a = await run(PYTHON, [AUTO_LOGIN, 'all', '--force'], 120000);
    if (a.code === 0) {
      return { ok: true, method: 'auto-login', message: (a.stderr || a.stdout || '').trim() };
    }
    // 兜底：打开浏览器（只有密码登录也被挡住时才走这条）
    const b = await run(CAPTURE, [args.space || '南理工教务'], 130000);
    if (b.code !== 0) throw new Error((a.stderr || b.stderr || b.stdout || '刷新失败').trim());
    return { ok: true, method: 'browser', message: (b.stdout || '').trim() };
  }

  if (name === 'jw_clubs') {
    const mine = !!args.mine;
    const extra = [];
    if (!mine) {
      if (args.category) extra.push('--category', String(args.category));
      if (args.search) extra.push('--search', String(args.search));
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
    const out = {
      scope: mine ? 'my' : 'all',
      count: items.length,
      byCategory,
      items,
      log,
    };
    // 本地过滤过就别再给未过滤的表格，免得对不上
    if (args.format === 'text' && (!mine || items.length === (data.items || []).length)) out.text = table;
    return out;
  }

  if (name === 'jw_activities') {
    const mine = !!args.mine;
    const status = String(args.status || (mine ? 'all' : 'zmz'));
    if (!ACTIVITY_STATUS[status]) {
      throw new Error(`status 只能是 ${Object.keys(ACTIVITY_STATUS).join(' / ')}`);
    }
    const extra = ['--status', status];
    if (args.search) extra.push('--search', String(args.search));
    const limit = Math.max(1, Math.min(100, Number(args.limit) || 20));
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
    const out = {
      xuehao: data.xuehao,
      count: data.count,
      totalHours: data.totalHours,
      items: data.items || [],
      log,
    };
    if (args.format === 'text') out.text = table;
    return out;
  }

  if (name === 'jw_zhtw_capture') {
    const r = await run(CAPTURE_ZHTW, [args.space || '南理工课表同步'], 180000);
    if (r.code !== 0) throw new Error((r.stderr || r.stdout || '抓取失败').trim());
    let modules = null;
    try {
      const cached = JSON.parse(fs.readFileSync(ZHTW_CACHE, 'utf8'));
      modules = Object.keys(cached.modules || {});
    } catch {}
    return {
      ok: true,
      cache: ZHTW_CACHE,
      moduleCount: modules ? modules.length : null,
      modules,
      log: (r.stdout || '').trim().slice(-2000),
    };
  }

  if (name === 'jw_open_app') {
    const argv = [
      OPEN_APP,
      args.space || '南理工课表同步',
      args.app || '教务系统（师生端）',
    ];
    if (args.deeplink) argv.push(String(args.deeplink));
    if (args.screenshot) argv.push(String(args.screenshot));
    const r = await run('/bin/zsh', argv, 150000);
    const out = (r.stdout || '').trim();
    let data = null;
    const lastJson = out.split('\n').reverse().find((l) => l.trim().startsWith('{'));
    if (lastJson) { try { data = JSON.parse(lastJson); } catch {} }
    return {
      ok: r.code === 0 && (!data || data.status !== 'needs_user_login'),
      exitCode: r.code,
      status: data?.status ?? null,
      space: data?.taskSpace ?? null,
      page: data?.page ?? null,
      screenshot: data?.screenshot ?? null,
      output: out.slice(-2000),
      log: r.stderr.trim(),
    };
  }

  if (name === 'jw_repair_sso') {
    const r = await run('/bin/zsh', [REPAIR_SSO, args.space || '南理工课表同步'], 150000);
    return {
      ok: r.code === 0,
      exitCode: r.code,
      hint: { 0: '已修好', 2: '需要人工介入（密码变更 / CAS 改版）', 3: '其他失败' }[r.code] || null,
      output: (r.stdout || '').trim().slice(-2500),
      log: r.stderr.trim(),
    };
  }

  throw new Error(`未知工具：${name}`);
}

function send(msg) {
  process.stdout.write(JSON.stringify(msg) + '\n');
}

async function handle(msg) {
  const { id, method, params } = msg;

  if (method === 'initialize') {
    send({
      jsonrpc: '2.0',
      id,
      result: {
        protocolVersion: params?.protocolVersion || '2025-06-18',
        capabilities: { tools: {} },
        serverInfo: { name: 'njust-jw', version: '1.5.1' },
        instructions:
          '南京理工大学教务系统（bkjw）：课表、成绩、考试安排、学籍、功能菜单。' +
          '数据比「南理学工+」准确。登录态可用 jw_refresh_login 纯 HTTP 全自动重建，不需要浏览器。' +
          '另含智慧团委（zhtw）：jw_clubs 社团、jw_activities 志愿活动、jw_volunteer_hours 志愿时长；' +
          '智慧团委的模块令牌纯 HTTP 拿不到，首次使用先调 jw_zhtw_capture。' +
          '课表/考试的日历同步、成绩与培养方案的备忘录同步是 launchd 定时任务（scripts/ 下独立程序），' +
          '不经过 MCP；需要它们跑，用 launchctl kickstart 对应的 label。',
      },
    });
    return;
  }

  if (method === 'notifications/initialized' || method === 'notifications/cancelled') return;
  if (method === 'ping') { send({ jsonrpc: '2.0', id, result: {} }); return; }

  if (method === 'tools/list') {
    send({ jsonrpc: '2.0', id, result: { tools: TOOLS } });
    return;
  }

  if (method === 'tools/call') {
    const name = params?.name;
    const args = params?.arguments || {};
    try {
      const payload = await callTool(name, args);
      send({
        jsonrpc: '2.0',
        id,
        result: { content: [{ type: 'text', text: JSON.stringify(payload, null, 1) }], isError: false },
      });
    } catch (e) {
      send({
        jsonrpc: '2.0',
        id,
        result: { content: [{ type: 'text', text: String(e?.message || e) }], isError: true },
      });
    }
    return;
  }

  if (id !== undefined) {
    send({ jsonrpc: '2.0', id, error: { code: -32601, message: `Method not found: ${method}` } });
  }
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', (line) => {
  const t = line.trim();
  if (!t) return;
  let msg;
  try { msg = JSON.parse(t); } catch { return; }
  handle(msg).catch((e) => {
    if (msg.id !== undefined) {
      send({ jsonrpc: '2.0', id: msg.id, error: { code: -32603, message: String(e?.message || e) } });
    }
  });
});
