**简体中文** | [English](GUIDE.en.md)

# 南理工教务 MCP 使用指南

[返回首页](../README.md) · [首次配置](#setup) · [接入 MCP](#mcp) · [Mac 自动化](#macos) · [排障](#help)

MCP 负责按需查询，校园自动化 Skill 负责同步、配置和排障。两者共用本机凭据，可以单独使用。MCP 会调用 Skill 目录里的取数脚本，**请保留完整仓库**。只查数据时，无需把 Skill 注册到客户端。

<a name="setup"></a>

## 首次配置

准备 Python 3 和 OpenSSL。配置向导和部分辅助脚本使用 `/bin/zsh`。MCP 还需要 Node.js 18+ 和支持本地 stdio 服务的客户端。下面的命令都从仓库根目录执行。

```bash
git clone https://github.com/DrivingGodJ/njust-jw-mcp.git
cd njust-jw-mcp
./skills/njust-campus-automation/scripts/setup.sh --skip-launchd
```

按提示在终端输入自己的学号和统一身份认证密码。向导会保留已有凭据，初始化缺少的数据文件，检查 CalendarBridge 并打印 MCP 配置片段。`--skip-launchd` 跳过定时任务安装。只用 MCP 时可以忽略 CalendarBridge 提示。

- **凭据**　`~/.config/njust/credential.json` 是明文文件，权限为 `0600`。手动配置时，在本机编辑该文件，填入 `{"studentNo":"YOUR_ID","password":"YOUR_PASSWORD"}` 对应的值。请勿把密码发给 AI。
- **学期**　同步前核对 `~/.config/njust/config.json` 的 `termStart`（第 1 周周一，格式为 `YYYY-MM-DD`）和 `calendar`（目标日历）。每学期更新一次起始日期。
- **数据去向**　服务在本机运行，查询会访问学校系统，结果会交给客户端。云端模型、iCloud 日历和备忘录可能按各自设置同步数据。`jw_profile` 会遮盖身份证、电话等部分字段，结果仍可能含个人信息。不要公开日志原文、凭据、会话缓存、真实学号、Apple ID 或本地数据文件。

## MCP

先完成[首次配置](#setup)。将下方的 `/absolute/path/to` 换成仓库父目录的绝对路径。保留客户端中已有的其他服务。

**Codex**　将以下配置合并到 `~/.codex/config.toml`。

```toml
[mcp_servers.njust-jw]
command = "node"
args = ["/absolute/path/to/njust-jw-mcp/mcp/index.mjs"]
```

**使用 JSON 的客户端**　如果客户端使用 `mcpServers`（如 Claude Desktop、WorkBuddy 或 Antigravity），在已有配置中加入 `njust-jw` 项。向导输出的片段可以直接放在 `mcpServers` 内。

```json
{
  "mcpServers": {
    "njust-jw": {
      "command": "node",
      "args": ["/absolute/path/to/njust-jw-mcp/mcp/index.mjs"]
    }
  }
}
```

重启客户端或重新连接服务。先调用 `jw_status` 核对脚本、解释器和文件权限。它默认不联网，只有实际查询才能验证学校登录。旧配置仍可使用根目录的 `index.mjs`。

### 试一次课表与教室联查

1. 调用 `jw_schedule`，传入 `{"weeks":[8]}`。查看周三第 6、7 节有没有课。
2. 如果有空，调用 `jw_classrooms`，传入 `{"week":8,"weekday":3,"slot":"0607","campus":"4y"}`。结果中的 `freeRooms` 是该时段的空教室列表。
3. 江阴校区为 `4y`（默认），孝陵卫为 `01`。加入 `"match":"致真"` 可按教室名筛选。空闲信息来自教室课表，查询不会预约教室。

<a name="tools"></a>

### 16 个工具

| 用途 | 工具与范围 |
| --- | --- |
| 上课与考试 | `jw_schedule` 按周查课表，`jw_classrooms` 查占用，`jw_exams` 查场次、考场和座位 |
| 学业 | `jw_grades` 按学期或课程查成绩，`jw_plan` 查培养方案，`jw_profile` 查学籍 |
| 校园生活 | `jw_clubs` 查社团，`jw_activities` 查志愿活动，`jw_volunteer_hours` 查服务记录与合计 |
| 系统入口 | `jw_modules` 列出可用菜单，`jw_page` 访问 `/njlgdx/` 下的页面，`jw_open_app` 用 EgoLite 打开校园应用 |
| 登录与诊断 | `jw_status` 自检，`jw_refresh_login` 更新教务会话，`jw_zhtw_capture` 刷新智慧团委令牌，`jw_repair_sso` 恢复学工访问 |

工具会提供 MCP `annotations`。登录操作会更新本机缓存，`jw_page` 支持 POST，使用前请确认请求范围。详见 [MCP 参数与错误格式](../mcp/README.md)。

## macOS

先完成[首次配置](#setup)。以下操作可以脱离 MCP 运行。只想用脚本时，可直接跳到定时任务。

### 让 AI 客户端识别 Skill

复制或软链接整个 [njust-campus-automation](../skills/njust-campus-automation/) 目录到客户端的 skills 目录。以下以 Codex 为例，目标已存在时先检查原有安装。

```bash
SRC="$PWD/skills/njust-campus-automation"
mkdir -p ~/.codex/skills
ln -s "$SRC" ~/.codex/skills/njust-campus-automation
```

其他客户端可按实际设置替换目标目录，例如 Claude Code 的 `~/.claude/skills`、WorkBuddy 的 `~/.workbuddy/skills` 或 Antigravity 的 `~/.gemini/antigravity/skills`。重新加载后可以说「帮我检查南理工课表同步的配置」。

### 选择定时任务

| 任务 | 默认频率 | 写入条件 |
| --- | --- | --- |
| 课表与考试 → iCloud 日历 | 每小时整点 | 另行安装 `~/Applications/CalendarBridge.app` 并授予日历访问权限。仓库仅附带调用脚本 |
| 成绩 → Apple 备忘录 | 每天 08:00 | 运行 `osascript` 的进程需获得控制备忘录的自动化权限 |

先预览安装配置。这里的 `--dry-run` 只预览定时任务，不会列出日历事件差异。

```bash
./scripts/install-launchd.sh --dry-run
./scripts/install-grades-launchd.sh --dry-run
```

确认目标与权限后，去掉对应命令的 `--dry-run` 安装所需任务。安装后可能立即运行。将参数换成 `--status` 可查看状态。卸载前可用 `./scripts/uninstall-launchd.sh --all --dry-run` 预览，去掉 `--dry-run` 会卸载两项任务，保留已写入的日历数据。

**日历变更**　同步可能新增、改写或删除程序管理的日程。手动删除的未来课程可能重新出现。请保留事件映射与快照，永久排除课程时使用 `exclusions.json`。同步范围、预览与历史事件保护见 [Skill 操作规则](../skills/njust-campus-automation/SKILL.md)。

**备忘录变更**　同步会更新已有笔记正文，个人批注请另存。培养方案单独导出，先运行 `python3 ./scripts/sync-plan-note.py --dry-run` 预览，去掉 `--dry-run` 才写入。默认优先读缓存，加 `--refresh` 重新获取。写入失败时可能在 `~/Documents/南理工培养方案.html` 留下副本。

### 本地课程数据

[数据模板](../skills/njust-campus-automation/data/) 以 `.json.example` 结尾。真实 `data/*.json` 已被 Git 忽略。优先检查 `NJUST_DATA_DIR` 或配置里的 `dataDir`，其次为有真实数据的 Skill 数据目录、仓库根目录的 `data/` 和 `~/.config/njust/data`。

- `exclusions.json` 按课程名和可选的周次、星期、节次等条件排除课程。
- `study_hall.json` 添加自定义时段，默认是空列表。可使用 `build-study-hall.py` 生成。
- `extra_courses.json` 仅在回退到学工或浏览器时补课。教务主源不加载它。旧版 `refresh-extra-courses.sh` 已弃用。

<a name="help"></a>

## 排障与维护

```bash
./scripts/setup.sh --check
./scripts/doctor.sh --offline
```

需要测试学校连通性时，运行 `./scripts/doctor.sh` 或调用 `jw_status` 并传入 `{"probe":true}`。找不到脚本时，设置 `NJUST_JW_SCRIPTS` 指向包含 `auto-login.py` 的目录。用 `NJUST_PYTHON` 指定解释器。

| 现象 | 处理 |
| --- | --- |
| `auth_failed`、`need_login` 或 `need_repair` | 核对凭据，按出错的系统选择相应的登录工具。遇到验证码、扫码或短信验证时手动完成 |
| `maintenance` 或网关维护 | 等待学校恢复。课表与考试同步优先用教务，学工作为回退。学工单侧故障时教务可能仍可用。保留快照，避免反复登录 |
| `network_error` 或 `network` | 检查网络、DNS 和代理后稍后重试 |
| 备忘录报 `-10004` | 检查实际执行进程的自动化权限。终端和后台任务的授权可能不同 |

通常可以直接登录并刷新会话，无需打开浏览器。智慧团委通过 `/zhtw/ctx` 获取各模块的 `me` 令牌，缓存在 `~/.config/njust/zhtw-menu.json`（`0600`）。令牌失效时查询脚本会尝试刷新一次。社团分页用 `pageIndex` / `pageSize`，志愿活动用 `page` / `limit`，均放在查询参数中。设置 `NJUST_NO_BROWSER=1` 可禁用登录工具的浏览器回退。主动打开校园应用仍需要 EgoLite。

日志在 `~/Library/Logs/njust-schedule-sync/`。课表任务 `run-daily.sh` 的 `sync-*.log` 记录 `RESULT=`，其中 `updated` 和 `nochange` 表示成功。成绩任务 `run-grades.sh` 的 `grades-*.log` 查看结束退出码。成绩任务还会执行 `~/.config/njust/pending-hook.sh` 并将它改名为带时间戳的 `.done` 文件，务必先核对来源。

如需立即重跑已安装的任务，按需选一行。以下命令使用默认标签，`-k` 会中断正在运行的同名任务并重新启动，可能写入日历或备忘录。

```bash
launchctl kickstart -k gui/$(id -u)/com.$(id -un).njust-schedule-sync
launchctl kickstart -k gui/$(id -u)/com.$(id -un).njust-grades-sync
```

学校系统升级可能影响登录或查询。维护时可用 `npm test` 运行本地测试，并查阅[操作手册](../skills/njust-campus-automation/references/HANDBOOK.md)和[技术笔记](../skills/njust-campus-automation/references/NOTES.md)。
