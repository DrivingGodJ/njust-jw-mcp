# njust-jw-mcp · MCP 服务器

南京理工大学教务（bkjw）+ 智慧团委（zhtw）的 MCP 服务器（当前版本 `2.2.0`）。stdio 传输，Node.js ≥ 18，纯 HTTP 登录，不需要浏览器、不需要验证码。

> **分工**：MCP 只做「查询 + 交互式操作」。课表/考试→日历、成绩/培养方案→备忘录 这类无人值守的 launchd 定时同步属于配套的 [`njust-campus-automation` skill](../skills/njust-campus-automation/)，**不会**出现在这里。首次配置、排障请用 skill 里的 `scripts/setup.sh` / `scripts/doctor.sh`。
>
> **选课安全边界**：`jw_xk_rounds`、`jw_xk_courses`、`jw_course_search` 严格只读；`jw_xk_enroll` / `jw_xk_drop` 采用**两段式强确认**（默认 `confirm: false` 仅预览课程、实时余量、冲突与 `canDrop`，绝不提交；必须经用户明确确认具体教学班后才可传 `confirm: true` 执行单次请求）。**不做**并发抢课、**不绕过**验证码、**不静默**选课 / 退课。

## 工具（21 个）

标注列：`R` 只读 · `W` 会改本地会话/浏览器状态（非破坏性）。所有工具都带 MCP `annotations`（`readOnlyHint` / `destructiveHint` / `idempotentHint` / `openWorldHint`）。

### 教务（bkjw）

| 工具 | | 作用 | 参数 |
| --- | --- | --- | --- |
| `jw_schedule` | R | 本学期课表（教务口径，含体育/英语/通识） | `weeks?: int[1..30]`、`format?: text\|json` |
| `jw_grades` | R | 课程成绩 | `semester?: "2027-2028-1"`、`course?` |
| `jw_exams` | R | 考试安排：场次、时间、考场、座位号 | — |
| `jw_profile` | R | 学籍卡片（身份证/电话等已打码） | — |
| `jw_modules` | R | 当前账号可用的功能菜单与路径 | — |
| `jw_plan` | R | 培养方案 / 执行计划，逐学期课程与学分 | `semester?`、`years?: 1..8`、`startYear?`、`detail?` |
| `jw_classrooms` | R | 教室占用 / 某时段空闲教室 | `week: 1..30`（必填）、`semester?`、`campus?: 4y\|01`、`match?`、`weekday?: 1..7`、`slot?: 010203\|0405\|0607\|080910\|111213` |
| `jw_xk_rounds` | R | 只读查询当前开放的正选 / 预选选课轮次、参数与系统通知 | — |
| `jw_xk_courses` | R | 只读查询指定开放轮次的可选课、实时余量、已选课与冲突标记 | `round?` / `jx0502zbid?`（至少一项）、`jx0502id?`、`xklb?`、`course?`、`teacher?`、`classroom?`、`onlyAvailable?`、`onlyNoConflict?`、`includeSelected?`（默认 `true`）、`limit?`（1..200）、`format?: json\|text` |
| `jw_xk_enroll` | W | 单次选课提交（默认仅预览，显式 `confirm: true` 才 POST `processXk`） | `jx0404id`（必填）、`round?` / `jx0502zbid?`、`jx0502id?`、`xklb?`、`confirm?`（默认 `false`） |
| `jw_xk_drop` | W | 单次退选提交（高危；默认仅预览与检查 `canDrop`，显式 `confirm: true` 才 POST `processTx`） | `jx0404id`（必填）、`round?` / `jx0502zbid?`、`jx0502id?`、`xklb?`、`confirm?`（默认 `false`） |
| `jw_course_search` | R | 只读检索全校课程开课目录，并自动与当前个人课表做时间冲突检查（至少需提供一个筛选条件） | `semester?`、`course?`、`teacher?`、`classroom?`、`dept?`、`studentDept?`、`attribute?: 1..6\|9`、`weekday?: 1..7`、`weekStart?: 1..30`、`weekEnd?: 1..30`、`periodStart?: 1..13`、`periodEnd?: 1..13`、`checkConflicts?`（默认 `true`）、`onlyNoConflict?`（默认 `false`）、`limit?`（1..200，默认 50）、`format?: json\|text` |
| `jw_page` | | 通用站内页面抓取（返回标题/表格/链接/正文） | `path`（必填，必须以 `/njlgdx/` 开头）、`method?: GET\|POST`、`data?` |
| `jw_refresh_login` | W | 重建登录态：密码→CAS→教务 session（约 3–4 秒），失败才回退浏览器 | `space?` |

### 智慧团委（zhtw）

| 工具 | | 作用 | 参数 |
| --- | --- | --- | --- |
| `jw_clubs` | R | 全校社团 / 我的社团 | `mine?`、`category?`、`search?`、`format?` |
| `jw_activities` | R | 志愿活动（默认「招募中」） | `status?: yrz\|zmz\|jxz\|yjs\|all`、`mine?`、`search?`、`limit?`（≤100）、`format?` |
| `jw_volunteer_hours` | R | 我的志愿时长（逐条 + 合计） | `format?` |
| `jw_zhtw_capture` | W | 纯 HTTP 刷新模块令牌 `me`（`/zhtw/ctx`，约 3 秒，无需浏览器；仅接口改版才回退浏览器） | `space?` |

### 交互式操作

| 工具 | | 作用 | 参数 |
| --- | --- | --- | --- |
| `jw_open_app` | W | 在 ego lite 里打开校园应用，可深链、可截图 | `space?`、`app?`、`deeplink?`（http/https）、`screenshot?`（绝对路径） |
| `jw_repair_sso` | W | 学工（xg）自愈：纯 HTTP 重建 CASTGC + 重铸网关令牌（几秒，无需浏览器）。设 `NJUST_NO_BROWSER=1` 可彻底禁用浏览器兜底；学校网关维护时无效 | `space?` |

### 自检

| 工具 | | 作用 | 参数 |
| --- | --- | --- | --- |
| `jw_status` | R | **纯只读、零网络**的本地自检（见下） | `probe?: boolean`（默认 `false`） |

#### `jw_status`

排障先调它。默认只看本机文件，不读取、不返回任何密码/cookie/令牌内容：

- `files[]`：`~/.config/njust/` 下 `credential.json`、`cas-jar.txt`、`jw-cookie.json`、`auth-cache.json`、`zhtw-menu.json`、`exam-template.json`、`plan-cache.json`、`config.json` 的 `exists` / `mode`（如 `0600`）/ `permsOk` / `age`；密钥类文件权限宽于 `0600` 会进 `issues`。
- `logs.sync` / `logs.grades`：`~/Library/Logs/njust-schedule-sync/` 里最新日志的 `RESULT=` 值，以及是否出现静默回退浏览器（`获取: 浏览器`）。
- `scripts`（解析到的脚本目录、来源、是否缺文件、`doctor.sh` 是否可用）、`python`、`server`（版本、Node）。
- `ok`、`issues[]`（机器可读）、`hints[]`（该做什么）。
- `probe: true`：额外运行 skill 的 `doctor.sh --json` 做连通性诊断（会访问学校服务器，较慢），结果放在 `probe`。

## 错误格式

失败时 `isError: true`，文本是 JSON：`{"error":{"kind","message","exitCode?","retryable?","hint?","detail?","tool"}}`。

| `kind` | 触发 | 该怎么办 |
| --- | --- | --- |
| `invalid_argument` | 入参不合法（路径、周次、枚举等） | 修正参数 |
| `auth_failed`（退出码 2） | 会话/令牌失效 | `jw_refresh_login`（zhtw 类则 `jw_zhtw_capture`） |
| `maintenance`（退出码 4） | 学校系统维护 / 网关 503 | **不要重试**，也别 `jw_repair_sso`，稍后再查 |
| `network_error`（退出码 5） | 连接中断 / DNS / 超时 | 稍后重试 |
| `missing_credential` | 缺 `~/.config/njust/credential.json` | 运行 skill 的 `scripts/setup.sh` |
| `scripts_not_found` / `spawn_failed` | 脚本目录或解释器不对 | 看 `jw_status`，设 `NJUST_JW_SCRIPTS` / `NJUST_PYTHON` |
| `timeout` / `script_error` / `bad_output` | 脚本超时 / 失败 / 输出非法 | 看 `detail` |

协议层：畸形 JSON → `-32700`；未知方法 → `-32601`；未知工具 → `-32602`。

## 安装与配置

先写凭据（只存本机，权限 600；也可以用 skill 的 `scripts/setup.sh` 交互式完成）：

```bash
mkdir -p ~/.config/njust
cat > ~/.config/njust/credential.json <<'EOF'
{ "studentNo": "你的学号", "password": "统一身份认证密码" }
EOF
chmod 600 ~/.config/njust/credential.json
```

客户端配置（`/绝对路径/` 换成仓库位置；`mcpServers` 的字段各客户端相同）：

**WorkBuddy**（`~/.workbuddy/mcp.json`）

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

**Claude Desktop**（`~/Library/Application Support/Claude/claude_desktop_config.json`）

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

**Antigravity**（`~/.gemini/antigravity/mcp_config.json`，或在 MCP 设置里添加）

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

**Codex**（`~/.codex/config.toml`）

```toml
[mcp_servers.njust-jw]
command = "node"
args = ["/绝对路径/njust-jw-mcp/mcp/index.mjs"]
```

根目录的 `index.mjs` 是兼容垫片（`import './mcp/index.mjs'`），旧配置里写 `/绝对路径/njust-jw-mcp/index.mjs` 仍然有效。注册后重开客户端，问一句「我这周有什么课」，或直接调 `jw_status` 验证。

### 环境变量

| 变量 | 作用 |
| --- | --- |
| `NJUST_JW_SCRIPTS` | 脚本目录（须含 `auto-login.py`）。默认自动探测，见下 |
| `NJUST_PYTHON` | Python 解释器，默认 `/usr/bin/python3` |

脚本目录探测顺序（每个候选都必须含 `auto-login.py`）：`$NJUST_JW_SCRIPTS` → `<服务器目录>/scripts` → `<服务器目录>/../skills/njust-campus-automation/scripts` → `<服务器目录>/../scripts`。因此同一份 `index.mjs` 在仓库 `mcp/`、根垫片、以及复制到别处并配了 `scripts` 软链接的部署副本里都能工作。

子进程环境会自动补齐 `PATH`（`~/.local/bin`、`/usr/local/bin`、`/opt/homebrew/bin`、`/usr/bin`、`/bin`），并把 `NJUST_JW_SCRIPTS` 传给脚本；`*.sh` 一律经 `/bin/zsh` 调用，不依赖可执行位。

### 部署副本（可选）

只想把 `index.mjs` 放到别处的话：

```bash
mkdir -p ~/some/dir && cp mcp/index.mjs mcp/package.json ~/some/dir/
ln -s /绝对路径/njust-jw-mcp/skills/njust-campus-automation/scripts ~/some/dir/scripts
```

更新服务器后需要让客户端重连才生效。

## 测试

```bash
node --test tests/mcp.test.mjs   # 协议、校验、错误分类、jw_status，全程使用临时 mock 脚本，不联网
npm test                         # 同时跑 Python 脚本测试
```
