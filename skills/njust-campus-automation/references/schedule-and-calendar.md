# 课表读取与日历同步

> [!WARNING]
> **历史文档（2026-10 版）**：本文保留课表 ↔ 日历的字段映射、节次时间表、周次推算和 `--extra` / `--exclude` 语义，这些仍然有效。但文中的 **CalDAV 直写、每天 07:00 定时、「当天幂等」** 已被取代——现行链路是 **纯 HTTP 抓取 → CalendarBridge（EventKit）写入 → launchd 每小时整点**，并有历史冻结、维护（rc4）/网络（rc5）分级。以 [HANDBOOK.md](HANDBOOK.md) 为准。
>
> 文中的 `scripts/`、`data/` 均相对 skill 根目录（`skills/njust-campus-automation/`）。

本文中的 scripts/ 和 data/ 均相对 skill 根目录。学期、节次、排除项为本地配置，每个新学期重新核对；维护 skill 不等于运行上传或定时同步。

## 查看课程表（南理学工+）

1. 门户搜索“南理学工”，点击“南理学工+”，进入 `https://xg.njust.edu.cn/`（SSO 免密）。
2. 走左侧菜单「功能列表」→ 服务类型「学生事务」→ 点击「课程与考试信息」。
3. 进入 `https://xg.njust.edu.cn/courseSchedule/course/list`，表单选「周次」后点「查询」查看对应周课表；左侧还有「考试信息查询」。

踩坑要点：

- 首页「速办通道」里同样有「课程与考试信息」卡片，但窗口较小时该行会被 `.apps-list`（`overflow: hidden`）裁剪掉，元素虽在 DOM 中却不可点。**必须走「功能列表」路径**，不要死磕首页卡片。
- 「周次」是 Element Plus 下拉（`.el-select-dropdown`，选项 1–21 周），需先展开再点选；浮层挂在 body 末尾，语义快照抓不到，要直接操作 `.el-select-dropdown__item`。
- 课表用 **div 网格**渲染（不是 `<table>`），`page.snapshot()` 读不到课程内容，不要据此判断“没课”。
- 开学前几周（如第 1–3 周）本就没有课，课程从第 4 周才开始；判断某周是否有课请看下面的接口。

### 程序化读取课表（推荐，无需截图）

课表数据与渲染无关，直接调接口最干净：

- 接口：`POST https://xg.njust.edu.cn/gateway/zovecenter-saip-xg-app-course-schedule/schedule/list-by-student`
- body：`{"schoolTerm":"2026-2027-1","beginYear":"2026","endYear":"2027","termNo":"1","studentNo":"<学号>","classWeek":<周次>}`；**服务端按 `classWeek` 过滤**，取哪周传哪周。
- 认证头 `H-Zove-Token` / `H-Zove-AppKey` / `H-Zove-TenantId` 等由前端 axios 注入，直接在页面里 fetch 会失败。做法：先 `page.cdp('Network.enable', {})` 并触发一次页面查询，从 `Network.requestWillBeSent` 里取出真实请求的 `headers` 与 `postData`，再用 `page.evaluate()` 在页面上下文带着同样的头重放 fetch。
- 返回 `data[]`，每条含 `weekday`（1–7）、`classPeriod`（如 `06-10`）、`courseName`、`teacherName`、`classroom`、`classWeek[]`。
- `data` 中可能出现**完全重复的条目**，需自行去重。
- **不要把 token 等认证头写入文件、日志或最终回复。**

上面这套已经脚本化，见下方 `scripts/fetch-schedule.sh`，一般不用手写。

### 把课表写入日历（iCloud / iCal）

用户明确要求写入日历后，优先复用现有 CalDAV 脚本；普通登录或查看课表不自动授权同步。

- 历史 WorkBuddy 环境曾遇到 Calendar 权限拒绝；这不是所有运行环境的永久限制。按当前权限选择已验证可用的方法。
- **改走 CalDAV 直连**。用户 Mac 上已有 vdirsyncer 同步 iCloud 日历，配置在 `~/.config/vdirsyncer/config`（用户名 + `password.fetch` 指向的密码文件，是 Apple 应用专用密码）。
- 用现有脚本的 CalDAV 客户端发出 PROPFIND（Depth: 1） 拿集合 UUID → `<displayname>` 映射。iCloud 账户根一般形如 `https://p233-caldav.icloud.com.cn/<分区号>/calendars/`，**注意 `.com.cn`**。
- 写事件：`PUT <账户URL>/calendars/<集合>/<uid>.ics`，进程内认证，`-H "Content-Type: text/calendar; charset=utf-8"`，`--data-binary @-`。新建返回 **201**，覆盖返回 204。iCloud 秒级同步，无需本机权限。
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

1. `scripts/fetch-schedule.sh` — 抓课表 → JSON。依赖已打开的课表页（先跑 `open-campus-app.sh`）。
2. `scripts/njust_schedule_to_ics.py` — JSON → `.ics` / 直写 iCloud 日历；带 `--sync` 比对模式、`--extra` 合并附加课程、`--exclude` 剔除已调课/取消的课。
3. `scripts/sync-week.sh` — **日更入口**：抓「本周+下周」并与日历对齐，相同不动、有差异才替换。
4. `scripts/run-daily.sh` — **无人值守入口**：确保 ego lite 在跑 → 调 `sync-week.sh` → 写日志 + 发系统通知；带当天幂等与并发锁。
5. `scripts/install-launchd.sh` / `scripts/uninstall-launchd.sh` — 注册 / 注销每天定时（launchd）。
6. `scripts/fetch-schedule-jw.sh` / `scripts/refresh-extra-courses.sh` — 读教务系统课表、刷新"教务独有课程"清单（见下节）。
7. `scripts/build-study-hall.py` — 生成晚自习数据（`data/study_hall.json`），改规则后跑一次再同步。
8. `scripts/build-jw-diff.py` — 对比学工/教务，把「两边冲突」的课时按**教务口径**补进 `data/extra_courses.json`（见下节）。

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
- `sync-week.sh` 是日更入口：自己算当前周次（第 1 周周一 = 2026-08-24）→ 打开课表页 → 抓本周+下周 → `--sync`。退出码 `0` 正常 / `2` SSO 过期需人工登录 / `3` 其他失败；末尾一定会打印一行 `RESULT=nochange|updated|need_login|error` 供上层（如自动化任务）判断。

**删除时必须按事件实际日期二次过滤**（踩过）：`REPORT` 的 `time-range` 为了时区安全前后各留了 1 天，会把相邻周次的事件也捞回来；如果直接「查询结果里不在期望集合的就删」，就会误删下周甚至更远周的课。一定要用事件自己的 `DTSTART` 日期判断是否真的落在目标周次区间内。

**认证头只存在于内存**：`fetch-schedule.sh` 不打印也不落盘任何 token；输出的 JSON 只含课表字段。改脚本时务必保持这一点。

### 改动范围的纪律（重要，用户明确要求）

> **2026-09-15 用户要求：「你以后修改时不要改日历的其他部分，因为有时我会自己加或者减。」**

所以每次动手都要先问自己「这次该动的范围是什么」，然后：

1. **只改被要求的课程** → `--only-course <课程名>`（可重复传）。同步时其余课程**一概不读不写**，连删除判断都跳过。
   ```bash
   python3 scripts/njust_schedule_to_ics.py --sync --json <课表.json> --weeks 1-21 \
       --calendar work --out "" --only-course 中国近现代史纲要
   ```
2. **只改被要求的周次** → `--weeks` 传窄范围（如 `--weeks 5`），别顺手写 `1-21`。
3. **大范围同步要显式确认**：`--sync` 跨度 > 4 周时脚本会**拒绝执行**，提示加 `--only-course` 或 `--wide`。这是防止「为了改一处，顺手对齐了全学期」。
4. **绝不碰没有 `njust-` 前缀的事件**。同步只管理自己写的条目，用户手工加/删的（含别的工具建的）一律不动。发现重复先分清是谁写的，别一律当自己的删（2026-09-15 踩过：Codex 建的「集体晚自习」与我们的条目重叠）。
5. **用户手工删掉某条 `njust-` 事件后**，它会被下次同步写回来。若确认要永久删掉，写进 `data/exclusions.json`（见 §排除已调课/取消的课）。
6. **动手前先预览**：先在脚本里算出「会新增/更新/删除哪些」，把清单给用户看，再执行。

### 无人值守（纯脚本定时，不经过 AI / Agent）

整条链路本来就是纯脚本（ego-browser CLI 驱动浏览器 + python3 读写 CalDAV），运行时**不需要任何大模型**。要做到全自动，只差一个系统级定时器：

```bash
scripts/install-launchd.sh          # 默认每天 07:00
scripts/install-launchd.sh 8 30     # 改成 08:30
scripts/uninstall-launchd.sh        # 注销（日历数据不动）
scripts/run-daily.sh                # 手动跑一次
scripts/run-daily.sh --force        # 忽略「今天已成功」标记强制跑
```

- 真正干活的是 `run-daily.sh`：**等网络就绪**（开机后 Wi-Fi 常未连上，最多等 60 秒，否则会误报失败）→ 确保 ego lite 在运行（没跑就 `open -a "ego lite"` 并等就绪）→ 调 `sync-week.sh` → 日志写 `~/Library/Logs/njust-schedule-sync/sync-YYYY-MM-DD.log`。
- **触发时机有两个**：① 每天 `StartCalendarInterval`（默认 07:00，睡眠错过会在唤醒后补跑）；② `RunAtLoad=true` → **每次登录都会跑一次**，补上「07:00 时机器是关机状态」漏掉的那次（关机不属于睡眠，`StartCalendarInterval` 补不了）。
- **为什么用 LaunchAgent 而不是 LaunchDaemon**：要驱动 ego lite 就得有图形会话，`open -a` 在登录前的 daemon 环境里起不来浏览器。所以「开机自启」实际落在「登录时自启」这一层，效果一致。
- **当天幂等**：成功过就在 `~/Library/Application Support/njust-schedule-sync/last_ok` 记下日期，同日再跑直接跳过（`--force` 可绕过）。配合 `StartCalendarInterval` 的「睡眠错过→唤醒补跑」语义，不会重复折腾日历。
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

### 教务系统（师生端）课表 + 补齐「学工系统没有的课」（`--extra`）

**背景**：日历主数据来自「南理学工+」的课表接口。但**体育、通用英语、国防特色通识教育、大学生心理健康教育指导**这类课在该接口里查不到，只存在于教务系统（`bkjw`）。这不是 bug，是两个系统的数据范围不同。要课表完整，必须两处合并。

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
scripts/refresh-extra-courses.sh    # 一键：抓学工 + 抓教务 → 比对 → 写 data/extra_courses.json
```
`refresh-extra-courses.sh` 会在临时空间里各开一次两个系统，比对口径是 **(课名, 星期, 周次)**：教务有、学工没有的即"教务独有课程"。教务调课后跑一次即可刷新。

**`--extra` 是必须的，不是可选**：同步的删除逻辑是「远端 `njust-` 事件不在期望集合里就删」。把教务口径的课写进日历后，如果不给同步喂 `--extra`，**下一次日更就会把它们全删掉**。因此：
- 数据文件：`data/extra_courses.json`（67 条 = 早期「教务独有课程」51 条 + 2026-09-15 新增的「教务口径覆盖」16 条）；
- `sync-week.sh` 已自动带上 `data/extra_courses.json` 与 `data/study_hall.json`；
- `--extra` **可重复传多个**（`action="append"`）；手动跑同步时也要记得加。

**`--extra` 的优先级：同一课时以 `--extra` 为准**（2026-09-15 用户定「以教务系统为准」）。去重键是「**课名 + 星期 + 周次**」，**不含节次**：教务只给到大节、学工给到具体节次，所以节次（时间）沿用学工的，教师/教室用教务的。命中时主源那条被丢弃，只留 `--extra` 那条。

> 为什么必须这样（踩过）：两边 `courseNo` 不同 → UID 不同。2026-09-15 学工系统一夜之间把原本「教务独有」的课全补上了，若按旧规则（主源优先）跑一次同步，就会凭空「删旧+建新」几十条，甚至两边都写进去变成重复。改用「`--extra` 优先」后，日历保持原样、零抖动。
>
> 反过来，**教务里有、学工口径不同的教师/教室**也要靠这套机制落地：用 `scripts/build-jw-diff.py --sg <学工.json> --jw <教务.json>` 生成覆盖条目（它只增不改，已有条目一律不动），再跑同步。

**写入日历**（新补充的课）：
```bash
python3 scripts/njust_schedule_to_ics.py --json data/extra_courses.json --all --upload --out /tmp/njust-extra-ics
```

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

**已在用的**：`data/study_hall.json` —— 晚自习，周日~周四 19:20–21:25，**第 4–19 周**，共 **74 条**。**由 `scripts/build-study-hall.py` 生成，不要手改 JSON**（改规则就改脚本里的 `WEEKS` / `WEEKDAYS` / `SKIP_DATES` / `FORCE_DATES`，跑一次脚本再同步）：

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

