---
name: njust-campus-automation
description: 南京理工大学（NJUST）校园自动化的配置、运维与排障。当用户要做 南理工课表同步（课表/考试→iCloud 日历 CalendarBridge/EventKit）、成绩巡检（→苹果备忘录）、培养方案备忘录、launchd 定时任务（install-launchd.sh / install-grades-launchd.sh）、学工(xg)/教务(bkjw)/智慧团委(zhtw) 认证配置与失败排障、首次配置 setup.sh、体检 doctor.sh、RESULT=need_repair/maintenance/network、学工网关 503、「获取: 浏览器」隐性降级、备忘录 -10004 时使用。English - set up, schedule, health-check and troubleshoot NJUST timetable→Calendar sync, grade watcher→Notes, degree-plan note, launchd jobs, CAS/SSO auth. 纯查询（课表/成绩/考试/空闲教室/社团/志愿时长）请直接用 njust-jw MCP 工具，不需要本 skill。
---

# 南理工校园自动化（njust-campus-automation）

本 skill 自包含：`scripts/`（全部脚本）、`references/`（深度文档）、`data/*.json.example`（本地数据模板）。路径均相对本 skill 根目录。

## 1. Skill 与 MCP 的分工

| | MCP（`njust-jw`，仓库 `mcp/`） | 本 Skill |
|---|---|---|
| 职责 | **问**：课表、成绩、考试、学籍、培养方案、空闲教室、选课轮次、全校课程检索与冲突检查、社团、志愿时长；交互式操作 | **跑**：无人值守同步（日历 / 备忘录）、launchd 定时、首次配置、体检排障 |
| 触发 | 用户随问随答 | 用户要「配置 / 定时 / 同步 / 修好」 |
| 特点 | 秒级、21 个 tool（v2.2.0，写操作须二次确认） | 有副作用、耗时、不适合阻塞会话 |

规则：
- 用户只想**查**东西 → 用 MCP 工具（如 `jw_schedule`），别跑脚本。
- 排障**先调 MCP `jw_status`**（纯只读、零网络：文件权限、最近日志 `RESULT=`、是否隐性降级）；没有 MCP 时跑 `scripts/doctor.sh`。
- 定时同步**不做成 MCP tool**（曾做过，阻塞会话且要轮询日志，已撤）。别把它改回去。

## 2. 首次配置

```bash
scripts/setup.sh --check     # 先只读看缺什么（不改任何文件）
scripts/setup.sh             # 交互式配置
```

`setup.sh` 完成：写 `~/.config/njust/credential.json`（学号 + 密码，0600）和 `~/.config/njust/config.json`（0600，非机密：`termStart` / `calendar` / `egoSpace` …）→ 用 `data/*.json.example` 初始化缺失的 `data/*.json` → 检查 `~/Applications/CalendarBridge.app` → 打印 MCP 配置片段。

要点：
- **密码只经交互式静默输入或 `NJUST_PASSWORD` 环境变量**，不要作为命令行参数，不要回显。非交互：`setup.sh --non-interactive --student-no <学号> --term-start <YYYY-MM-DD> [--calendar <名>] [--ego-space <名>] [--data-dir <路径>]`。
- **每学期必改 `termStart`**（第 1 周周一，默认 `2026-08-24`），周次推算全靠它。`config.json` 全部键见 [HANDBOOK](references/HANDBOOK.md) 「`config.json`」一节；环境变量优先于 `config.json`。
- `data/` 目录解析：`$NJUST_DATA_DIR` → 本 skill 的 `data/`（有真实 `*.json` 才用）→ 仓库根 `data/` → `~/.config/njust/data`。模板只是 `*.json.example`，真实 `data/*.json` 含课程/教师/教室，**不进仓库**。

| `data/` 文件 | 作用 | 生成 |
|---|---|---|
| `extra_courses.json` | 仅在回退学工/浏览器路径时补齐教务独有课（体育 / 通用英语 / 国防通识）；主源走教务 `bkjw` 时不加载 | `scripts/refresh-extra-courses.sh`（已弃用） |
| `exclusions.json` | 已调课 / 取消的课（见 §4，主源与回退均生效） | 手写 |
| `study_hall.json` | 自定义时段，默认 `[]`（主源与回退均始终生效） | `scripts/build-study-hall.py`（**非用户要求别跑**） |

安装定时（都支持 `--dry-run` 预览、`--status` 只读查看；未知参数会被拒绝）：

```bash
scripts/install-launchd.sh               # 课表 + 考试 → 日历，每小时整点（RunAtLoad 登录补跑）
scripts/install-grades-launchd.sh        # 成绩巡检 → 备忘录，每天 08:00（可传 7 30）
scripts/uninstall-launchd.sh [--grades|--all] [--purge] [--dry-run|--status]   # 卸载 / 预览 / 只读查状态；日历数据不动
```

- 标签前缀默认 `com.$(id -un)`（`NJUST_LAUNCHD_PREFIX` 可覆盖）→ `<prefix>.njust-schedule-sync` / `<prefix>.njust-grades-sync`。
- **受限环境（Agent 沙箱）里 `launchctl bootstrap` 会报 `Bootstrap failed: 5`**：plist 已写好但不生效，让用户在本机终端执行 `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/<prefix>.njust-schedule-sync.plist`。**绝不能「先 bootout 再 bootstrap」**——bootout 成功而 bootstrap 失败会把在跑的任务卸掉装不回去（`install-launchd.sh` 已内置探测，别删）。
- **不要为了读 `--help` 去运行 uninstall/install 类脚本**，用 `--dry-run` / `--status`。
- 立刻跑一次：`launchctl kickstart -k gui/$(id -u)/<prefix>.njust-schedule-sync`（成绩任务同理）。
- 日志：`~/Library/Logs/njust-schedule-sync/sync-YYYY-MM-DD.log`、`grades-YYYY-MM-DD.log`；课表日志末行必有 `RESULT=…`。

> **纯 HTTP 自愈（无需浏览器）**：学工令牌失效时 `run-daily.sh` / `capture-auth.sh` / `capture-exam.sh` / `fetch-schedule-http.py` / `sync-exams.py` / `fetch-exam-xg.py` 一律先跑 `mint-xg-token.py`（CASTGC 失效自带 `auto-login.py cas`，三步握手并同步刷新 `auth-cache.json` 与 `exam-template.json`），失败才回退 ego 浏览器；智慧团委令牌由 `refresh-zhtw-menu.py`（`POST /zhtw/ctx`）刷新，`fetch-zhtw.py` 失效时自动调用一次。`NJUST_NO_BROWSER=1` 彻底禁用浏览器兜底。日志出现「纯 HTTP 自愈成功」即正常。学工网关令牌失效表现为 302 到 `error.njust.edu.cn`，脚本按认证失效（退出码 2）处理而不是误判维护。

## 3. 体检与排障决策树

```bash
scripts/doctor.sh [--offline] [--json]     # 只读；overall = ok | warn | maintenance
```

doctor 检查依赖、`~/.config/njust/*` 权限与新鲜度（不读内容）、CAS / bkjw / 学工网关 / zhtw 连通性、launchd、最近日志、`data/*.json` 合法性。

**脚本统一退出码**（`fetch-*.py` / `auto-login.py` / `sync-*.py` / `repair-sso.sh` / MCP 错误同口径）：

| 码 | 含义 | 该做 | 不该做 |
|---|---|---|---|
| `0` | 成功（含无变化） | — | — |
| `2` | 认证失效（401/403、业务码非 0） | `jw_refresh_login` / `scripts/auto-login.py all`；学工侧走 `repair-sso.sh` | — |
| `3` | 其他失败 | 读日志堆栈 | — |
| `4` | **学校维护 / 网关 5xx / 空数据** | **等**；`run-daily.sh` 自带 2h 冷却 | 别 `repair_sso`、别重捕 token、别重跑、别改日历、别清快照 |
| `5` | **网络层故障**（TLS 被掐、超时、DNS） | 等下个整点；查代理 / DNS | 别碰 SSO |

`RESULT=` 取值：`nochange` / `updated`（正常）· `need_repair`（认证失效，上游自愈）· `need_login`（SSO 过期，需人工登录一次门户）· `maintenance` · `network` · `error`。`maintenance` / `network` 按「正常跳过」，退出 0、不弹失败通知。

**决策树**：

1. 最新 `sync-*.log` 的 `RESULT=`：
   - `nochange|updated` → 正常。正常日志应为 `获取: 教务课表（纯 HTTP，无浏览器）`（若教务不可用走学工兜底会记录 `获取: 学工回退（...）`）。再 `grep "获取: 浏览器"` 日志：出现就是**隐性降级**（纯 HTTP 路径失效却被浏览器兜底掩盖）。降级时先 `scripts/auto-login.py all`，若仍走学工则再 `scripts/capture-auth.sh` + `scripts/capture-exam.sh` 重捕网关 token。
   - `maintenance` → 学校侧。课表与考试均**优先走教务（`bkjw`）纯 HTTP，学工（`xg`）仅作回退**；只有**教务与学工双双不可用**（5xx / 维护页 / 空数据）时才触发 `maintenance`，**学工单侧 503/404 不会阻塞课表与考试同步**。确认：`scripts/doctor.sh` 看各端状态。**什么都别修，等学校**；成绩巡检同样走教务；恢复后下个整点自动继续，或 `scripts/run-daily.sh --force` 验证。
   - `network` → 网络层。TCP 通但 TLS 被掐、`SSL`/`EOF`/`Connection refused`/`timed out` 都算。先查下面的 DNS / 代理坑，不要动 SSO。
   - `need_repair` → 认证失效。若同时 xg 网关 503，其实是 `maintenance`（脚本会先探测）；否则 `scripts/repair-sso.sh`（密码→CASTGC→注入浏览器），再重捕 token，再 `scripts/run-daily.sh --force`。
   - `need_login` → 让用户在 ego lite 里手动登录门户一次，再 `--force`。密码登录被拒也走这里；**不要绕验证码**。
   - `error` → 读日志；不确定先 `doctor.sh`。
2. 成绩巡检另看 `grades-*.log`；教务认证失效用 `scripts/auto-login.py all`（约 3 秒）。
3. `doctor` 报权限过宽（如 `plan-cache.json 0644`）→ `chmod 600 ~/.config/njust/<file>`。

**DNS / 代理坑**（诊断常被带偏）：Tailscale 接管系统 DNS（`100.100.100.100`）可能给出垃圾解析；Clash TUN 劫持所有 53 端口查询；老门户 `i.njust.edu.cn` 已 NXDOMAIN，**脚本不用它**，别当故障。shell 里有透明代理环境变量时，调本机 API（如 `127.0.0.1:9097`）必须 `curl --noproxy '*'`。

**ego lite（浏览器侧）v2 规则**：`const t = await taskSpace("南理工课表同步"); const page = await t.page(label);`——`task` 不是全局变量；任务空间被用户接管（`Control of this task space is with the user`）时**不要抢回**；截图前 `open -a "ego lite"`；选页用有合法 label 的（脚本 `okLabel`），别用 `tabs[0].label`；`ego-browser nodejs` 子进程不继承 shell 环境变量（参数写进临时 JS 的 `config` 常量）；退出码不可靠，以输出文件 mtime 判成败。稳定形态每空间 2 个标签（门户 + 课表页）。

## 4. 日历与备忘录运维规则

**日历**（走 `CalendarBridge.app` / EventKit，默认通过仓库自包含的 `scripts/cb.sh` 调用，兜底回退旧 WorkBuddy `cb.sh`，**不用 AppleScript / CalDAV**；沙箱进程可直接写）：

- **改动范围纪律**（用户明确要求：「不要改日历的其他部分，我会自己加减」）：只改被要求的内容。
  - 只改某门课 → `--only-course <课名>`（可重复）；只改某周 → `--weeks` 传窄范围。
  - `--sync` 跨度 > 4 周脚本**拒绝执行**，需 `--only-course` 或 `--wide`；全学期对齐要先征得用户同意。
  - **历史冻结**：`--sync` 默认不动今天之前的事件，确需回填才加 `--include-past`。
  - 只增改删映射 `~/.config/njust/schedule-event-map.json` 里记录的事件，用户自己加的日程绝不碰。
  - 动手前先 `--dry-run` 预览「会增/改/删什么」，给用户看再执行。
- **`--extra` 仅在回退学工/浏览器路径需要**：主源走教务（`bkjw`）时 `sync-week.sh` **不传** `data/extra_courses.json`（只加载 `data/study_hall.json` 与 `data/exclusions.json`）；仅当回退到学工（`xg`）或浏览器路径时才需带上 `extra_courses.json` 补齐学工缺失的课，否则在学工口径下会被当「多余」删掉（同一课时以 `--extra` 为准）。教务 / 学工出现分歧且需走学工口径时：重抓两份 → `scripts/build-jw-diff.py`（只增不改）→ 同步。
- **自定义事件 / 排除**：`data/exclusions.json` 规则 `{"courseName": "…", "weekday": "5", "note": "…"}`（`courseName` 必填精确匹配；可选 `weekday`、`classPeriod`、`classroom`、`week`）。用户手删了**今天及以后**的 `njust-` 事件，下次同步会写回，要永久删就写进 `exclusions.json`。删自定义事件：清空对应 `data/*.json` → 手删日历条目 → 从 `schedule-event-map.json` 移除 uid → `run-daily.sh --force` 验证「新增 0」。
- 学工课表数据**不是每天变**（可能批量补全），`unique=` 条数突变时先全量 diff 给用户看，别直接同步。调课口径系统里没有，最终要问用户。

**备忘录**：
- Notes 写入用 `osascript`，沙箱进程必报 **`-10004`**（TCC 按进程管）。只有 **launchd 拉起的进程**有 AppleEvent 权限。
- 临时写备忘录：把脚本放进 `~/.config/njust/pending-hook.sh`（`chmod +x`），然后 `launchctl kickstart -k gui/$(id -u)/<prefix>.njust-grades-sync`；`run-grades.sh` 先跑它再改名 `.done`。
- 成绩：`scripts/run-grades.sh [--force|--dry-run]`；`scripts/sync-grades.py --init`（只建快照）/ `--check-notes`（测写权限）。培养方案：`scripts/sync-plan-note.py [--refresh] [--dry-run --html <路径>]`，固定写一条「南理工培养方案」。
- `osascript` 未授权时**会挂住不报错**，调用必须带超时；`display notification` 不需要该权限。

## 5. 安全与隐私

- `~/.config/njust/` 下 `credential.json`、`cas-jar.txt`、`jw-cookie.json`、`auth-cache.json`、`zhtw-menu.json`、`exam-template.json`、`grades-snapshot.json` 一律 **`chmod 600`**；`doctor.sh` / `jw_status` 会报过宽权限。
- **绝不在回复、日志、stdout、commit 里输出**密码、`CASTGC`、`H-Zove-Token`、cookie、完整学号 / 身份证。调试只打印头名与长度。唯一允许落盘 token 的位置是 `~/.config/njust/auth-cache.json`（0600）。
- 本仓库是**公开仓库**：不提交凭据 / cookie / 真实学号 / Apple ID / `data/*.json`；脚本里不硬编码用户名（launchd 前缀用 `com.$(id -un)`）。提交前 `python3 -m unittest discover -s tests` 会扫描 PII。
- 登录只代表访问能力，**不代表授权**静默提交选课、退课、缴费等写操作。`v2.2.0` 的 `jw_xk_rounds` / `jw_xk_courses` / `jw_course_search` 严格只读；`jw_xk_enroll` 与 `jw_xk_drop` 强制两段式确认（默认 `confirm=false` 仅预览，必须经用户明确点头确认具体教学班后才可传 `confirm=true` 单次提交）——**不做并发抢课、不绕过验证码、不静默选课 / 退课**。zhtw 的报名 / 审核按钮不要碰。
- 不绕验证码；出现验证码 / 扫码 / 短信时交还用户（ego-browser 控制权交接流程）。

## 6. 深度参考（按需读取）

| 想了解 | 看 |
|---|---|
| 全部脚本用法、launchd 细节、维护 / 网络分级、教务其它模块、zhtw、`--extra` 语义、校历与节次表 | [references/HANDBOOK.md](references/HANDBOOK.md) |
| CAS 密码加密、强智空 `action` 表单、学期下拉不全、36 列教室网格 | [references/NOTES.md](references/NOTES.md) |
| 课表 ↔ 日历字段映射、UID 幂等、节次时间表（历史文档，现行链路以 HANDBOOK 为准） | [references/schedule-and-calendar.md](references/schedule-and-calendar.md) |
| MCP tool 参数与错误格式 | 仓库 `mcp/README.md` |
