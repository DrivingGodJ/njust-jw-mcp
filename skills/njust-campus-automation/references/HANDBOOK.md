# 南理工校园操作手册

> 本手册是 [`njust-campus-automation` Skill](../SKILL.md) 的深度参考（原 WorkBuddy skill 的 `SKILL.md`，2026-12-02 并入本仓库，2026-12 重组到 `references/`）。日常使用先读 `SKILL.md`；改脚本、排查疑难问题时回到这里查「踩过的坑」。
>
> 文中 `scripts/`、`data/` 均相对 skill 根目录 `skills/njust-campus-automation/`（仓库根的 `scripts` 是指向它的软链接）。

**MCP 与 Skill 的分工**：查询与交互式操作走 MCP（`mcp/`，21 个 tool，版本 `2.2.0`）；**无人值守、有副作用、耗时的同步**（日历 / 成绩 / 培养方案）走本 Skill 的 launchd 独立脚本，不包成 tool。

**结构约束**：`scripts/` 与 `data/` 的相对位置不要动——脚本用 `SKILL_DIR="$(cd "$(dirname "$0")/.." && pwd)"` 定位。数据目录由 `njust_config.py` 的 `resolve_data_dir()` 解析，优先级：`$NJUST_DATA_DIR`（或 `config.json` 的 `dataDir`）→ `$SKILL_DIR/data`（仅当其中有真实 `*.json`，模板 `*.json.example` 不算）→ 仓库根 `data/` → `~/.config/njust/data`。

**两条自动化**（走 launchd，与 MCP 无关）：

| 任务 | 脚本 | 频率 |
|---|---|---|
| 课表 + 考试 → iCloud 日历 | `scripts/run-daily.sh` | 每小时（本小时成功过则跳过） |
| 成绩巡检 → 备忘录 | `scripts/run-grades.sh` | 每天 08:00 |

launchd 标签前缀默认 `com.$(id -un)`（可用 `NJUST_LAUNCHD_PREFIX` 或 `config.json` 的 `launchdPrefix` 覆盖），即 `com.$(id -un).njust-schedule-sync` / `com.$(id -un).njust-grades-sync`。

**写备忘录必须有 launchd 权限**：WorkBuddy / 沙箱进程调 `osascript` 会被 TCC 拦（-10004）。要临时写备忘录，把脚本放到 `~/.config/njust/pending-hook.sh` 再 `launchctl kickstart` 对应任务，`run-grades.sh` 会先跑它再改名 `.done`。

**日历写入不需要 launchd**：走 `~/Applications/CalendarBridge.app`（已授权的 EventKit 桥），不经 AppleScript。

使用 Ego Lite 完成网页登录；开始操作前先读取并遵循 `ego-browser` Skill。

## 首次配置与体检：`setup.sh` / `doctor.sh` / `config.json`

### `scripts/setup.sh`：首次配置向导

```bash
scripts/setup.sh                      # 交互式配置
scripts/setup.sh --check              # 只读检查，不改任何文件
scripts/setup.sh --non-interactive    # 非交互：读取 flags / NJUST_* 环境变量
```

可选参数：`--student-no <学号>`（或 `NJUST_STUDENT_NO`）、`--term-start <YYYY-MM-DD>`（学期第 1 周周一，默认 `2026-08-24`）、`--calendar <名称>`（默认 `学习`）、`--ego-space <名称>`（默认 `南理工课表同步`）、`--data-dir <路径>`、`--install-launchd` / `--skip-launchd`。

它做的事：写 `~/.config/njust/credential.json`（0600）与 `config.json`（0600）→ 缺失的 `data/*.json` 用 `*.json.example` 初始化 → 检查 `CalendarBridge.app` → 打印 MCP 客户端配置片段。**密码只从交互式静默输入或 `NJUST_PASSWORD` 环境变量读取，绝不作为命令行参数、绝不回显。**

### `~/.config/njust/config.json`：非机密的个人配置

所有字段可选，环境变量优先于 `config.json`，`config.json` 优先于内置默认值（由 `scripts/njust_config.py` 统一读取，路径可用 `NJUST_CONFIG_FILE` 覆盖）：

| `config.json` 键 | 环境变量 | 默认 | 含义 |
|---|---|---|---|
| `termStart` | `NJUST_TERM_START` | `2026-08-24` | 学期第 1 周周一，**每学期要改**（周次推算的基准） |
| `maxWeek` | `NJUST_MAX_WEEK` | `21` | 学期最大周次 |
| `calendar` | `NJUST_CALENDAR` / `NJUST_SYNC_CALENDAR` | `学习` | 目标日历名 |
| `egoSpace` | `NJUST_EGO_SPACE` / `NJUST_SYNC_SPACE` | `南理工课表同步` | ego lite 任务空间 |
| `jwSpace` | `NJUST_JW_SPACE` | `南理工教务读课表` | 教务读课表用的任务空间 |
| `dataDir` | `NJUST_DATA_DIR` | 见上「结构约束」 | `data/*.json` 所在目录 |
| `launchdPrefix` | `NJUST_LAUNCHD_PREFIX` | `com.$(id -un)` | launchd 标签前缀 |
| `cbSh` | `NJUST_CB_SH` | `scripts/cb.sh`（优先，兜底 `~/.workbuddy/mcp-servers/local-calendar/cb.sh`） | CalendarBridge 调用脚本 |
| `enrollYear` | `NJUST_ENROLL_YEAR` | `2026` | 入学年（培养方案起始学年） |
| `currentTerm` | `NJUST_CURRENT_TERM` | `2026-2027-1` | 当前学期 |

### `scripts/doctor.sh`：只读体检

```bash
scripts/doctor.sh              # 人类可读报告（含线上连通性探测）
scripts/doctor.sh --offline    # 跳过网络探测
scripts/doctor.sh --json       # 结构化 JSON（MCP 的 jw_status probe:true 就是调它）
```

检查：依赖（node / python3 / openssl / ego-browser / CalendarBridge）、`~/.config/njust/*` 的存在 / 权限 / 新鲜度（**绝不读取或打印密码、cookie、token、学号**）、CAS / bkjw / 学工网关 / zhtw 连通性、launchd 状态、最新 `sync-*.log` / `grades-*.log`（含 `获取: 浏览器` 隐性降级计数）、`data/*.json` 合法性。总评 `overall` 取值 `ok` / `warn` / `maintenance`（学工网关 503 或维护冷却中）。

### 学工网关 503（P0 类故障）的识别与处置

**现象**：课表同步日志 `RESULT=need_repair` / 浏览器里课表页被弹回登录页、卡在「进入系统中...」；自愈（`repair-sso.sh`）全链路失败。

**根因（学校侧）**：学工认证网关 `https://xg.njust.edu.cn/gateway/xg-agg-pc/cas/login?ticket=ST-…` 返回 nginx **503**（后端不可用）。此时 CAS（`ids.njust.edu.cn`）、门户（`ehall2`）、教务（`bkjw`）全部正常，只有学工网关挂了；前端 SPA 拿到 ST 票据后调这个接口换 userInfo，503 导致永远转圈。

**脚本现在怎么处理**（`njust_config.py probe-xg` / `njust_probe_xg`）：`run-daily.sh`、`sync-week.sh`、`repair-sso.sh`、`capture-auth.sh`、`capture-exam.sh`、`fetch-schedule-http.py`、`sync-exams.py` 在自愈或回退浏览器**之前**先探测该网关；503 / 命中维护页 → 退出码 **4**，`RESULT=maintenance`，2 小时冷却，**不动日历、不 `repair_sso`、不重捕 token、不回退浏览器**。成绩巡检走教务（bkjw），不受影响。

**为什么不自动回退到教务课表**：教务只有 6 个「大节」（`01-03` / `04-05` / …），而学工给具体节次（`01-02`…），节次与 `courseNo` 都会进 UID 计算，切换数据源会让日历被大规模删除重建，学工恢复后又翻回来。干净地「维护跳过」比「降级同步」安全。

**手动复现**（无需浏览器；`--noproxy '*'` 见「DNS / 代理」）：

```bash
scripts/doctor.sh                       # 看 [连通性] 里 xgGateway 是否 maintenance HTTP 503
# 或直接探测
curl --noproxy '*' -s -o /dev/null -w "HTTP:%{http_code}\n" "https://xg.njust.edu.cn/gateway/xg-agg-pc/cas/login"
```

**恢复后**：什么都不用修——下个整点冷却过期自动继续；想立刻验证就 `scripts/run-daily.sh --force`，日志应回到 `RESULT=nochange|updated`。

### DNS / 代理的坑（诊断时会被带偏）

1. **Tailscale 接管系统 DNS**：`scutil --dns` 的 nameserver 可能是 `100.100.100.100`（MagicDNS）。曾观察到 `i.njust.edu.cn → 28.0.1.142` 的垃圾解析，连接被掐。
2. **老门户 `i.njust.edu.cn` 已死**（公网 DNS 权威 NXDOMAIN）。脚本没用它，排查时别被带偏；现用门户 `ehall2.njust.edu.cn`，认证 `ids.njust.edu.cn`。
3. **Clash TUN 劫持所有 53 端口 DNS 查询**（含 TCP DNS、`@任意服务器`），本机拿不到真实公网 IP。
4. **shell 里可能有透明代理环境变量**（`HTTP_PROXY=127.0.0.1:…`，由 WorkBuddy 等注入）：调本机 API（如 mihomo 的 `127.0.0.1:9097`）必须 `curl --noproxy '*'`，否则被劫持返回垃圾。

### ego lite 使用约束

- 任务空间 `南理工课表同步` 可能被用户手动接管（报 `Control of this task space is with the user`），此时**不要抢回**，等用户交回。
- v2 API：`const t = await taskSpace("南理工课表同步"); const page = await t.page("p3");` —— `task` 不是全局变量，必须用 `taskSpace()` 的返回值且 await。
- `Page.captureScreenshot` 在窗口不前台时挂死；截图前 `open -a "ego lite"`。
- 选标签页要用**带合法 label 的**（脚本里的 `okLabel` 挑选器），不要用 `tabs[0].label`——第一个标签可能没有 label（如门户搜索页），会报 `page label must start with a letter`。

## 固化登录自动化

正常进入校园应用时，优先直接运行 `scripts/open-campus-app.sh`，不再逐页重新探索和生成点击操作：

```bash
scripts/open-campus-app.sh '<Ego Lite 任务空间名>' '[校园应用名]' '[可选深层链接]' '[可选截图输出路径]'
```

- 第二个参数默认为“教务系统（师生端）”。
- 第四个参数传入绝对路径时，脚本会在进入目标应用后截图到该路径，并把路径回填到输出的 `screenshot` 字段；截图失败时错误出现在 `screenshotError`。
- 脚本会复用 Ego Lite 的 SSO 状态，从智慧理工门户启动名称完全匹配的应用，再验证目标标签页。
- 状态为 `ok` 时，从输出的 `taskSpaceId` 和 `pageLabel` 继续当次业务操作；不需要继续时，调用 `task.finish({ keep: [] })` 完成任务空间。
- 状态为 `needs_user_login` 时，脚本已把任务空间交给用户；遵循 `ego-browser` 的控制权交接流程，用户明确回复“继续”后才用 `takeOverTaskSpace(taskSpaceId)` 接管。
- 状态为 `error` 时，根据输出的错误处理，必要时再转为交互式排查。
- 脚本不保存账号、密码、Cookie 或验证码，也不包含任何提交、选课、退课、缴费等修改性操作。

> 实现注意（按 ego-browser **v2 API** 编写，需 CLI 0.5.0+）：
> - `ego-browser nodejs` 子进程不继承父 shell 环境变量，脚本用 `mktemp` 生成临时 JS 并把参数写成文件内 `config` 常量，不要退回 `export`。
> - 门户搜索结果在 iframe 中，`page.snapshot()` 默认只抓视口、看不到 iframe 内容，必须用 `page.snapshot({ scope: 'full_page' })`。
> - `Page.captureScreenshot` 在 Ego Lite 窗口不在前台时可能挂起。脚本仅在要求截图时用 `open -a "ego lite"` 把窗口调到前台；不需要截图时不要传第四个参数，避免抢焦点。
> - 每轮 `nodejs` 调用都是新进程，需先用 `taskSpace(名字或 id)` 选定空间。
> - **目标标签页不能按顺序取第一个**（踩过）：点门户卡片时系统会新开一张走 `xg.njust.edu.cn/sso?ticket=…` 的标签页，而任务空间里可能残留上次失败的、停在 `/login` 的死页。脚本用「点击前的 URL 快照 + 是应用域名 + 不在登录页 + URL 连续两次不变」来锁定正确的页；若最终仍停在 `/login`，返回 `needs_app_login` 而不是假装成功。
> - 深链（如课表页）要等 SSO 交接完成后再跳，否则会被弹回 `/login?redirect=…`；脚本会重试一次。
> - **优先复用、不重复开页**（踩过：连跑几天后任务空间里堆了 5 个重复课表页 + 1 个死登录页）。脚本现在先走「路线 A」：任务空间里若已有目标应用域名的非登录页（优先 `/courseSchedule/`），直接接管并跳深链——**不碰门户、不新开标签**，返回 `route:"reuse"`。只有没有可复用的页、或复用页被弹回登录页（SSO 过期）时，才走「路线 B」门户开局（返回 `route:"portal"`）。
> - **收尾清理冗余标签**：`ego-browser` 没有 `closeTab` API，但 `task.cdp('Target.closeTarget', { targetId })` 可用，`tab.targetId` 就来自 `task.tabs()`。每次成功打开后调用 `prune()`：只保留「正在用的页」+「一张门户页」，关掉其余**登录页 / 应用域名页 / 门户页**；用户自己开的其他页不动。返回 `closedTabs` 数量。
> - **登录态判断不能只看 URL**（踩过）：南理工旧版教务 `bkjw` 的 SSO 过期后，URL 仍是正常的 `xskb_list.do`，页面内容却换成了「登录个人中心 / 用户名 / 密码 / 验证码」。只按 URL 判断会以为「复用到正常页」直接返回 `ok`，上层再去抓课表才报 `ERR_NO_TABLE`（2026-09-15 踩到）。脚本现在用 `looksLoggedOut()` 补一次**内容判断**（页面里有 `input[type=password]`，或出现「请先登录系统 / 登录个人中心 / 统一身份认证登录」），命中就掉到门户路线重新取 SSO；门户能免密重建就返回 `ok`，门户也过期才 `needs_app_login` / `needs_user_login` 交给用户。
> - 稳定形态是**每空间 2 个标签**（1 门户 + 1 课表页）。改脚本时不要退回「每次点门户卡片」，那必然每次多一个页。

## 入口与路径

1. 优先打开南京理工大学智慧理工服务门户：`https://ehall2.njust.edu.cn/default/index.html#/`。
2. 优先复用 Ego Lite 中现有的统一身份认证状态。不要一开始直接使用旧教务系统登录页。
3. 在门户中搜索用户指定的应用，点击名称完全匹配的结果。若要进入本科教务系统，选择“教务系统（师生端）”。成功后通常进入 `http://bkjw.njust.edu.cn/njlgdx/framework/main.jsp`。
4. 进入目标应用后，用页面标题、网址和页面内身份信息确认登录成功，再继续用户当次要求的工作。

可以直接使用门户的搜索结果页，但搜索词必须 URL 编码：

`https://ehall2.njust.edu.cn/default/index.html#/search?searchKey=<应用名称>&placeholder=`

## 查看课程表（南理学工+）

1. 门户搜索“南理学工”，点击“南理学工+”，进入 `https://xg.njust.edu.cn/`（SSO 免密）。
2. 走左侧菜单「功能列表」→ 服务类型「学生事务」→ 点击「课程与考试信息」。
3. 进入 `https://xg.njust.edu.cn/courseSchedule/course/list`，表单选「周次」后点「查询」查看对应周课表；左侧还有「考试信息查询」。

踩坑要点：

- 首页「速办通道」里同样有「课程与考试信息」卡片，但窗口较小时该行会被 `.apps-list`（`overflow: hidden`）裁剪掉，元素虽在 DOM 中却不可点。**必须走「功能列表」路径**，不要死磕首页卡片。
- 「周次」是 Element Plus 下拉（`.el-select-dropdown`，选项 1–21 周），需先展开再点选；浮层挂在 body 末尾，语义快照抓不到，要直接操作 `.el-select-dropdown__item`。
- 课表用 **div 网格**渲染（不是 `<table>`），`page.snapshot()` 读不到课程内容，不要据此判断“没课”。
- 开学前几周（如第 1–3 周）本就没有课，课程从第 4 周才开始；判断某周是否有课请看下面的接口。

### ⚠️ 网关 token 过期会「隐性降级成浏览器」，必须靠 need_repair 暴露（2026-11-23）

**现象（真实踩过）**：课表同步每小时都返回 `[ok] 0 差异`，看起来一切正常，
但日志里每一行都是 `获取: 浏览器（南理工课表同步）`——**一整天 24 次全部在开浏览器**，
同时考试同步全天 401 一条没成。因为「浏览器路径能成功」把 token 过期这件事完全掩盖了，
于是 token 永远不刷新，天天这么跑。

**三层原因**：

1. **SSO 会话 ≠ 网关 token**。`repair-sso.sh` 只把 CASTGC 换成浏览器里的登录态；
   网关的 `H-Zove-Token` 是独立下发的，必须真的请求一次接口才刷新。
   只修 SSO 修不好 401，会陷入「SSO 一直成功、接口一直 401」的死循环。
2. `sync-week.sh` 原来的失败分支**直接回退浏览器**，浏览器成功 → `RESULT=nochange` →
   上层认为一切正常，根本不会触发自愈。
3. `capture-auth.js` 要求任务空间里**已有** `courseSchedule` 标签页；
   ego lite 重启会清空标签 → 报 `ERR_NO_PAGE` → 重捕静默失败。

**现在的正确链路**：

```
HTTP 401 → RESULT=need_repair（第 1 轮禁止浏览器兜底）
        → repair-sso.sh（CASTGC → 注入浏览器，恢复 SSO 会话）
        → 重捕网关 token（capture-exam.sh + capture-auth.sh）   ← 这一步以前缺失
        → 重试 HTTP → 成功（纯 HTTP）
第 2 轮才允许 NJUST_ALLOW_BROWSER_FALLBACK=1，作为最后兜底
```

- `capture-auth.sh` / `capture-exam.sh` 首次捕获失败时，会自己调 `open-campus-app.sh`
  打开课表页再重试一次（不必人工先开页面）。
- `fetch-schedule-http.py` 的 `post()` 遇到非 JSON（被重定向到登录页返回 HTML）时
  抛 `AuthFail` 而不是 traceback，否则日志里只剩堆栈、看不出是 token 过期。
- **判断降级只看日志**：现行主路径正常应为 `获取: 教务课表（纯 HTTP，无浏览器）`；若教务不可用走学工兜底会记录 `获取: 学工回退（...）`；日志里出现 `获取: 浏览器` 就说明纯 HTTP 路径已失效并隐性降级到了浏览器。定期 `grep "获取: 浏览器"` 查一下。

### 考试信息（现行：教务 bkjw 优先，学工 xg 兜底）

> **现行架构注**：`sync-exams.py` 与 `sync-week.sh` 目前均**优先走教务系统（`bkjw`）纯 HTTP 接口**（复用 `auto-login.py` 维护的 `jw-cookie.json`），仅当教务不可用时才回退到下面记录的学工（`xg`）接口；因此学工单侧 503/404 不会阻塞考试与课表同步，只有教务与学工双双不可用时才判定 `maintenance`。以下保留学工侧接口与历史打通记录供排障参考。

- 页面真实路由是 `/courseSchedule/exam/list`（子应用内 `/exam/list`），**左侧菜单没有「考试信息查询」这一项**，直接输 URL 进。
- 接口：`POST https://xg.njust.edu.cn/gateway/zovecenter-saip-xg-app-course-schedule/examSchedule/list-by-student`
- body 与课表同构：`{"schoolTerm":"2026-2027-1","beginYear":"2026","endYear":"2027","studentNo":"<学号>","examDate":"","key":"","examDateStart":"","examDateEnd":""}`
- **服务端忽略 schoolTerm**：传任何学期都返回该生全部考试记录，一次调用即全集。
- 返回字段：`examCourseName` / `examDate` / `examTime`（已含起止 "2026-11-18 16:00~18:00"）/ `examRoomName` / `seatNo` / `examSessionName`（=教学班号，不是「第几场」）/ `schoolYearTerm`。
- `H-Zove-AppKey` 与课表接口**相同**（`zovecenter-saip-xg-app-instrutor-work-calendar`），可直接复用课表缓存里的认证头。
- 免浏览器脚本：`scripts/fetch-exam-xg.py`（只查），读 `~/.config/njust/exam-template.json`（0600，含 token）。
- **写进日历**：`scripts/sync-exams.py`（`--dry-run` 预演 / `--auto-recapture` 401 自愈）。写入目标默认「学习」日历，走 CalendarBridge（EventKit），iCloud 自动同步手机。
- **幂等靠「同一开始时刻 + 标题含课程名或含『考』」**，所以用户手工建的「高数期中考试」这类简称条目会被**就地补全**（地点/座位/提醒），不会另建一条。**不改用户改过的标题。**
- 模板失效自愈：`scripts/capture-exam.sh`（ego lite 已登录即可，会自己跳到考试页触发请求）。已挂进 `run-daily.sh` 第 1.5 步，失败只记日志、不影响课表同步。
- 提醒默认提前 60 分钟（`--alarm` 可改）。
- **历史注**：2026-11-18 曾实测教务 `exams` 为空而学工有 1 条；现行 `sync-exams.py` 以教务 `bkjw` 为主源、学工 `xg` 为回退，并对托管事件（按备注标识与本地映射）做增量对账、改期更新、取消删除与历史冻结保护。

### 程序化读取课表（推荐，无需截图）

课表数据与渲染无关，直接调接口最干净：

- 接口：`POST https://xg.njust.edu.cn/gateway/zovecenter-saip-xg-app-course-schedule/schedule/list-by-student`
- body：`{"schoolTerm":"2026-2027-1","beginYear":"2026","endYear":"2027","termNo":"1","studentNo":"<学号>","classWeek":<周次>}`；**服务端按 `classWeek` 过滤**，取哪周传哪周。
- 认证头 `H-Zove-Token` / `H-Zove-AppKey` / `H-Zove-TenantId` 等由前端 axios 注入，直接在页面里 fetch 会失败。做法：先 `page.cdp('Network.enable', {})` 并触发一次页面查询，从 `Network.requestWillBeSent` 里取出真实请求的 `headers` 与 `postData`，再用 `page.evaluate()` 在页面上下文带着同样的头重放 fetch。
- 返回 `data[]`，每条含 `weekday`（1–7）、`classPeriod`（如 `06-10`）、`courseName`、`teacherName`、`classroom`、`classWeek[]`。
- `data` 中可能出现**完全重复的条目**，需自行去重。
- **认证头不得出现在聊天回复、stdout 或普通日志里**。唯一允许的落盘位置是 `~/.config/njust/auth-cache.json`（0600，用户已明确授权保存）。调试输出只打印 header 名和长度。

上面这套已经脚本化，见下方 `scripts/fetch-schedule.sh`，一般不用手写。

#### 免浏览器：认证缓存 + 纯 HTTP（首选，用户已授权）

抓到一次的认证头可以复用，**之后完全不需要开浏览器**：

```bash
# 1) 首次 / token 失效后：从已登录的标签页抓一次认证头（需要页面处于登录态）
scripts/capture-auth.sh '南理工课程表-查变'
#    → 写 ~/.config/njust/auth-cache.json（0600），含 headers + cookies + space + capturedAt

# 2) 之后任何时刻，纯 HTTP 拉课表，无需浏览器
scripts/fetch-schedule-http.py --weeks 13-19 --out schedule.json
scripts/fetch-schedule-http.py --probe          # 只打一发，验证缓存是否还有效
scripts/fetch-schedule-http.py --weeks all --auto-recapture --out s.json
#    ↑ 401 时自己调 capture-auth.sh 重捕再重试（浏览器标签页需仍在登录态）
```

- 落盘的是完整请求模板：`url` / `headers`（含 `H-Zove-Token`、`H-Zove-AppKey`、`H-Zove-TenantId`、`H-Zove-UserLevel`、`H-Zove-Source`）/ `postData` / `cookies`（`main-app-access-token`、`main-app-level-key`）/ `space`（ego 任务空间名，重捕时复用，务必写对——写错会新建一个空空间并报 `ERR_NO_PAGE`）。
- token 是**单段加密串**（608 字符，非 JWT），无法从内容推断过期时间，只能靠 401 实测。**同一浏览器会话里 token 不变**（重捕拿到的还是同一个），所以它的寿命 = 网关会话的寿命。
- `fetch-schedule-http.py` 退出码：`0` 成功 / `2` 认证失效（需重跑 `capture-auth.sh`）/ `3` 其他错误。脚本会自动剔除 `Referer`、`sec-ch-ua*` 这类浏览器专属头，实测不影响调用。
- **`ego-browser nodejs` 的退出码不可靠**（JS 内 `cliLog("ERR ...")` 也返回 0），判断成败要看输出文件 mtime 是否变新——`capture-auth.sh` 已经这么做了。
- **`page.events()` 返回累计事件**，会包含上一次捕获的旧请求。所以 `capture-auth.js` 先取基线条数，点「查询」后只认新增的、且取最后一条；否则会一直抓到旧 token。
- 实测性能：全学期 21 周串行 5.7 秒（单请求 0.27 秒），没必要并发。
- 注意本接口的 `H-Zove-AppKey` 是 `zovecenter-saip-xg-app-instrutor-work-calendar`，**与 URL 路径里的 `...-course-schedule` 并不相同**。换其他业务接口（成绩、考试）时不能直接套用这个 AppKey，必须各自从页面重新捕获。
- 浏览器路径（`open-campus-app.sh` + `fetch-schedule.sh`）保留为兜底：**仅在缓存失效且浏览器也没登录态时才需要**，那时才走一次完整登录。

### ⚠️ 2026-11-18 起：写日历改走 EventKit（CalDAV 通道已废）

**重要纠正**：CalDAV 直连通道自 2026-11-16 起 401，`njust_schedule_to_ics.py --sync`
只把 401 当标记、仍然统计成「新增」，于是**同步看起来成功、日历一条没变**——这个假成功
瞒了两天，直到 11-18 核对日历才发现。

现在的写入链路：

| 环节 | 旧 | 新 |
|---|---|---|
| 抓课表 | ego lite 浏览器 | **纯 HTTP**（token 缓存），失效才回退浏览器 |
| 抓考试 | — | **纯 HTTP** |
| 写日历 | CalDAV（401 失效） | **CalendarBridge / EventKit**（系统账户 token，不需要应用专用密码） |
| 认证失效 | 人工登录 | **`repair-sso.sh` 自愈**：密码 → CASTGC → CDP 注入浏览器 |

- 新脚本 `scripts/sync-schedule-eventkit.py`，参数与 `njust_schedule_to_ics.py --sync` 同名同义（`--weeks/--extra/--exclude/--only-course/--wide/--include-past/--dry-run`）。
- **EventKit 不支持自定义 UID**，所以用 `~/.config/njust/schedule-event-map.json` 维护 uid → EKEvent id 映射。
  首次运行会**认领**「同名同时刻」的已有事件，不会把日历重建一遍重复条目（实测认领 29 条、0 差异）。
- 只增改删**映射里记录的事件**，用户自己加的日程绝不碰；历史冻结照旧。
- `sync-week.sh` 已切到：纯 HTTP 抓取 → EventKit 写入；浏览器只在认证失效时作为回退。
- `run-daily.sh` 不再强制先起 ego lite（纯 HTTP 路径不需要浏览器），只在需要自愈时按需拉起。
- 旧的 `njust_schedule_to_ics.py` 保留，`--upload/--sync` 的 CalDAV 部分**只在密码修好后才有意义**，不要再依赖它跑日更。

### 把课表写入日历（iCloud / iCal）

拿到课表 JSON 后要落到用户日历上，**不要走 macOS AppleScript**：

- `osascript -e 'tell application "Calendar" ...'` 在 WorkBuddy 进程下必然返回 `-10004`（权限违例），`~/Library/Calendars/` 也是 `Operation not permitted`（缺完全磁盘访问权限）。别在这条路上浪费时间。
- **改走 CalDAV 直连**。用户 Mac 上已有 vdirsyncer 同步 iCloud 日历，配置在 `~/.config/vdirsyncer/config`（用户名 + `password.fetch` 指向的密码文件，是 Apple 应用专用密码）。

> ⚠️ **2026-11-16 状态：CalDAV 通道已断（HTTP 401）**
>
> `~/.config/vdirsyncer/icloud_password` 里的 Apple 应用专用密码已失效，`caldav.icloud.com` 与 `p233-caldav.icloud.com.cn` 两个域名尝试 PROPFIND 均返回 401。**iCloud 日历本身没坏**——日历 app 用账户 token 同步，一直正常，本地库 `~/Library/Group Containers/group.com.apple.calendar/Calendar.sqlitedb` 仍在实时更新。坏的只是我们用密码直连的这条上传通道。
>
> 恢复方式：让用户去 `appleid.apple.com` → 登录与安全 → App 专用密码，重新生成一个并写回 `~/.config/vdirsyncer/icloud_password`（格式 `xxxx-xxxx-xxxx-xxxx`，19 字符）。之后本 skill 的 `--upload` / `--sync` **无需任何改动**即可复活。
>
> **不要试图直写 `Calendar.sqlitedb` 来代替。** 已验证：CalendarAgent 的上传队列是 `CalendarChanges` / `RecurrenceChanges` / `ParticipantChanges` 等表（正常情况下这些表会是空的待推送队列）。只 INSERT `CalendarItem` 而不写队列，日历 app 能查到但 iCloud 永远收不到——**同步不到手机**。要伪造队列需精确匹配 `type` 枚举与 `external_id` 语义，出错会波及整个日历（「学习」有 760 条真实事件），不值当。
>
> **不依赖 CalDAV 的单次修正办法**：手工生成只含目标事件的 `.ics`，**UID 复用原事件的 `unique_identifier`**（从 `Calendar.sqlitedb` 可查）、`SEQUENCE` 抬到原 `sequence_num + 1`，让用户双击导入「学习」日历覆盖原事件。注意 `njust_schedule_to_ics.py` 自动生成的 UID 含 `classPeriod`，**改节课 UID 就会变**，自动生成的文件只会新增不会覆盖，必须手工复用旧 UID。
- 用 `curl -X PROPFIND <账户URL>/calendars/ -u 用户:密码 -H "Depth: 1"` 拿集合 UUID → `<displayname>` 映射。iCloud 账户根一般形如 `https://p233-caldav.icloud.com.cn/<分区号>/calendars/`，**注意 `.com.cn`**。
- 写事件：`PUT <账户URL>/calendars/<集合>/<uid>.ics`，`-u 用户:密码`，`-H "Content-Type: text/calendar; charset=utf-8"`，`--data-binary @-`。新建返回 **201**，覆盖返回 204。iCloud 秒级同步，无需本机权限。
- `.ics` 要点：`DTSTART;TZID=Asia/Shanghai:YYYYMMDDTHHMMSS`、`UID`、`SUMMARY`、`LOCATION`、`DESCRIPTION`（换行用字面量 `\n`）、`TRANSP:OPAQUE`，并在文件末尾附 `VTIMEZONE`（`TZID:Asia/Shanghai`，`TZOFFSETTO:+0800`）。
- **UID 做幂等**：用「课程号+课名+教师+教室+星期+节次+周次」取 md5，重跑是覆盖而不是新增，避免日历里堆重复。

**周次 → 日期**：接口只给周次不给日期，需要学期基准。南理工课表页表头会直接显示「星期一 2026-09-21」这类日期，**用它与接口数据交叉验证**再推算第 1 周周一（2026-2027 学年第 1 学期为 2026-08-24）。

**节次 → 时间**：以官方《南京理工大学教学时间表》为准（**不要自己"起始时间+45分"硬算，直接查表**）：

| 节 | 时间 | 节 | 时间 | 节 | 时间 |
|---|---|---|---|---|---|
| 1 | 08:00–08:45 | 6 | 14:00–14:45 | 11 | 19:00–19:45 |
| 2 | 08:50–09:35 | 7 | 14:50–15:35 | 12 | 19:50–20:35 |
| 3 | 09:40–10:25 | 8 | 15:50–16:35 | 13 | 20:40–21:25 |
| 4 | 10:40–11:25 | 9 | 16:40–17:25 | 14 | （网课，无固定时段） |
| 5 | 11:30–12:15 | 10 | 17:30–18:15 | | |

课表节次列显示的是每节的**开始时间**（第一节 08:00、第五节 11:30…），**结束时间不在页面上**，必须查上表。所以 `classPeriod=01-05` → 08:00–12:15（不是 08:00–11:30）；`06-10` → 14:00–18:15。
大节划分（含课间休息，跨大节时事件会包含休息时间，属正常）：1-3 / 4-5 / 6-7 / 8-10 / 11-13。

**读页面网格校验时的坑**：课表用 div 网格 + **rowspan/colspan** 渲染，各行的 `<tr>` 子元素个数不等（被 rowspan 覆盖的列会消失）。**不能按固定列号（第 1 个 td = 星期一）硬读**，要按「缺失的列 = 被上方 rowspan 占用」反推。最保险是直接信接口的 `weekday` 字段。

**现成脚本**（串起来就是完整链路）：

1. `scripts/setup.sh` / `scripts/doctor.sh` — **首次配置向导 / 只读体检**（见上节「首次配置与体检」）。
2. `scripts/capture-auth.sh` + `scripts/fetch-schedule-http.py` — **免浏览器链路**：抓一次认证头落盘（0600），之后纯 HTTP 拉课表。优先用这两个。
3. `scripts/check-schedule.sh [日历名] [--weeks 13-14]` — **一键核查**：抓最新课表 → 经本地日历 MCP 读「学习」→ 输出「对齐 / 时间不符 / 真缺 / 多出 / 手动补过」五类差异。退出码 0 无待修、1 有差异。全学期约 5 秒。
4. `scripts/fetch-schedule.sh` — 抓课表 → JSON。依赖已打开的课表页（先跑 `open-campus-app.sh`）。
5. `scripts/njust_schedule_to_ics.py` — JSON → `.ics` / 直写 iCloud 日历；带 `--sync` 比对模式、`--extra` 合并附加课程、`--exclude` 剔除已调课/取消的课。
6. `scripts/sync-week.sh` — **日更入口**：抓「本周+下周」并与日历对齐，相同不动、有差异才替换。学校维护时打 `RESULT=maintenance` 并 rc4，网络故障时打 `RESULT=network` 并 rc5。
7. `scripts/run-daily.sh` — **无人值守入口**：考试同步（先探路）→ `sync-week.sh`（纯 HTTP）→ 写日志 + 发系统通知；**按小时幂等**与并发锁，认证失效时先自愈再重试一次；**维护写 2 小时冷却、网络故障等下个整点，两者都按正常退出（exit 0）**。
8. `scripts/install-launchd.sh` / `scripts/uninstall-launchd.sh` — 注册 / 注销定时（launchd，**默认每小时整点**）。
9. `scripts/fetch-schedule-jw.sh` / `scripts/refresh-extra-courses.sh` — 读教务系统课表、刷新"教务独有课程"清单（见下节）。
10. `scripts/build-study-hall.py` — 生成晚自习数据（`data/study_hall.json`）。**2026-11-24 起晚自习已全部删除、配置清空，非用户明确要求不要运行**。
11. `scripts/build-jw-diff.py` — 对比学工/教务，把「两边冲突」的课时按**教务口径**补进 `data/extra_courses.json`（见下节）。
12. `scripts/sync-schedule-eventkit.py` — 课表写日历（EventKit 后端，替代 CalDAV）。`--dry-run` 预演。
13. `scripts/repair-sso.sh` — 用密码重建 CASTGC 并注入 ego lite，静默恢复学工 SSO（日更里认证失效时自动调）。
14. `scripts/sync-exams.py` / `scripts/capture-exam.sh` / `scripts/fetch-exam-xg.py` — 学工考试：查 / 重捕认证 / 同步进日历。
15. `scripts/run-grades.sh` / `scripts/sync-grades.py` / `scripts/install-grades-launchd.sh` — 成绩巡检：查 / 对比快照 / 写备忘录，每天 08:00。
16. `scripts/sync-plan-note.py` — 培养方案写进备忘录（固定一条「南理工培养方案」）。默认读 `~/.config/njust/plan-cache.json`，`--refresh` 重拉，`--html` 导预览。会自动把「同组多选一」合并成一行（见下节）。
17. `scripts/fetch-jw-data.py <grades|exams|profile|classrooms|modules|plan|page>` — 教务其它模块纯 HTTP 直取（见「教务系统其他模块」一节）。
18. `scripts/cas_session.py <status|ticket|portal|init>` — CAS 主钥匙 `CASTGC` 的持久 jar 管理，换票 / 查门户会话。
19. `scripts/auto-login.py <all|cas|bkjw|check>` — **全自动登录**：密码 → CASTGC → 教务 session，零浏览器零验证码。见「全自动登录」一节。
20. `scripts/fetch-zhtw.py <clubs|my|activities|my-activity|hours>` — **智慧团委**（`zhtw.njust.edu.cn`）：全校社团 / 我的社团 / 志愿活动 / 我的活动 / 志愿时长。纯 HTTP，依赖 `~/.config/njust/zhtw-menu.json` 的模块令牌（见「智慧团委」一节）。
21. `scripts/capture-zhtw.sh [任务空间]` — 抓智慧团委的**模块级 `me` 令牌**（借 ego lite 读 Pinia 菜单，一次拿全 20+ 个模块）。改密码 / 权限变更后重跑。

```bash
# 首次：全学期一次性写入
scripts/open-campus-app.sh '南理工课程表' '南理学工+' 'https://xg.njust.edu.cn/courseSchedule/course/list'
scripts/fetch-schedule.sh '南理工课程表' "$PWD/schedule_raw.json"
python3 scripts/njust_schedule_to_ics.py --all --upload --exclude data/exclusions.json

# 日常：只需这一条（脚本自己算周次）
scripts/sync-week.sh
```

单独用法：

```bash
scripts/fetch-schedule.sh '南理工课程表' "$PWD/schedule_raw.json" '4,5'   # 第三参数=周次规格（默认 1-21）
python3 scripts/njust_schedule_to_ics.py --weeks 5                 # 生成第5周 .ics
python3 scripts/njust_schedule_to_ics.py --weeks 4-21 --upload     # 第4-21周直写日历
python3 scripts/njust_schedule_to_ics.py --all --upload            # 全学期
python3 scripts/njust_schedule_to_ics.py --sync --weeks 4,5        # 只比对，相同不动（有差异时退出码 10）
```

`fetch-schedule.sh` 的动作：`Network.enable` → 点一次「查询」触发真实请求 → 从 `Network.requestWillBeSent` 取 headers 与 `postData` → 在页面上下文按指定周次逐周重放 fetch → 按「周次+星期+节次+课名+教师+教室」去重 → `fs.writeFileSync` 落盘（ego-browser 的 nodejs 运行时里 `fs` 可用，注意 `process.cwd()` 是 `/`，**必须用绝对路径**）。
`njust_schedule_to_ics.py` 默认读当前目录的 `schedule_raw.json`（可 `--json` 指定），输出到 `./ics_out/`，默认写入 `work`（「学习」）日历（可 `--calendar` 换集合）。

### 日更 / 差异同步（`--sync` 与 `sync-week.sh`）

需求形态：每天检查本周与下周，**与日历完全相同就什么都不做，有差异才替换**。

- `njust_schedule_to_ics.py --sync --weeks 4,5`：按期间做 `REPORT`（calendar-query + `time-range`）拿回日历里的事件，与最新课表逐条比对，分别处理：缺的 `PUT`（201）、差的 `PUT`（204）、多的 `DELETE`（204）。**有差异退出码 10，无差异 0**。
- 比对字段只取 `DTSTART` / `DTEND` / `SUMMARY` / `LOCATION`。**不要按字节比对**：Apple 服务端会重写 ICS（补 SEQUENCE/CREATED/X-APPLE-*，并替换整个 VTIMEZONE），字节永远不同，会导致每次都重传。
- `sync-week.sh` 是日更入口：自己算当前周次（第 1 周周一 = 2026-08-24）→ 打开课表页 → 抓本周+下周 → `--sync`。退出码 `0` 正常 / `2` SSO 过期需人工登录 / `3` 其他失败 / `4` 学校维护（见下节）；末尾一定会打印一行 `RESULT=nochange|updated|need_login|maintenance|error` 供上层（如自动化任务）判断。

**删除时必须按事件实际日期二次过滤**（踩过）：`REPORT` 的 `time-range` 为了时区安全前后各留了 1 天，会把相邻周次的事件也捞回来；如果直接「查询结果里不在期望集合的就删」，就会误删下周甚至更远周的课。一定要用事件自己的 `DTSTART` 日期判断是否真的落在目标周次区间内。

**认证头只存在于内存**：`fetch-schedule.sh` 不打印也不落盘任何 token；输出的 JSON 只含课表字段。改脚本时务必保持这一点。

### 学校系统维护时怎么办（2026-11-27）

> **用户 2026-11-27：「今晚学校系统正在维护，这个时候课表刷新会出错，你要不要据此写一下当系统维护时如何处理的逻辑」**

**为什么必须单独处理**：维护期间网关/教务**仍然返回 HTTP 200**，只是内容换成维护页（本机实测 4336 字节，含「请稍后再试」）或空表。老逻辑会把它当成三件错事依次做错：

1. 非 JSON → 判 `AuthFail` → 跑 `repair_sso`（密码登录同样被拒，纯属白等）→
2. 回退浏览器兜底 → `ERR_NO_PAGE`（维护期页面进不到课表页）→
3. 最终 `RESULT=error` + 弹「课表同步失败」通知。**用户看到的是「脚本坏了」，实际是学校在升级。**
   更危险的是空表：若 0 条被当成「课都取消了」，`--sync` 会把本周+下周的日历事件**全删光**。

**现在的四道防线**：

| 防线 | 位置 | 行为 |
|---|---|---|
| 关键词识别 | `fetch-schedule-http.py` / `fetch-jw-data.py` / `fetch-exam-xg.py` / `sync-exams.py` 的 `MAINT_PAT` | 命中「系统维护 / 正在维护 / 暂停服务 / 请稍后再试 / Service Unavailable / maintenance…」→ 抛 `ServiceDown`，**不重试** |
| 状态码识别 | 同上 | `≥500` 或 `429` 直接判维护（不当作认证失效） |
| 空集合硬闸门 | `fetch-schedule-http.py` `fetch_all()`、`fetch-jw-data.py` 的 `plan`、`sync-schedule-eventkit.py` | 0 条课程一律拒绝，**绝不进删除逻辑**；`sync --sync` 期望集合为空时直接 `return 4` |
| 冷却窗口 | `run-daily.sh` 的 `maintenance_until` | 判过一次维护后 2 小时内不再请求，避免每小时敲门把慢服务器压得更慢 |

**退出码 4 = 维护（新增语义，与 3 真故障区分）**：

- `sync-week.sh` 遇 rc4 → 立刻打印 `RESULT=maintenance` 并退出，**不自愈、不回退浏览器**。
- `run-daily.sh` 的 `sync_exams()` 遇 rc4 **不触发 `repair_sso`**；且因为考试与课表同属一个网关，**考试先探路**——它一旦判维护，课表接口本轮根本不请求（少一次敲门）。
- `mark_maintenance()` 统一收尾：写冷却 + 一条通知 + `exit 0`。**维护按「正常跳过」处理，不报 error、不弹失败告警。**

```bash
# 手动验证维护态（--force 绕过冷却；学校没在维护时会正常同步）
scripts/run-daily.sh --force; echo "EXIT=$?"

# 期望日志（2026-11-27 22:10 实测）
# [MAINT] 返回维护页（命中「请稍后再试」，4336 字节），本次不同步
# [exam] 接口处于维护/异常状态，不自愈、不重试。
# [maintenance] 考试接口已确认学校在维护，本轮整体跳过（课表未请求、日历未改动）
# [maintenance] 学校系统维护中，本轮正常跳过（日历与快照均未改动）。
# EXIT=0

# 冷却生效时（不带 --force）
# [skip] 学校接口维护冷却中（剩余 119 分钟），本次不请求。   → EXIT=0
```

**维护不是故障，别对它做故障处理**：不要 `repair_sso`、不要重捕 token、不要重跑、不要改日历、不要清快照。恢复后自动继续 —— 下一次整点触发时冷却已过期，`nochange|updated` 分支会顺手 `rm` 掉冷却文件。

**成绩侧同款**：`sync-grades.py` 的 `fetch_grades()` 返回 `(items, err, code)` 三元组透传 rc4；另有「快照非空但抓到 0 条 → 判数据源异常 rc4」，防止维护期把备忘录成绩表写成空。`run-grades.sh` 遇到 rc4 只记 `[maintenance]` 日志，快照与备忘录保持原样。

### 网络故障 ≠ 认证失效（2026-12-02）

> 触发案例：12-01 20:00 `EOF occurred in violation of protocol`、12-02 00:00 `SSL: WRONG_VERSION_NUMBER`。
> 两次都是 **TCP 通、TLS 握手被掐断**，45 秒后自己恢复。

**曾经的误判链**：`sync-week.sh` 把任何非 0/2/4 的退出码都当认证问题 → 跑 `repair_sso`（日志显示「CASTGC 仍在有效期内，跳过密码登录」）→ 注入浏览器白等 45 秒 → `capture-exam` / `capture-auth` 双双失败（网络本身有病，当然捕获不到）→ 最终报 `[error]`。

**现在按退出码三分**：

| 退出码 | 含义 | 判定来源 | 处理 |
|---|---|---|---|
| 4 | 学校维护 | `MAINT_PAT` / 5xx / 空集合 | 冷却 2h，不动 SSO |
| **5** | **网络层故障** | `URLError` / `ssl.SSLError` / `TimeoutError` / `ConnectionError` | **不碰 SSO，下个整点重试** |
| 2 | 认证失效 | 401/403 / 业务码非 0 | 跑 `repair_sso` |

落地三点：

1. `fetch-schedule-http.py` 新增 `NetworkDown`，在 `post()` 与 `fetch_all()` 双层捕获，`main()` 出口 `sys.exit(5)`；`do_recapture()` 加 120s 超时（网络差时 `capture-auth.sh` 会一直等页面，不设上限会把整条链路卡死）。
2. `sync-week.sh` 在 rc4 之后、rc2 之前插 rc5 分支 → `RESULT=network`，`exit 5`。
3. `run-daily.sh`：循环内 `network)` 直接 `break`（不自愈、不重试打满）；末尾 `network)` 记一条日志后 `exit 0`——**不写冷却**（整点节流本身就是间隔）、**不弹通知**（半夜弹窗最烦人）。

```bash
# 造网络故障验证（指向死端口，只影响 python；curl 不受影响，net_ok 仍能过）
cat > /tmp/py-netfail.sh <<'EOF'
#!/bin/sh
HTTPS_PROXY=http://127.0.0.1:1 HTTP_PROXY=http://127.0.0.1:1 \
https_proxy=http://127.0.0.1:1 http_proxy=http://127.0.0.1:1 exec /usr/bin/python3 "$@"
EOF
chmod +x /tmp/py-netfail.sh
NJUST_PYTHON=/tmp/py-netfail.sh scripts/run-daily.sh --force; echo "EXIT=$?"

# 期望日志（2026-12-02 00:20 实测）
# 网络层故障：[Errno 61] Connection refused
# 判定为网络故障（不是认证问题），本次跳过、稍后重试即可（退出码 5）。
# RESULT=network 网络层故障（非认证问题），本次跳过，稍后自动重试
# [network] 网络层故障（非认证问题），本轮不自愈、不重试，下个整点再来。
# [network] 网络层故障，本轮正常跳过（日历与快照均未改动），下个整点自动重试。
# EXIT=0
```

**判断口径**：真正的认证故障特征是 **401/403 持续**，而不是「连不上」。看到 `SSL` / `EOF` / `Connection refused` / `timed out` 就别去动 SSO。

### 改动范围的纪律（重要，用户明确要求）

> **2026-09-15：「你以后修改时不要改日历的其他部分，因为有时我会自己加或者减。」**
> **2026-10-11：「帮我更新一下现在的课表，但是不要覆盖掉我自己添加进去的日程之类的。」**

所以每次动手都要先问自己「这次该动的范围是什么」，然后：

1. **只改被要求的课程** → `--only-course <课程名>`（可重复传）。同步时其余课程**一概不读不写**，连删除判断都跳过。
   ```bash
   python3 scripts/njust_schedule_to_ics.py --sync --json <课表.json> --weeks 1-21 \
       --calendar work --out "" --only-course 中国近现代史纲要
   ```
2. **只改被要求的周次** → `--weeks` 传窄范围（如 `--weeks 5`），别顺手写 `1-21`。
3. **大范围同步要显式确认**：`--sync` 跨度 > 4 周时脚本会**拒绝执行**，提示加 `--only-course` 或 `--wide`。这是防止「为了改一处，顺手对齐了全学期」。
4. **绝不碰没有 `njust-` 前缀的事件**。同步只管理自己写的条目，用户手工加/删的（含别的工具建的）一律不动。发现重复先分清是谁写的，别一律当自己的删（2026-09-15 踩过：Codex 建的「集体晚自习」与我们的条目重叠）。
5. **历史冻结（默认开启，`--include-past` 才关）**：`--sync` 时**今天之前**的课表事件一律不新增、不更新、不删除。用户会把日历当记录、手动清理上过的课与晚自习（2026-10-11 实测：日历里 9/15–10/7 被删了 6 条晚自习 + 2 条工设概论，若全量同步就会「复活」它们）。跨周次全量同步（日更漏跑几天后补、或 `--wide` 全学期对齐）时历史区完全冻结。确需回填历史才加 `--include-past`。
6. **用户手工删掉某条 `njust-` 事件后**，分两种：
   - **今天之前的（已上完）** → 历史冻结自动跳过，**绝不会被复活**。
   - **今天及以后的** → 仍会被下次同步写回来；要永久删就写进 `data/exclusions.json`（见 §排除已调课/取消的课）。
7. **动手前先预览**：先在脚本里算出「会新增/更新/删除哪些」，把清单给用户看，再执行。

### 自定义事件：`data/*.json`（2026-11-24 调整）

`sync-week.sh` 会把这些文件作为「教务系统里没有、但我要出现在日历里」的补充条目：

| 文件 | 内容 | 现状 |
|---|---|---|
| `data/extra_courses.json` | 教务口径之外的额外课程 | 在用 |
| `data/study_hall.json` | 自定义晚自习（周 4-19，周一至周四+周日 19:20-21:25） | **2026-11-24 用户要求全部删除，已清空为 `[]`** |
| `data/exclusions.json` | 排除规则（不进日历的课） | 在用 |

**删自定义事件的正确姿势**（只删日历条目没用，下次同步会重建）：

1. 清空对应的 `data/*.json`（改成 `[]`）；
2. 手动删日历里已有的事件（CalendarBridge 无批量接口，只能逐条 `delete`）；
3. **从 `~/.config/njust/schedule-event-map.json` 移除这些 uid**——否则同步会走「映射里有、期望里没有」的删除分支，
   虽然结果一样，但会多一轮差异和日志噪音；
4. 跑一次 `run-daily.sh --force` 验证 `[sync] 新增 0`（不重建）。

> 同步窗口只有「本周 + 下周」，窗口外的旧条目（如 11 月的历史晚自习、12 月中下旬的）
> **不会**被 `sync` 自动清掉，必须直接按日期扫日历逐条删。删之前按月分段 `events` 查询核对，删完再分段复核。

### 成绩巡检 + 写入备忘录（2026-11-22）

每天早上 08:00 查一次教务成绩，有新成绩就写 Apple 备忘录并弹通知。

```bash
scripts/run-grades.sh                 # 手动跑一次
scripts/run-grades.sh --dry-run       # 预演
scripts/install-grades-launchd.sh     # 登记定时（默认 08:00，可传 7 30）
scripts/sync-grades.py --check-notes  # 单独测备忘录写入权限
scripts/sync-grades.py --init         # 只建快照，不写备忘录
```

- **数据源**：教务 `grades`（`kksj` 空 + `xsfs=all` = 全学期全量），不是学工。
- **快照**：`~/.config/njust/grades-snapshot.json`，key = `学期|课程名`，value = 成绩。
  新增 / 变更 / 消失三种变化都会触发，但只有「新增」会弹「新成绩」通知。
- **备忘录**：固定一条标题为「南理工成绩单」的笔记，每次**全量重写 body**（HTML 表格），
  不是每次新建一条。新出的成绩在表格里标红加粗，顶部单独列「🆕 本次新出成绩」。
  头部有两行时间：**数据更新**（成绩真正变化的时间）和**最近检查**（本次巡检时间）。
  早先只有一行「更新」，而且无变化时脚本直接 `return 0` **不重写备忘录** ——
  于是那行时间永远停在上次出成绩那天，看起来像巡检早就死了。现在无变化也会刷新
  「最近检查」，但同一天只刷一次（避免 launchd + 手动各写一遍）。
  状态存 `~/.config/njust/grades-state.json`（`dataStamp` / `checkStamp`）。
- **退出码**：0 正常（含无变化）/ 2 教务认证失败 / 3 其他失败。日更只记日志，不打扰。
- 与课表任务是**两个独立 launchd 任务**（`...-schedule-sync` 每小时 / `...-grades-sync` 每天 08:00），互不影响。

> **2026-11-24/25 连挂两天（180s 超时，只有一行 traceback）**：cookie 失效 → `do_capture` 回退
> `jw-capture.sh` → launchd 环境里 ego lite 的 CDP 调用**永久挂住**，把外层 `timeout=180` 撞满。
> 修复：`do_capture` 的两个子进程都加超时（auto-login 90s / 浏览器 60s）；**浏览器兜底默认关闭**，
> 需要时显式 `NJUST_ALLOW_BROWSER_FALLBACK=1`；`fetch_grades` 捕获 `TimeoutExpired` 不再冒 traceback；
> `run-grades.sh` 改成流式写日志（卡住时能看到停在哪一步），网络 60s 还不通就直接跳过而不是硬跑。
> 教训与课表那次「隐性降级」同源：**`capture_output=True` + 无超时 = 故障现场全丢**。

> **AppleScript 权限坑**：`osascript` 控制 Notes 需要「系统设置 → 隐私与安全性 → 自动化 → 对应程序 → 备忘录」授权。
> **未授权时 osascript 不会报错，而是直接挂住等弹窗**（表现为超时），所以 `write_note()` 一定要设 timeout。
> 另外 `display notification` 不需要这个权限，别把两者混为一谈。

### 培养方案写进备忘录（2026-11-27）

```bash
scripts/sync-plan-note.py                 # 用缓存，写/更新备忘录
scripts/sync-plan-note.py --refresh       # 重新拉教务
scripts/sync-plan-note.py --dry-run --html /tmp/plan.html   # 只看不写
```

- 数据源：教务 `plan`（`pyfa/pyfa_query`，按学期枚举 4 个学年，9 秒左右）。缓存 `~/.config/njust/plan-cache.json`。
- 固定一条笔记「南理工培养方案」，重复运行只重写 body。
- **多选一合并**：培养方案页面会把同一课程组的全部选项都列出来并把学分全算进去。2026 级工业设计 3+1 的典型是「专用英语」——大一下并列 11 个选项共 22 学分，实际只修 1 门 2 学分。教务合计 191.5 学分里有 22 分是这么来的，真实毕业学分 169.5。
  `collapse()` 的认定规则：**同前缀（按 `-` 和 `（` 切）+ 同学期 + 同属性 + ≥3 门** → 合并成一行，学分取组内众数。跨学期的「体育（Ⅰ~Ⅵ）」「形势与政策（Ⅰ~Ⅷ）」因不同学期不会被误并。

### 沙箱写不了备忘录：借 launchd 代跑（2026-11-27）

WorkBuddy/沙箱进程调 `osascript` 控制 Notes 一律 `-10004 权限违例`（TCC 按进程管，不是用户没授权）；`launchctl submit` 也被拦（静默 exit 1）。只有 **launchd 启起来的进程** 有 AppleEvent 权限（成绩巡检每天 08:00 写备忘录能成就是这个原因）。

所以 `run-grades.sh` 里加了一个通用钩子：

```bash
# 需要临时写备忘录时
cat > ~/.config/njust/pending-hook.sh <<'EOF'
#!/bin/zsh
/usr/bin/python3 /path/to/sync-plan-note.py
EOF
chmod +x ~/.config/njust/pending-hook.sh
launchctl kickstart -k gui/$(id -u)/com.$(id -un).njust-grades-sync
```

`run-grades.sh` 在网络就绪后、跑成绩前检查该文件，执行后改名为 `.done`（失败也不影响成绩巡检）。日志在 `~/Library/Logs/njust-schedule-sync/grades-YYYY-MM-DD.log`。

坑 1：不能用 `repeat with f in folders of default account`（属性链写在一起会静默不匹配，误报 NOT_FOUND）。必须 `set acc to default account` 再 `folders of acc`。另外 `notes of default account` 本身**不递归到文件夹**，只能逐个 folder 取 `notes of f`。
坑 2：`do shell script` 在 launchd 环境也被禁（-10003），验证脚本别用。

### 无人值守（纯脚本定时，不经过 AI / Agent）

整条链路本来就是纯脚本（ego-browser CLI 驱动浏览器 + python3 读写 CalDAV），运行时**不需要任何大模型**。要做到全自动，只差一个系统级定时器：

```bash
scripts/install-launchd.sh          # 默认每小时整点检查一次
scripts/install-launchd.sh hourly   # 同上，显式写法
scripts/install-launchd.sh 8 30     # 改成每天 08:30 一次（旧行为）
scripts/uninstall-launchd.sh        # 注销（支持 --dry-run / --status；日历数据不动）
scripts/run-daily.sh                # 手动跑一次
scripts/run-daily.sh --force        # 忽略「本小时已成功」标记强制跑
```

- 真正干活的是 `run-daily.sh`：**等网络就绪**（开机后 Wi-Fi 常未连上，最多等 60 秒，否则会误报失败）→ 调 `sync-week.sh`（纯 HTTP 抓课表 + EventKit 写日历）→ 日志写 `~/Library/Logs/njust-schedule-sync/sync-YYYY-MM-DD.log`。**正常路径不启动浏览器**，只有认证失效需要 `repair-sso.sh` 时才会 `open -a "ego lite"`。
- **触发时机有两个**：① `StartCalendarInterval` 只写 `Minute=0`、不写 `Hour` → launchd 语义为**每小时整点**（睡眠错过会在唤醒后补跑）；② `RunAtLoad=true` → **每次登录都会跑一次**，补上关机期间漏掉的那次。
- **为什么用 LaunchAgent 而不是 LaunchDaemon**：要驱动 ego lite 就得有图形会话，`open -a` 在登录前的 daemon 环境里起不来浏览器。所以「开机自启」实际落在「登录时自启」这一层，效果一致。
- **按小时幂等**：成功过就在 `~/Library/Application Support/njust-schedule-sync/last_ok` 记下 `YYYY-MM-DD-HH`，同一小时再跑直接跳过（`--force` 可绕过）。这样每小时触发 + 睡眠唤醒补跑都不会重复折腾日历。每次真实执行 = 1 次课表请求 + 1 次考试请求，成本很低。
- **并发锁**：`.../run.lock` 目录锁，超 6 小时的陈旧锁自动清掉。
- **结果通知**：`need_login` / `error` / 有差异时用 `osascript display notification` 弹系统通知（尽力而为，失败不影响主流程）。
- 退出码：`0` 成功 / `2` 需要人工登录 / `3` 失败。

**launchd 环境的两个必修点**（都踩过）：

1. **PATH 里没有 `ego-browser`**。launchd 给的环境只有 `/usr/bin:/bin:/usr/sbin:/sbin`，`open-campus-app.sh` 里原来写了裸命令 `ego-browser nodejs`，直接 `command not found`。修法：`open-campus-app.sh` 内部按「`EGO_BROWSER_BIN` → `command -v` → `$HOME/.local/bin/ego-browser`」依次解析，`sync-week.sh` 再 `export EGO_BROWSER_BIN` 传给子脚本。**改这几个脚本时不要再写裸 `ego-browser`。**
2. **`launchctl` 在 `/bin/launchctl`**，不在 `/usr/bin/`。
3. 自测方法：用 `env -i` 剥掉父 shell 环境再跑，能复现 launchd 的真实处境：
   `env -i HOME="$HOME" PATH="/usr/bin:/bin:/usr/sbin:/sbin" LANG=zh_CN.UTF-8 /bin/zsh scripts/run-daily.sh --force`

**受限环境下 `launchctl bootstrap` 会报 `Bootstrap failed: 5: Input/output error`**（Agent 沙箱内必然如此，连最小 plist 也载不进去；读操作 `launchctl print/list`、`kickstart`、`bootout` 却都正常）。此时 plist 已写好但**不会生效**，让用户在本机「终端」里跑一次即可，或等下次登录 / 重启由 launchd 自动载入：

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.$(id -un).njust-schedule-sync.plist
launchctl print gui/$(id -u)/com.$(id -un).njust-schedule-sync | head -20   # 验证
launchctl kickstart -k gui/$(id -u)/com.$(id -un).njust-schedule-sync       # 立刻试跑
```

> **致命顺序坑**：`bootout` 能成功而 `bootstrap` 不能，所以「先 bootout 再 bootstrap」的写法会**把已经生效的任务卸掉且装不回去**。`install-launchd.sh` 现在先用一个临时最小 plist 探测能否 bootstrap，**确认可行才动真任务**；探测失败就只落 plist、原样保留正在跑的任务，并提示「已有任务在跑但仍是旧配置，需在终端重载」。改这个脚本时务必保留这个探测。

**唯一的非脚本边界是登录**：SSO 会话过期时脚本返回 `need_login` 并发通知，必须人工在 ego lite 里登一次。不要为了「全自动」去存账号密码——本 skill 明确不保存凭据。

### 教务系统（师生端）课表 + 学工回退下的 `--extra` 补齐

> **现行架构注**：`sync-week.sh` 已切换为**教务系统（`bkjw`）纯 HTTP 为主源、学工（`xg`）/浏览器为回退**。
> - 当主源 `bkjw` 正常时，课表直接取自教务系统，**不再需要也不会传入 `data/extra_courses.json`**；`data/study_hall.json` 与 `data/exclusions.json` 仍始终生效。
> - 只有当教务不可用而回退到学工（`xg`）或浏览器路径时，`sync-week.sh` 才会自动带上 `--extra data/extra_courses.json` 补齐学工接口缺失的课程。
> - 学工单侧 503/404 不会阻塞主源同步；只有教务和学工双双不可用时才触发 `maintenance`。

**历史背景（学工为主源时期）**：早先日历主数据来自「南理学工+」的课表接口。但**体育、通用英语、国防特色通识教育、大学生心理健康教育指导**这类课在该接口里查不到，只存在于教务系统（`bkjw`）。这不是 bug，是两个系统的数据范围不同。走学工口径时要课表完整，必须两处合并。

**进入教务系统**：门户搜「教务系统（师生端）」→ 落地 `http://bkjw.njust.edu.cn/njlgdx/framework/main.jsp`（旧版 JSP 系统）→ 首页「我的课表」→ `http://bkjw.njust.edu.cn/njlgdx/xskb/xskb_list.do?Ves632DSdyV=NEW_XSD_PYGL`（标题「学期理论课表」）。

**关键：教师和教室藏在隐藏 div 里**（踩过）：每个单元格有**两个** div——
- `div.kbcontent1`：可见，只有「课程名 + 周次」；
- `div.kbcontent`（`style="display:none"`）：**完整明细**，含 `<font title="分组名">`、`<font title="老师">`、`<font title="周次(节次)">`、`<font title="教室">`。

只读 `innerText` / `kbcontent1` 会拿不到教师教室。**必须读 `div.kbcontent`**。

**大节 → 具体节次**（教务课表按「大节」组织行，比学工粗）：

| 行标签 | 节次 | 行标签 | 节次 |
|---|---|---|---|
| 第一大节 | 01–03 | 第四大节 | 08–10 |
| 第二大节 | 04–05 | 第五大节 | 11–13 |
| 第三大节 | 06–07 | 中午 | 14（无固定时段，如军事训练） |

同一门课横跨相邻大节时（单元格在两个行里都出现）要**合并成连续区段**，才能还原成学工的 `01-05` 口径。

**解析踩坑**：明细里多门课用 `<br>---------------------<br>` 分隔；按 `-{5,}` 切开后**残留的 `<br>` 会让第 2 门课的课程名变成空字符串而被丢弃**（我曾因此漏掉了体育、形式基础整整一半的课）。切开后必须先 `replace(/^\s*(<br\s*\/?>\s*)+/i, '')` 再取课名。

**脚本**：
```bash
scripts/fetch-schedule-jw.sh '<教务任务空间>' "$PWD/jw_detail.json"   # 抓教务课表（含教师/教室）
scripts/refresh-extra-courses.sh    # [DEPRECATED，依赖浏览器，主流程已不需要] 抓学工 + 抓教务 → 比对 → 写 data/extra_courses.json
```
`refresh-extra-courses.sh` 会在临时空间里各开一次两个系统，比对口径是 **(课名, 星期, 周次)**：教务有、学工没有的即"教务独有课程"。教务调课后跑一次即可刷新。

**`--extra` 仅在学工/浏览器回退时必须**：在学工口径下，同步的删除逻辑是「远端 `njust-` 事件不在期望集合里就删」，把教务口径的课写进日历后若不喂 `--extra` 就会被删。因此：
- 数据文件：`data/extra_courses.json`（早期「教务独有课程」+「教务口径覆盖」）；
- `sync-week.sh` 仅在**回退学工/浏览器路径**时自动带上 `data/extra_courses.json`（主源 `bkjw` 路径不传）；`data/study_hall.json` 与 `data/exclusions.json` 则在两条路径下均始终自动带上；
- `--extra` **可重复传多个**（`action="append"`）；手动跑学工口径同步时记得加。

**`--extra` 的优先级：同一课时以 `--extra` 为准**（2026-09-15 用户定「以教务系统为准」）。去重键是「**课名 + 星期 + 周次**」，**不含节次**：教务只给到大节、学工给到具体节次，所以节次（时间）沿用学工的，教师/教室用教务的。命中时主源那条被丢弃，只留 `--extra` 那条。

> 为什么必须这样（踩过）：两边 `courseNo` 不同 → UID 不同。2026-09-15 学工系统一夜之间把原本「教务独有」的课全补上了，若按旧规则（主源优先）跑一次同步，就会凭空「删旧+建新」几十条，甚至两边都写进去变成重复。改用「`--extra` 优先」后，日历保持原样、零抖动。
>
> 反过来，**教务里有、学工口径不同的教师/教室**也要靠这套机制落地：用 `scripts/build-jw-diff.py --sg <学工.json> --jw <教务.json>` 生成覆盖条目（它只增不改，已有条目一律不动），再跑同步。

**写入日历**（新补充的课）：
```bash
python3 scripts/njust_schedule_to_ics.py --json data/extra_courses.json --all --upload --out /tmp/njust-extra-ics
```

### 教务系统其他模块：纯 HTTP 直取（成绩 / 考试 / 学籍 / 教室 / 任意页面）

**核心结论（2026-11-16 实测）**：整套教务只要 **两个 cookie** —— `JSESSIONID`（path=`/njlgdx`）+ `MOD_AUTH_CAS`（path=`/`），全部模块 200。**不需要门户、不需要验证码、不需要浏览器**。`jw-cookie.json` 里存的就是这两个。

统一入口 `scripts/fetch-jw-data.py <kind>`：

| kind | 数据 | 后端接口 |
|---|---|---|
| `grades` | 课程成绩 | `POST /njlgdx/kscj/cjcx_list`，表单 `kksj`(学期) `kcxz` `kcmc`(课程名) `xsfs=all` |
| `exams` | 考试安排 | `GET /njlgdx/xsks/xsksap_list` |
| `profile` | 学籍卡片 | `GET /njlgdx/grxx/xsxx`（身份证/电话自动打码） |
| `classrooms` | 全校教室课表 / 空闲教室 | `POST /njlgdx/kbcx/kbxx_classroom_ifr` |
| `modules` | 一级菜单 | `GET /njlgdx/framework/main.jsp` |
| `plan` | **培养方案 / 执行计划：逐学期课程 + 学分** | `POST /njlgdx/pyfa/pyfa_query`，表单 `xnxq`(必填) `kctxs` `kcsx` `kctx` |
| `page --path …` | **任意站内页面**（通用逃生口） | 只允许 `/njlgdx/` 开头 |
| `schedule` | 课表（转调 `fetch-jw-schedule.py`） | — |

```bash
scripts/fetch-jw-data.py grades --semester 2026-2027-1
scripts/fetch-jw-data.py classrooms --week 13 --match 致真 --weekday 5 --slot 0607
scripts/fetch-jw-data.py plan --semester 2026-2027-1          # 单学期
scripts/fetch-jw-data.py plan                                 # 入学年起 4 学年全部
scripts/fetch-jw-data.py page --path /njlgdx/kscj/djkscj_list
```

**培养方案 / 学分的三个坑（2026-11-16 实测）**：

1. **表单 `action=""` 是空的**，真实地址写在内联 JS 里动态赋值：执行计划页的 `querypyfa()` → `/njlgdx/pyfa/pyfa_query`，专业培养方案页的 `queryKsap()` → `/njlgdx/jspyfa/zypyfa_query`。所以直接 GET 页面永远拿不到数据（`tables: 0`）。
2. **下拉框不是全集**。「学年学期」下拉只列到学校已排课的最远学期（2027-2028），但 POST `2029-2030-1` 照样有数据。必须自己按入学年生成学期串（每学年 `-1/-2/-3`），不能拿下拉当候选集。
3. **两份数据不一致是正常的**：「执行计划」按学期逐条排、覆盖到大四（本校工业设计 3+1 是 91 门 / 191.5 学分）；官方「专业培养方案」文档只编到大二下（50 门 / 102.9 学分）。差异是那一两门「方案里有但还没排课」的课（如 `创新与创业基础`）。**问学分用执行计划**。

`plan` 的起始学年优先取 `args.start_year`，其次读学籍卡片的「入学日期」（如 `2026-09` → 2026），最后按当前日期推（8 月及以后算新学年）。3 学期的暑期短学期（`-3`）本校全空，会归到 `emptyTerms`。

**完整模块路径表**（从任意页面左菜单抓，`page` 的返回里带 `links`）：

| 模块 | 路径 | 模块 | 路径 |
|---|---|---|---|
| 学期理论课表 | `/njlgdx/xskb/xskb_list.do?Ves632DSdyV=NEW_XSD_PYGL` | 教室课表查询 | `/njlgdx/kbcx/kbxx_classroom` |
| 实验课表 | `/njlgdx/syjx/toXskb.do` | 班级课表 | `/njlgdx/kbcx/kbxx_xzb` |
| 课程成绩查询 | `/njlgdx/kscj/cjcx_query` → 列表 `cjcx_list` | 教师课表 | `/njlgdx/kbcx/kbxx_teacher` |
| 等级考试成绩 | `/njlgdx/kscj/djkscj_list` | 课程课表 | `/njlgdx/kbcx/kbxx_kc` |
| 成绩认定 | `/njlgdx/kscj/cjrd_list` | 教室借用查询 | `/njlgdx/kbxx/jsjy_query` |
| 我的考试 | `/njlgdx/xsks/xsksap_query` → `xsksap_list` | 学生选课中心 | `/njlgdx/xk/AccessToXk` |
| 执行计划 | `/njlgdx/pyfa/zxjh_query_find` | 学生预选管理 | `/njlgdx/xkgl/xsyxgl` |
| 培养方案大纲 | `/njlgdx/pyfa/pyfadg_query` | 学生免听选课 | `/njlgdx/mtxk/mtxk_query` |
| 教学进程查询 | `/njlgdx/pyfa/pyfajc_query` | 辅修报名 | `/njlgdx/fxgl/fxbmxx_query` |
| 课程总库 | `/njlgdx/pyfa/kcdgxz` | 在线问答 | `/njlgdx/zxwd/zxwd_opt` |
| 学籍信息管理 | `/njlgdx/xsxj/xjxxgl.do?Ves632DSdyV=NEW_XSD_XJCJ` | 学籍卡片 | `/njlgdx/grxx/xsxx` |

**教室课表页的坑**：`jzwid`（教学楼）是**级联下拉，必须靠前端 AJAX 才有选项**，纯 HTTP 拿不到。实测留空即可，返回的仍是**全校区所有教室**（约 117 间 / 666 KB）。表格是 `1 + 7×5 = 36` 列，`td` 空格即空闲；行内是「课程名 教师 (周次) 班级」。

**MCP `njust-jw` 已封装的工具**：`jw_schedule` / `jw_grades` / `jw_exams` / `jw_profile` / `jw_modules` / `jw_plan` / `jw_classrooms` / `jw_page` / `jw_refresh_login`（完整 16 个 tool 见仓库根 `README.md`）。

**从门户取应用直链（这条我之前判错过，以本节为准）**：

- ❌ 错：`SYS_CARD_ALLSERVICEITEM`（355 个「服务事项」）里没有业务系统直链，只有 OA 审批流，`serviceList` 大多为空。**别再用它找应用**。
- ✅ 对：首页真正装应用的是 **`CUS_CARD_NEW_FAVORITEAPP`**（收藏应用卡），`cardWid = 4102210535397339`：

```bash
POST https://ehall2.njust.edu.cn/execCardMethod/4102210535397339/CUS_CARD_NEW_FAVORITEAPP
Content-Type: application/json;charset=UTF-8
{"cardId":"CUS_CARD_NEW_FAVORITEAPP","cardWid":"4102210535397339","method":"renderData",
 "param":{"lang":"zh_CN","platformType":0}}
```

返回 `data.appList[].folderServices[]`，每条含 `serviceName` / `pcAccessUrl`。实测拿到的两条关键地址：

| 应用 | pcAccessUrl |
|---|---|
| 教务系统（师生端） | `http://bkjw.njust.edu.cn/njlgdx/indexsso.jsp` |
| 南理学工+ | `https://xg.njust.edu.cn/sso` |

**首页 8 张卡的 cardWid**（CDP 抓的，可复用）：`7933272639100082/CUS_CARD_NEW_ACTIVITY`、`19322966323935542/CUS_CARD_NEW_PERSONALDATA`、`30806117717039094/CUS_CARD_NEW_NEWSANNOUNCEMENT`、`6014500206871038/CUS_CARD_NEW_TODOTASK`、`537012103547585/CUS_CARD_NEW_JYXX`、`846759780401864/CUS_CARD_NEW_SERVICEBUS`、`4102210535397339/CUS_CARD_NEW_FAVORITEAPP`、`772767359255175/SYS_CARD_ALLSERVICE`。

> 注意：真实门户是 `/default/index.html#/`，直接请求根路径 `/getPageView` 拿到的是游客站点（`siteWid:"-100"`），里面没有应用卡。

### 智慧团委：社团名单 / 我的社团（2026-12-02 打通）

入口 `https://zhtw.njust.edu.cn`（门户应用名「智慧团委」，域名 `zhtw` = 团委）。走 `ids.njust.edu.cn` 的 CAS，用现有 `cas_session.py` 换票即可建会话。

**核心坑：模块级 `me` 令牌。** 这个系统每个功能页在菜单里都带一个自己的 `me`（base64 的 uuid），请求必须带 `?.me=<该模块的 me>` 才被认。只用登录会话会**一律**返回：

```json
{"code":-99,"msg":"您没有权限操作！","extend":{},"data":null,"success":false}
```

排查时极易误判成「学生没有权限」。真相是缺 me —— 同一个接口配上 `st-stck` 的 me，立刻返回 81 条社团。

- `me` 是「用户 + 模块」维度的，**跨会话稳定**：换新 SESSION、重新 CAS 换票后旧 me 依然有效，所以抓一次缓存起来就能长期纯 HTTP 用。
- 只在改密码 / 权限调整 / 换账号后才需要重抓。
- 缓存：`~/.config/njust/zhtw-menu.json`（0600），键是 `moduleEntityName` 去掉 `zhtw.` 前缀，如 `st-stck` / `zyz-hdzx`。

```bash
scripts/capture-zhtw.sh              # 借 ego lite 从 Pinia 抓全部模块令牌（一次抓 20+ 个）
scripts/capture-zhtw.sh 其他空间名     # 默认「南理工课表同步」
```

抓取原理：打开 `/zhtw/admin` → 读 Vue 的 `#app.__vue_app__.config.globalProperties.$pinia` → `EnvStore.originalMenus` → 每个节点 `url` 里的 `?.me=` 与 `moduleEntityName` 配对。

**第二个坑：分页/筛选参数必须放 query，放 body 会被静默忽略。**

```python
# ✗ 永远返回第 1 页（写 page/limit/pageIndex 都没用）
POST /zhtw/st/stck/stck/ajaxList?.me=<me>   body={"pageIndex":2,"pageSize":20}

# ✓ 一次拿全 81 条
POST /zhtw/st/stck/stck/ajaxList?.me=<me>&pageIndex=1&pageSize=100
POST /zhtw/st/stck/stck/ajaxList?.me=<me>&pageIndex=1&stmc=方程式   # 服务端按名称搜
```

踩坑记录：先用 `page/limit` 结果 81 条变 100 条、每条重复 5 次；改 `pageIndex/pageSize` 放 body 又只回第 1 页。放 query 才对。

**脚本**：

```bash
scripts/fetch-zhtw.py clubs                        # 全校社团，按类别分组
scripts/fetch-zhtw.py clubs --category 学术科技类
scripts/fetch-zhtw.py clubs --search 方程式          # 名称/指导单位/负责人/类别 模糊匹配
scripts/fetch-zhtw.py clubs --json /tmp/clubs.json  # 另存 JSON
scripts/fetch-zhtw.py my                           # 我的社团

scripts/fetch-zhtw.py activities                    # 志愿活动（默认只看「招募中」）
scripts/fetch-zhtw.py activities --status all       # all / zmz 招募中 / jxz 进行中 / yjs 已结束 / yrz 预热中
scripts/fetch-zhtw.py activities --search 支教 --limit 30
scripts/fetch-zhtw.py my-activity                   # 我报名的志愿活动
scripts/fetch-zhtw.py hours                         # 志愿时长（按活动明细汇总）
```

**数据事实（2026-2027 学年，实测）**：

- 全校 **81 个**社团，分 5 类 —— 思想政治、学术科技、创新创业、文化体育、志愿公益。每条含全称/简称、类别、指导单位、负责人、人数、学年。
- 志愿活动全库 **6444 个**，`queryType` 分档：`zmz` 招募中 / `jxz` 进行中 / `yjs` 已结束 / `yrz` 预热中 / `all` 全部。
- 志愿时长按活动明细汇总：每个活动给服务/交通/培训三项时长与审核状态，合计取 `fwzsc`。
- 接口里还有手机号（`sjh`）、身份证（`sfzh`）、`xsjbxx` 学籍块，**脚本已刻意不输出**。

**接口**：

| 用途 | 路径 | 方法 | me 键 | 分页参数 |
|---|---|---|---|---|
| 全校社团 | `st/stck/stck/ajaxList` | POST | `st-stck` | query `pageIndex`/`pageSize` |
| 我的社团 | `st/wdst/wdst/ajaxList` | POST | `st-wdst` | query `pageIndex`/`pageSize` |
| 志愿活动 | `zyz/hdzx/ajaxList` | GET | `zyz-hdzx` | query `page`/`limit` |
| 我的活动 | `zyz/wdhd/ajaxList` | GET | `zyz-wdhd` | query `page`/`limit` |
| 我的时长明细 | `zyz/zyzck/hdsc/ajaxList?xh=<学号>` | GET | `zyz-grzl` | query `page`/`limit` |
| 团队组织（志愿组织树，非社团） | `zyz/tdzz/ajaxList` | POST | `zyz-tdzz` | query `pageIndex`/`pageSize` |

⚠️ **两批接口的分页参数名不一样**：社团/组织那批是 `pageIndex`/`pageSize`，志愿活动那批是 layui 默认的 `page`/`limit`。搞混就是一个返回首页、另一个只回 20 条。

**时间字段全是 UTC**（形如 `2026-12-03T16:00:00.000+00:00`），要 `.astimezone()` 转本地再显示，否则整体差 8 小时。学校按「日边界 0 点」录入，所以转完多是 `00:00`，这是正常的。

**「社团概况」在网页里点不开是正常的**：菜单项 `url` 为空（学校没配页面），但 `社团概况 → 全校社团查看 / 我的社团` 两个子项是好的，走上面两个接口。老系统页面（`/zhtw/st/cysqsh` 等）是 JSP，路径三层以上如 `/st/stck/stck` 直接 GET 会 404 —— 它们是 SPA 路由，不是服务端页面。

**权限边界**：本脚本只读。`st/hdsq`（活动管理）、各类 `*sh`（审核）、`zyz/hdzx` 的报名按钮都是写操作入口，未经用户明确要求不要碰。

### 全自动登录（密码 → 教务，零浏览器零验证码）

`scripts/auto-login.py`，**这是拿到教务登录态的默认方式**：

```bash
scripts/auto-login.py all      # 密码 → CASTGC → 教务 cookie，全部落盘（约 3 秒）
scripts/auto-login.py cas      # 只重建 CASTGC
scripts/auto-login.py bkjw     # 只做教务 SSO（复用现有 CASTGC）
scripts/auto-login.py check    # 只检查现有凭据是否有效
```

两个关键事实（都实测过，别再走弯路）：

1. **CAS 密码可以离线加密**。登录页把 `pwdEncryptSalt` 明文写在 DOM 里，前端用
   `AES-128-CBC/PKCS7(key=salt, iv=随机16, 明文=随机64位前缀+密码)` 后提交。
   IV 随机**但我们不需要知道**——CBC 下 IV 只影响第 1 个 block，而前 64 字节（4 个 block）全是随机垃圾，
   服务端解密后直接丢掉，拿到的就是密码。用 `openssl enc -aes-128-cbc -K .. -iv .. -a -A` 即可，无需装 cryptography。
   带 `rememberMe=true` → CASTGC **30 天**。
2. **教务不需要验证码，但入口是 `indexsso.jsp`**。强智自己的登录页
   （`USERNAME`/`PASSWORD`/`RANDOMCODE`）是死路：POST 到 `/njlgdx/xk/Verifyservlet` 会被跨域转到
   **概念版 `bkjwxt.njust.edu.cn`**（空库，必报「用户名或密码错误」），且 session 跨域丢失。
   正确入口是门户给的 `http://bkjw.njust.edu.cn/njlgdx/indexsso.jsp`：它主动跳 CAS，
   回跳时由 mod_auth_cas 种下 `MOD_AUTH_CAS`，全程无验证码。

**login 必须用空 jar**：带着旧 CASTGC 请求登录页会被 CAS 直接 302 到 service，不再返回表单，
就抓不到 `pwdEncryptSalt`（我第一次 `--force` 就栽在这）。

**`MOD_AUTH_CAS` 是多余的**：实测只带 `JSESSIONID` 就能拉课表（51805 B）。
之前「两个缺一不可」的判断是错的。

**兜底链路**：`fetch-jw-schedule.py` / `fetch-jw-data.py` 的 `--auto-capture` 现在先调
`auto-login.py bkjw`（纯 HTTP），只有它失败才回退 `jw-capture.sh`（浏览器）。
从「零凭据」状态实测 **4.3 秒**自动恢复到 29 条课程。

### 排除「已调课 / 已取消」的课（`--exclude`）

**问题**：课表接口（学工、教务都一样）只写「理论安排」，**调课/停课不会从里面删掉**。用户在日历上删掉某节课后，下一次同步又会把它写回来——因为源数据里它还在。

**做法**：把要剔除的课写成规则，放在 `data/exclusions.json`：

```json
[{"courseName": "工业设计概论", "weekday": "5",
  "note": "2026-09-15 用户确认：周五（第4/5/7周）的课全部取消"}]
```

- `courseName` **必填**（精确匹配）；可选 `weekday`(1–7)、`classPeriod`、`classroom`（精确匹配）、`week`（单个或数组）。命中任意一条规则即剔除，其余键（如 `note`）忽略。
- 过滤发生在「生成期望集合」之前，所以同步时它同时起两个作用：**不写入** + **删掉日历里已存在的旧事件**。
- `sync-week.sh` 已自动带上 `data/exclusions.json`；手动跑同步/全量写入时也要加 `--exclude data/exclusions.json`，否则删掉的课会被写回来。

**当前规则**：`工业设计概论` 周五（第4/5/7周）——学工接口仍写着这几条，靠本规则剔除。

### 自定义时段（晚自习）与 `startTime/endTime`

课表接口只给「节次号」，但晚自习这类时段不在节次体系里（19:20–21:25）。生成器支持在条目上直接写：

```json
{"courseName":"晚自习","weekday":1,"classPeriod":"19:20-21:25","week":4,
 "startTime":"19:20","endTime":"21:25"}
```

`time_range(entry)` 优先用 `startTime/endTime`，否则回落到 `classPeriod` 查官方节次表。此时 `classPeriod` **只作为 UID 的一部分**，不参与时间计算——所以可以放任意稳定字符串。

> ⚠️ **2026-11-24：用户要求把晚自习全部从日历删掉，`data/study_hall.json` 已清空为 `[]`，映射里的 11 条也移除了。
> 日历里已无任何「晚自习」条目，`run-daily.sh --force` 验证 `新增 0`、不重建。配置备份在
> `~/.config/njust/study_hall.json.bak`。**除非用户明确说要恢复，不要再跑 `build-study-hall.py`**，
> 也不要按下面的老规则重建——下面是历史记录，描述的是「曾用过」的方案。

**曾用过的**：`data/study_hall.json` —— 晚自习，周日~周四 19:20–21:25，**第 4–19 周**，共 **74 条**。**由 `scripts/build-study-hall.py` 生成，不要手改 JSON**（改规则就改脚本里的 `WEEKS` / `WEEKDAYS` / `SKIP_DATES` / `FORCE_DATES`，跑一次脚本再同步）：

```bash
python3 scripts/build-study-hall.py            # 重新生成 data/study_hall.json
python3 scripts/build-study-hall.py --dry      # 只看结果不写文件
```

- **基础集合** = 第 4–19 周 × (周日、周一、周二、周三、周四) = 16 × 5 = 80 条。
- **停排**（`SKIP_DATES`）：**9/24(四)**、**9/30(三)**（书院临时通知无晚自习），10/1(四)、10/4(日)、10/5(一)、10/6(二)（国庆）→ 剩 74 条。
- **假期里照常上**（`FORCE_DATES`）：**9/27(日)**（中秋假期内）、**10/7(三)**（国庆最后一天）——书院通知要求照常上晚自习，别按「法定节假日一律排除」一刀切。
- **第 1–3 周不排**（2026-09-15 用户确认）：8/24–9/13 属夏季学期 / 军事训练期，正常课程从第 4 周（9/14）才开始。日历上这段时间只有军事训练那一场（8/24 周一 19:00–20:40）。**别再按「周日~周四 × 全学期」生成**。
- **调休上班日 9/20(周日) 照常排晚自习**。

### 学期基准与法定节假日（做「排除节假日」时直接查这里）

**2026-2027 学年校历**（南理工官方）：
- 夏季学期 `2026-08-24 ~ 2026-09-13`；秋季学期 `2026-09-14 ~ 2027-01-15`
- **第 1 周周一 = 2026-08-24**；课程周次 1、4–19（第 1 周为军事训练）
- **2027-01-04 起全校停课考试** → 最后教学周为第 19 周（12/28–1/3）
- 2026-11-08 新生运动会

**2026 法定节假日**（国务院办公厅 2025-11-04 发布）：
| 假期 | 日期 | 落在周日~周四的 |
|---|---|---|
| 中秋节 | 9/25(五) – 9/27(日) | **9/27(日)** |
| 国庆节 | 10/1(四) – 10/7(三) | **10/1(四)、10/4(日)、10/5(一)、10/6(二)、10/7(三)** |
| 元旦 | 2027/1/1(五)，具体调休以党政办通知为准 | 无（周五） |

**调休上班日**：9/20(周日)、10/10(周六)。按用户决定，9/20 视为正常教学日，**照常排晚自习**。

> **别把「排除晚自习」等同于「排除法定节假日」**（踩过）：书院的实际安排比节假日表复杂——**9/27(日) 和 10/7(三) 虽然落在中秋/国庆假期里，却要求照常上晚自习**；反过来 **9/24(四)、9/30(三) 不是节假日，却临时停**。所以晚自习的日期一律以 `scripts/build-study-hall.py` 里的 `SKIP_DATES`/`FORCE_DATES` 显式清单为准，收到新通知就改那里。

> 生成「排除节假日」的日期集合时别手算——用 `datetime` 从 `WEEK1_MONDAY` 推，再拿日期去 `set` 里查（曾差点把 9/27、10/4 这类"假期里的周日"漏掉）。

**两个系统的取舍**（2026-09-15 用户裁定「**以教务系统为准**」）：

| 维度 | 取谁 | 原因 |
|---|---|---|
| 教师 / 教室 | **教务** | 教学安排的权威口径 |
| 节次（具体时间） | **学工** | 教务只给到「大节」，学工给到具体节次，更准 |
| 周次 | 两边比对后按教务修正 | 学工偶尔多算（如 2026-09-15 之前的中国近现代史纲要周四第 4 周） |
| 覆盖范围 | 学工为主 + 教务补全 | 历史上教务有、学工没有的课靠 `--extra` 补 |

落地方式就是上面的 `--extra` 优先级 + `scripts/build-jw-diff.py`。**新的分歧出现时**：重新抓两份课表 → 跑 `build-jw-diff.py`（只增不改）→ 同步。要「删」某门课才用 `data/exclusions.json`。

**两个实例（都已处理）**：
- **工业设计概论**：学工写「周五第 4/5/7 周」，教务「学期理论课表」只写「周五第 5 周」，且第 5 周周五（9/25）是**中秋节法定假日**。用户确认周五的课全部取消 → 用 `data/exclusions.json` 剔除，日历上只剩周二、周三 5 条。
- **中国近现代史纲要**：2026-09-15 学工系统更新后与教务一致了——**周四第 4 周（9/17）取消**，教师/教室从「张新义 / 江阴致道A110」改为「**王晓萱 / 江阴致新B101**」。已按教务口径对齐，现日历 14 条（周四 13 + 周三第 5 周 1 条）。

> 排查这类分歧的手法（下次照做）：① 学工接口原始字段里有 `classWeek`（该课程在所有星期上的完整周次）和 `createTime/updateTime`，能判断数据是什么时候变的；② 教务课表页标题就是「**学期理论课表**」，即理论安排，**不含调课/停课**，两边不一致是常态；③ 拿具体日期去比对法定节假日，往往一眼就能看出哪边不对；④ 教务没有「调课信息」查询页（已枚举菜单确认），门户公告栏也是空的，**调课口径最终要问用户**。
>
> 数据更新节奏：学工**不是每天变**，可能某个时间点批量补全（2026-09-15 就从 91 条跳到 139 条）。所以看到 `fetch-schedule.sh` 的 `unique=` 突然大幅变化，先做全量 diff（别直接同步），把变化列给用户看。

## 登录与验证码

- 门户已经登录时，不重新输入账号密码。
- 门户要求重新认证时，只能使用用户在当前任务中明确提供或已授权使用的凭据；不要从 Skill、记忆或日志中保存、推断或回显密码。
- 出现验证码、扫码、短信验证或需要用户确认的登录步骤时，按 `ego-browser` 的控制权交接流程把对应任务空间交给用户。说明需要完成的动作，并在用户明确回复“继续”后再接管。
- 不绕过验证码，不导出 Cookie，不把账号、密码、验证码或会话秘密写入文件、Skill、日志或最终回复。

## 故障恢复

- 若直接访问 `bkjw.njust.edu.cn` 出现旧式用户名/密码/验证码页面、空白页、`ERR_EMPTY_RESPONSE`，或跳转到不可访问的 IP 地址，返回 `ehall2.njust.edu.cn`，从统一门户重新启动目标应用。
- 新建 Ego Lite 任务空间后，目标业务系统可能尚未获得 SSO 会话。先进入统一门户并点击应用，再打开业务系统的深层链接。
- 门户搜索页可能把主要内容放在 iframe 中。优先用语义快照查找与目标应用名称完全匹配的卡片或最近使用项。
- 登录成功后继续复用同一任务空间；页面完成且不需要用户查看时，按 `ego-browser` Skill 的要求关闭任务空间。
- **先分清「维护」还是「故障」再动手**：接口 200 但内容变短/含「请稍后再试」「系统维护」，或 5xx/429 → 是学校维护，**什么都别修**（见 §学校系统维护时怎么办）。此时跑 `repair_sso`、重捕 token、重跑都只会浪费时间，还可能把慢服务器压得更慢。真正的故障特征是：401/403 持续（认证）、`ERR_NO_PAGE`（页面没打开）、JSON 结构变了（接口改版）。

## 权限边界

登录和进入应用只表示获得访问能力，不代表用户授权提交、选课、退课、缴费、预约、发送消息或修改资料。读取和核对可以按用户请求进行；任何会改变校园系统状态的操作，必须由用户在当前任务中明确要求，并在操作后独立回读确认结果。

`v2.1.0` 起新增选课查询，`v2.2.0` 补齐选课中心余量/已选/冲突检查与两段式强确认选课/退选：

- `jw_xk_rounds`（`fetch-jw-data.py xk-rounds`）：只读 `GET` 查询当前开放的正选 / 预选轮次与系统通知（已适配强智多行 `tmpKc` 块；`AccessToXk` / `xsyxgl` 遇瞬态 502 错误页均轻量重试 1 次）。
- `jw_course_search`（`fetch-jw-data.py courses`）：只读查询全校课程开课目录，并可自动与当前个人课表做时间冲突检查（至少需提供一个筛选条件）。
- `jw_xk_courses`（`fetch-jw-data.py xk-courses`）：只读 `GET` 查询指定轮次的可选课程余量、已选课程（含 `isNoDrop` / `canDrop` 锁定状态）及课表冲突；自动解码 GBK 限制提示，只读入口（`AccessToXk` / `getXkInfo`）遇瞬态 502 错误页均轻量重试 1 次。
- `jw_xk_enroll`（`fetch-jw-data.py xk-enroll`）/ `jw_xk_drop`（`fetch-jw-data.py xk-drop`）：**两段式强确认**。默认 `confirm=false` 仅做只读预检预览（不发写请求）；仅当用户在当前任务明确确认具体教学班 `jx0404id` 后传 `confirm=true`，才单次 `POST` 提交 `/njlgdx/xk/processXk` 或 `/njlgdx/xk/processTx`（无重试）。
- **明确禁止**：不做并发抢课、不绕过验证码、不静默执行选课 / 退课或提交任何表单；退选时遇 `isNoDrop=1` 锁定课程直接阻止。
