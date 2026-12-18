**简体中文** | [English](README.en.md)

# 南理工教务 MCP + 校园自动化 Skill

把南京理工大学教务系统（bkjw）、学工系统（xg）和智慧团委（zhtw）接进 AI 客户端。仓库里并排放着两个**可以独立使用**的模块：

| 模块 | 干什么 | 适合谁 |
| --- | --- | --- |
| [`mcp/`](mcp/) — **MCP Server**（16 个 tool） | 查询与交互：课表、成绩、考试、学籍、培养方案、空闲教室、社团、志愿时长，一句中文就能问出来 | 任何支持 MCP 的客户端（Claude Desktop、Antigravity、Codex、WorkBuddy…） |
| [`skills/njust-campus-automation/`](skills/njust-campus-automation/) — **Automation Skill** | 自动化：课表 + 考试 → iCloud 日历、成绩 / 培养方案 → 备忘录、launchd 定时、`setup.sh` 首次配置、`doctor.sh` 体检排障 | 想「装好就不管」的 macOS 用户，以及维护这套系统的 AI / 开发者 |

> **分工**：MCP 管「问」（查询、交互式操作，随问随答）；Skill 管「跑」（无人值守、有副作用、耗时的定时同步，以及配置与排障）。定时同步**不**包成 MCP tool——曾经包过，实测会阻塞会话、还得轮询日志，所以撤掉了。

## 目录结构

```text
njust-jw-mcp/
├── mcp/                              # MCP Server v2.0.0
│   ├── index.mjs                     # 16 个 tool，纯 HTTP 登录，stdio 传输
│   ├── package.json
│   └── README.md                     # tool 参数、错误格式、各客户端配置
├── skills/
│   └── njust-campus-automation/      # 自包含的 Agent Skill
│       ├── SKILL.md                  # 入口：分工、首次配置、排障决策树、运维规则
│       ├── scripts/                  # 全部脚本（setup.sh、doctor.sh、run-daily.sh…）
│       ├── references/               # 深度文档（HANDBOOK、NOTES、日历同步）
│       └── data/*.json.example       # 本地数据模板；真实 data/*.json 已 gitignore
├── scripts -> skills/njust-campus-automation/scripts   # 兼容软链接
├── docs/                             # 旧文档路径的跳转页，内容在 references/
├── tests/
├── index.mjs                         # 兼容垫片：import './mcp/index.mjs'
├── README.md / README.en.md
└── package.json
```

两个模块共享同一套凭据目录 `~/.config/njust/`，但互相不依赖：MCP 只需要 `scripts/` 里的取数脚本；Skill 自带全部脚本，没有 MCP 也能跑。

## 装上之后，能这样问（MCP）

| 你说 | 它做的事 |
| --- | --- |
| 「我这周有哪些课」 | 拉本学期课表，按星期分组列出节次、教室、教师 |
| 「下周一下午的课还在吗」 | 按周次筛选，只回那一门 |
| 「我这学期多少学分」 | 读培养方案执行计划，逐学期给出课程清单与学分小计 |
| 「高数考了多少分」 | 查成绩，支持按学期、课程名过滤 |
| 「下周三下午哪有空教室」 | 查全校教室占用，返回该时段空闲的教室 |
| 「我期末考试在哪考」 | 查考试安排：时间、考场、座位号 |

课表返回的样子（省略部分）：

```text
周三：
  01-05  数据结构  [13周]  A楼302
周一：
  04-05  线性代数  [13,14,15,16周]  B楼108
  06-10  数据结构  [14周]  A楼302
```

## 不需要浏览器，也不用反复输密码

学校的统一身份认证每次登录都要一个动态 salt，密码还得在浏览器里加密。这个项目把那一整套搬到了命令行：

1. 从登录页取出 `pwdEncryptSalt`，用 `AES-128-CBC` 在本地加密「64 位随机串 + 密码」；
2. 换到 CAS 的 `CASTGC`（勾了 30 天免登录）；
3. 再经教务的 `indexsso.jsp` 换成教务会话。

全程纯 HTTP，约 3–4 秒，没有验证码。会话过期时工具会自己重建，你只会看到一次多等两秒。

## 快速开始

**依赖**：Node.js 18+、`python3`（macOS 自带）、`openssl`（系统自带）。Skill 的日历 / 备忘录部分仅支持 macOS。

```bash
git clone https://github.com/DrivingGodJ/njust-jw-mcp.git
cd njust-jw-mcp
```

### 1. 配凭据（两个模块都要）

最省事：跑 Skill 的首次配置向导，它会交互式写入凭据、检查依赖、按需生成 `data/*.json`：

```bash
./skills/njust-campus-automation/scripts/setup.sh
```

或者手动写（只存在你本机，权限 600）：

```bash
mkdir -p ~/.config/njust
cat > ~/.config/njust/credential.json <<'EOF'
{ "studentNo": "你的学号", "password": "统一身份认证密码" }
EOF
chmod 600 ~/.config/njust/credential.json
```

### 2. 安装 MCP Server

在客户端里注册（以 `~/.workbuddy/mcp.json` 为例，Claude Desktop 用 `claude_desktop_config.json`，Antigravity 用 `~/.gemini/config/mcp_config.json`，字段同为 `mcpServers`）：

```json
{
  "mcpServers": {
    "njust-jw": {
      "command": "node",
      "args": ["/绝对路径/njust-jw-mcp/mcp/index.mjs"]
    }
  }
}
```

Codex（`~/.codex/config.toml`）：

```toml
[mcp_servers.njust-jw]
command = "node"
args = ["/绝对路径/njust-jw-mcp/mcp/index.mjs"]
```

旧配置里写的 `/绝对路径/njust-jw-mcp/index.mjs` 仍然有效（根目录是兼容垫片）。注册后重开客户端，问一句「我这周有什么课」，或直接调 `jw_status` 自检。

**可选环境变量**：`NJUST_JW_SCRIPTS`（覆盖脚本目录，默认自动探测）、`NJUST_PYTHON`（指定 python 解释器）。更多细节见 [`mcp/README.md`](mcp/README.md)。

### 3. 安装 Skill

Skill 是一个自包含目录（`SKILL.md` + `scripts/` + `references/` + `data/`）。把 `skills/njust-campus-automation` **软链接**（推荐，`git pull` 即更新）或复制到你的 AI 客户端的 skills 目录：

```bash
SRC="$PWD/skills/njust-campus-automation"

# Antigravity
mkdir -p ~/.gemini/antigravity/skills && ln -s "$SRC" ~/.gemini/antigravity/skills/njust-campus-automation
# Claude Code
mkdir -p ~/.claude/skills && ln -s "$SRC" ~/.claude/skills/njust-campus-automation
# Codex
mkdir -p ~/.codex/skills && ln -s "$SRC" ~/.codex/skills/njust-campus-automation
# WorkBuddy
mkdir -p ~/.workbuddy/skills && ln -s "$SRC" ~/.workbuddy/skills/njust-campus-automation
```

> 各客户端的 skills 目录位置可能随版本变化，以其文档为准。只装在你实际使用的那一个即可。

装好后对 AI 说「帮我配置南理工课表同步」，它会按 `SKILL.md` 里的流程执行；也可以自己跑：

```bash
./skills/njust-campus-automation/scripts/doctor.sh        # 体检：凭据、会话、网络、学校系统状态
./skills/njust-campus-automation/scripts/install-launchd.sh          # 课表 + 考试 → 日历，每小时整点
./skills/njust-campus-automation/scripts/install-grades-launchd.sh   # 成绩巡检 → 备忘录，每天 08:00
```

## MCP 工具一览（16 个）

| 工具 | 作用 |
| --- | --- |
| `jw_schedule` | 本学期课表，可按周次筛选，输出文本或 JSON |
| `jw_grades` | 课程成绩，可按学期、课程名过滤 |
| `jw_exams` | 考试安排：场次、时间、考场、座位号 |
| `jw_profile` | 学籍卡片（身份证、电话等打码） |
| `jw_plan` | 培养方案 / 执行计划，逐学期课程与学分 |
| `jw_classrooms` | 全校教室占用，可查某天某时段空闲教室 |
| `jw_modules` | 当前账号可用的功能菜单，接新功能前先看它 |
| `jw_page` | 通用站内页面抓取（路径限 `/njlgdx/` 开头），返回标题、表格、链接、正文 |
| `jw_refresh_login` | 重建登录态（自动登录失败才回退浏览器） |
| `jw_clubs` | 智慧团委：全校社团 / 我的社团，可按类别、关键词过滤 |
| `jw_activities` | 智慧团委：志愿活动，按状态（招募中 / 进行中 / 已结束）查询 |
| `jw_volunteer_hours` | 智慧团委：我的志愿时长（逐活动 + 合计） |
| `jw_zhtw_capture` | 纯 HTTP 刷新智慧团委模块令牌（`/zhtw/ctx`，无需浏览器；查询时失效也会自动刷新） |
| `jw_open_app` | 在 ego lite 里打开任意校园应用，复用已登录 SSO |
| `jw_repair_sso` | 学工自愈：纯 HTTP 重建 CASTGC 并重铸学工令牌（无需浏览器，浏览器仅兜底） |
| `jw_status` | **纯只读、零网络**的本地自检：凭据与缓存文件权限、最近日志的 `RESULT=`、是否静默回退浏览器；`probe: true` 时额外调 `doctor.sh --json` |

所有 tool 都带 MCP `annotations`；失败时返回结构化错误（`auth_failed` / `maintenance` / `network_error` …），参数与错误格式见 [`mcp/README.md`](mcp/README.md)。

## Skill：自动化与运维

「课表 + 考试 → iCloud 日历」「成绩 → 备忘录」「培养方案 → 备忘录」是**独立程序**，由 launchd 触发，与 MCP 无关。

| 任务 | 程序 | 日志 |
| --- | --- | --- |
| 课表 + 考试 → 日历 | `scripts/run-daily.sh` | `~/Library/Logs/njust-schedule-sync/sync-*.log` |
| 成绩巡检 → 备忘录 | `scripts/run-grades.sh` | `~/Library/Logs/njust-schedule-sync/grades-*.log` |

想立刻跑一次：

```bash
launchctl kickstart -k gui/$(id -u)/com.$(id -un).njust-schedule-sync
launchctl kickstart -k gui/$(id -u)/com.$(id -un).njust-grades-sync
```

每次同步日志末行必有 `RESULT=nochange|updated|need_login|need_repair|maintenance|network|error`，其中 `maintenance`（学校系统维护）和 `network`（网络层故障）按「正常跳过」处理，不会误触发自愈。

两条路径的权限模型不同，改脚本时值得知道：

| 目标 | 通道 | 沙箱进程能否直接写 |
| --- | --- | --- |
| iCloud 日历 | `~/Applications/CalendarBridge.app`（已授权的 EventKit 桥） | ✅ 可以 |
| Apple 备忘录 | `osascript` | ❌ 被 TCC 拦（`-10004`） |

写备忘录必须有 AppleEvent 权限，只有 launchd 启起来的进程才有。要临时写一条，把脚本丢进 `~/.config/njust/pending-hook.sh` 再 `kickstart` 上面那个 grades 任务，`run-grades.sh` 会先跑它、跑完改名 `.done`。

### 本机数据 `data/`

`data/*.json` 含课程名、教师、教室，**不进仓库**；Skill 里只有 `*.json.example` 模板。`setup.sh` 会帮你生成，也可手动：

| 文件 | 内容 | 怎么来 |
| --- | --- | --- |
| `data/extra_courses.json` | 仅在回退学工/浏览器路径时补齐教务独有课（体育、通用英语、国防通识等）；主源走教务 `bkjw` 时不加载 | `scripts/refresh-extra-courses.sh`（已弃用） |
| `data/study_hall.json` | 晚自习这类自定义时段，默认空（主源与回退均始终生效） | `scripts/build-study-hall.py` |
| `data/exclusions.json` | 手工排除的课程（如某周已取消的课，主源与回退均始终生效） | 手写，格式见 `*.json.example` 与 [参考手册](skills/njust-campus-automation/references/HANDBOOK.md) |

缺文件不影响其它功能——`sync-week.sh` 对每个文件都有 `[ -f ]` 判断，缺了就跳过。

### 智慧团委（社团 / 志愿）

`bkjw` 和 `zhtw` 是两套后台。`zhtw.njust.edu.cn` 的每个功能页在菜单里都带一个自己的 `me`（base64 uuid），接口必须带 `?.me=<该模块的 me>` 才被认，只带登录会话一律返回 `{"code":-99,"msg":"您没有权限操作！"}`。

这些令牌现在可以纯 HTTP 自动刷新：`POST /zhtw/ctx` 返回菜单，脚本按前端规则提取（MCP 里是 `jw_zhtw_capture`，命令行是 `scripts/refresh-zhtw-menu.py`，约 3 秒）；查询遇到令牌失效时 `fetch-zhtw.py` 会自动刷新一次。`scripts/capture-zhtw.sh`（借浏览器读 Pinia）仅在接口改版时兜底。抓到后写进 `~/.config/njust/zhtw-menu.json`（600）。`me` 是「用户 + 模块」维度的长期令牌，**跨会话稳定**，只有改密码或权限调整后才需要重抓。

两批接口的分页参数名不一样，放 body 会被静默忽略、永远回第 1 页：社团那批用 query `pageIndex`/`pageSize`，志愿活动那批用 `page`/`limit`。脚本里已经处理好了。

## 一些边界

- **非官方项目**。用的是教务系统面向学生的公开页面与接口，学校升级可能让它失效，届时需要跟着改。
- **学校侧故障不是 bug**。课表与考试同步现已优先走教务系统（`bkjw`），学工网关（`xg.njust.edu.cn/gateway/...`）偶尔 503/404 时不会影响教务主源与成绩巡检；只有教务与学工双双不可用（或仅走学工的链路受影响）时，工具才会标成 `maintenance` 而不是反复重试，详见 Skill 里的排障决策树。
- **只在你本机运行**。数据不经过任何服务器，也不会被上传；MCP 服务器只做「取回并结构化」。
- **凭据是明文的**。`credential.json` 权限 600，但内容没加密。介意的话把它放进钥匙串或磁盘加密卷，再加个开机解锁的包装脚本。
- **只用自己的账号**。别借给别人跑，学校侧看到的是同一个会话。
- **公开仓库纪律**。不要提交凭据、cookie、真实学号、Apple ID；`data/*.json` 已在 `.gitignore` 里。
- 身份证号、准考证号在 `jw_profile` 里已做打码处理，但这只是减少误展示，不改变数据本身在你本机的性质。

## 进一步了解

| 想了解什么 | 去哪里看 |
| --- | --- |
| MCP 的 tool 参数、错误格式、客户端配置 | [`mcp/README.md`](mcp/README.md) |
| Skill 入口：分工、首次配置、排障决策树 | [`SKILL.md`](skills/njust-campus-automation/SKILL.md) |
| 完整操作手册：两条定时任务、退出码语义、TCC 坑、各类脚本 | [HANDBOOK](skills/njust-campus-automation/references/HANDBOOK.md) |
| 踩过的坑：CAS 加密细节、强智表单陷阱、学期下拉不全 | [技术笔记](skills/njust-campus-automation/references/NOTES.md) |
| 日历字段映射与幂等策略 | [日历同步](skills/njust-campus-automation/references/schedule-and-calendar.md) |
| 问题反馈 | [Issues](https://github.com/DrivingGodJ/njust-jw-mcp/issues) |

MIT License。校内系统的接口细节随学校版本变化，欢迎提 issue 补充你遇到的差异。
