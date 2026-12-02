**简体中文** | [English](README.en.md)

# 南理工教务 MCP

把南京理工大学教务系统和智慧团委接进任何支持 MCP 的 AI 客户端——课表、成绩、考试、学籍、培养方案、空闲教室、社团、志愿时长，一句中文就能问出来，不用开浏览器、不用每次输密码。

仓库里另带两条 launchd 定时任务：把课表和考试推进 iCloud 日历、把成绩和培养方案写进备忘录。它们独立运行，不走 MCP。

## 装上之后，能这样问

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

培养方案返回的样子：

```json
{
  "totalCourses": 52,
  "totalCredits": 168,
  "terms": [
    { "semester": "2027-2028-1", "count": 12, "credits": 24 },
    { "semester": "2027-2028-2", "count": 11, "credits": 22.5 }
  ],
  "emptyTerms": ["2027-2028-3"]
}
```

## 不需要浏览器，也不用反复输密码

学校的统一身份认证每次登录都要一个动态 salt，密码还得在浏览器里加密。这个项目把那一整套搬到了命令行：

1. 从登录页取出 `pwdEncryptSalt`，用 `AES-128-CBC` 在本地加密「64 位随机串 + 密码」；
2. 换到 CAS 的 `CASTGC`（勾了 30 天免登录）；
3. 再经教务的 `indexsso.jsp` 换成教务会话。

全程纯 HTTP，约 3–4 秒，没有验证码。会话过期时工具会自己重建，你只会看到一次多等两秒。

## 安装

**依赖**：Node.js 18+、`python3`（macOS 自带）、`openssl`（系统自带）。

```bash
git clone https://github.com/DrivingGodJ/njust-jw-mcp.git
cd njust-jw-mcp
```

写一份凭据（只存在你本机，权限 600）：

```bash
mkdir -p ~/.config/njust
cat > ~/.config/njust/credential.json <<'EOF'
{ "studentNo": "你的学号", "password": "统一身份认证密码" }
EOF
chmod 600 ~/.config/njust/credential.json
```

在客户端里注册（以 `~/.workbuddy/mcp.json` 为例，Claude Desktop 用 `claude_desktop_config.json`，字段同为 `mcpServers`）：

```json
{
  "mcpServers": {
    "njust-jw": {
      "command": "node",
      "args": ["/绝对路径/njust-jw-mcp/index.mjs"]
    }
  }
}
```

注册后重开客户端，问一句「我这周有什么课」就能验证。

**可选环境变量**：`NJUST_JW_SCRIPTS`（覆盖脚本目录）、`NJUST_PYTHON`（指定 python 解释器）。

### 准备 `data/`

`data/` 放的是本机课表数据，不进仓库（含课程名、教师、教室）。仓库里只有 `*.example.json`，首次使用自己生成：

| 文件 | 内容 | 怎么来 |
|---|---|---|
| `data/extra_courses.json` | 教务系统独有、学工接口查不到的课（体育、通用英语、国防通识等） | `./scripts/refresh-extra-courses.sh` |
| `data/study_hall.json` | 晚自习这类自定义时段，默认空 | `./scripts/build-study-hall.py` |
| `data/exclusions.json` | 手工排除的课程（如某周已取消的课） | 手写，格式见示例 |

缺文件不影响其它功能——`sync-week.sh` 对每个文件都有 `[ -f ]` 判断，缺了就跳过。

## 工具一览

| 工具 | 作用 |
| --- | --- |
| `jw_schedule` | 本学期课表，可按周次筛选，输出文本或 JSON |
| `jw_grades` | 课程成绩，可按学期、课程名过滤 |
| `jw_exams` | 考试安排：场次、时间、考场、座位号 |
| `jw_profile` | 学籍卡片（身份证、考号按首尾打码） |
| `jw_plan` | 培养方案 / 执行计划，逐学期课程与学分 |
| `jw_classrooms` | 全校教室占用，可查某天某时段空闲教室 |
| `jw_modules` | 当前账号可用的功能菜单，接新功能前先看它 |
| `jw_page` | 通用站内页面抓取，返回标题、表格、链接、正文 |
| `jw_refresh_login` | 重建登录态（自动登录失败才回退浏览器） |
| `jw_clubs` | 智慧团委：全校社团 / 我的社团，可按类别、关键词过滤 |
| `jw_activities` | 智慧团委：志愿活动，按状态（招募中 / 进行中 / 已结束）查询 |
| `jw_volunteer_hours` | 智慧团委：我的志愿时长（逐活动 + 合计） |
| `jw_zhtw_capture` | 抓智慧团委的模块令牌，首次使用或换设备时跑一次 |
| `jw_open_app` | 在 ego lite 里打开任意校园应用，复用已登录 SSO |
| `jw_repair_sso` | 学工 SSO 自愈：密码重建 CASTGC 再注入浏览器 |

### 定时任务不在这 15 个 tool 里

「课表 + 考试 → iCloud 日历」「成绩 → 备忘录」「培养方案 → 备忘录」是**仓库内的独立程序**，由 launchd 触发，与 MCP 无关——它们本来就该无人值守地跑，塞进 tool 只会让每次调用阻塞会话、还要轮询日志。

```bash
./scripts/install-launchd.sh          # 课表 + 考试，每小时整点（本小时成功过则跳过）
./scripts/install-grades-launchd.sh   # 成绩巡检，每天 08:00
```

| 任务 | 程序 | 日志 |
|---|---|---|
| 课表 + 考试 → 日历 | `scripts/run-daily.sh` | `~/Library/Logs/njust-schedule-sync/sync-*.log` |
| 成绩巡检 → 备忘录 | `scripts/run-grades.sh` | `~/Library/Logs/njust-schedule-sync/grades-*.log` |

想立刻跑一次：

```bash
launchctl kickstart -k gui/$(id -u)/com.drivinggodj.njust-schedule-sync
launchctl kickstart -k gui/$(id -u)/com.drivinggodj.njust-grades-sync
```

两条路径的权限模型不同，改脚本时值得知道：

| 目标 | 通道 | 沙箱进程能否直接写 |
|---|---|---|
| iCloud 日历 | `~/Applications/CalendarBridge.app`（已授权的 EventKit 桥） | ✅ 可以 |
| Apple 备忘录 | `osascript` | ❌ 被 TCC 拦（`-10004`） |

写备忘录必须有 AppleEvent 权限，只有 launchd 启起来的进程才有。要临时写一条，把脚本丢进 `~/.config/njust/pending-hook.sh` 再 `kickstart` 上面那个 grades 任务，`run-grades.sh` 会先跑它、跑完改名 `.done`。

### 智慧团委（社团 / 志愿）

`bkjw` 和 `zhtw` 是两套后台。`zhtw.njust.edu.cn` 的每个功能页在菜单里都带一个自己的 `me`（base64 uuid），接口必须带 `?.me=<该模块的 me>` 才被认，只带登录会话一律返回 `{"code":-99,"msg":"您没有权限操作！"}`。

这些令牌纯 HTTP 拿不到（菜单接口本身也被同一套权限拦住），所以第一次要借一次浏览器从页面的 Pinia 里读出来：

```bash
./scripts/capture-zhtw.sh          # 默认任务空间「南理工课表同步」，约 10 秒
```

抓到后写进 `~/.config/njust/zhtw-menu.json`（600）。`me` 是「用户 + 模块」维度的长期令牌，**跨会话稳定**——换 SESSION、重新换票都不影响，只有改密码或权限调整后才需要重抓。

还有一个坑：两批接口的分页参数名不一样，放 body 会被静默忽略、永远回第 1 页。社团那批用 query `pageIndex`/`pageSize`，志愿活动那批用 `page`/`limit`。脚本里已经处理好了。

## 一些边界

- **非官方项目**。用的是教务系统面向学生的公开页面与接口，学校升级可能让它失效，届时需要跟着改。
- **只在你本机运行**。数据不经过任何服务器，也不会被上传；MCP 服务器只做「取回并结构化」。
- **凭据是明文的**。`credential.json` 权限 600，但内容没加密。介意的话把它放进钥匙串或磁盘加密卷，再加个开机解锁的包装脚本。
- **只用自己的账号**。别借给别人跑，学校侧看到的是同一个会话。
- 身份证号、准考证号在 `jw_profile` 里已做打码处理，但这只是减少误展示，不改变数据本身在你本机的性质。

## 进一步了解

| 想了解什么 | 去哪里看 |
| --- | --- |
| 完整操作手册：两条定时任务的细节、退出码语义、TCC 坑、各类脚本的用法 | [操作手册](docs/HANDBOOK.md) |
| 踩过的坑：CAS 加密细节、强智表单陷阱、学期下拉不全 | [技术笔记](docs/NOTES.md) |
| 日历字段映射与幂等策略 | [日历同步](docs/schedule-and-calendar.md) |
| 问题反馈 | [Issues](https://github.com/DrivingGodJ/njust-jw-mcp/issues) |

MIT License。校内系统的接口细节随学校版本变化，欢迎提 issue 补充你遇到的差异。
