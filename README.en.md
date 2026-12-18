[简体中文](README.md) | **English**

# NJUST JW MCP + Campus Automation Skill

Connects the academic system (bkjw), the student-affairs system (xg) and the Youth League platform (zhtw) of Nanjing University of Science and Technology (NJUST) to your AI client. Two **independently usable** modules sit side by side in this repo:

| Module | What it does | For whom |
| --- | --- | --- |
| [`mcp/`](mcp/) — **MCP Server** (16 tools) | Query & interact: timetable, grades, exams, student record, degree plan, free classrooms, clubs, volunteer hours — one sentence away | Any MCP-capable client (Claude Desktop, Antigravity, Codex, WorkBuddy, …) |
| [`skills/njust-campus-automation/`](skills/njust-campus-automation/) — **Automation Skill** | Automate: timetable + exams → iCloud Calendar, grades / degree plan → Notes, launchd scheduling, `setup.sh` onboarding, `doctor.sh` health check & troubleshooting | macOS users who want "set and forget", and the AI / developer maintaining it |

> **Division of labor**: MCP is for *asking* (queries and interactive actions, answered on demand). The Skill is for *running* (unattended, side-effecting, slow scheduled syncs — plus setup and troubleshooting). Scheduled syncs are deliberately **not** MCP tools: wrapping them blocked the session on every call and forced log polling, so they were removed.

## Layout

```text
njust-jw-mcp/
├── mcp/                              # MCP Server v2.0.0
│   ├── index.mjs                     # 16 tools, plain-HTTP login, stdio transport
│   ├── package.json
│   └── README.md                     # tool params, error format, per-client config
├── skills/
│   └── njust-campus-automation/      # self-contained Agent Skill
│       ├── SKILL.md                  # entry: roles, first-time setup, troubleshooting tree, ops rules
│       ├── scripts/                  # all scripts (setup.sh, doctor.sh, run-daily.sh, …)
│       ├── references/               # deep dives (HANDBOOK, NOTES, calendar sync)
│       └── data/*.json.example       # local-data templates; real data/*.json is gitignored
├── scripts -> skills/njust-campus-automation/scripts   # compatibility symlink
├── docs/                             # redirect stubs for old doc paths; content lives in references/
├── tests/
├── index.mjs                         # compatibility shim: import './mcp/index.mjs'
├── README.md / README.en.md
└── package.json
```

Both modules share the credential directory `~/.config/njust/` but do not depend on each other: the MCP server only needs the fetch scripts under `scripts/`; the Skill ships every script and works without MCP.

## What you can ask (MCP)

| You say | What happens |
| --- | --- |
| "What classes do I have this week?" | Fetches the current timetable, grouped by weekday with periods, rooms and teachers |
| "Is my Monday afternoon class still on?" | Filters by week number and returns just that course |
| "How many credits is this semester?" | Reads the degree plan and returns a per-semester course list with credit subtotals |
| "What did I get in calculus?" | Queries grades, filterable by semester or course name |
| "Which classrooms are free Wednesday afternoon?" | Scans room occupancy and returns the free ones in that slot |
| "Where is my final exam?" | Returns exam time, room and seat number |

A timetable result, trimmed:

```text
Wednesday:
  01-05  Data Structures  [week 13]  Building A, Room 302
Monday:
  04-05  Linear Algebra  [weeks 13,14,15,16]  Building B, Room 108
  06-10  Data Structures  [week 14]  Building A, Room 302
```

## No browser, no password prompts

The university's single sign-on hands out a fresh salt on every login and expects the password to be encrypted client-side. This project does the same thing on the command line:

1. Read `pwdEncryptSalt` from the login page and encrypt `64 random characters + password` locally with `AES-128-CBC`;
2. Trade it for a CAS `CASTGC` ticket (30-day remember-me);
3. Exchange that for an academic-system session through `indexsso.jsp`.

All plain HTTP, roughly 3–4 seconds, no CAPTCHA. When the session expires the tools rebuild it automatically — the only symptom is one slower call.

## Quick start

**Requirements**: Node.js 18+, `python3` (bundled with macOS), `openssl` (system). The Skill's Calendar / Notes parts are macOS-only.

```bash
git clone https://github.com/DrivingGodJ/njust-jw-mcp.git
cd njust-jw-mcp
```

### 1. Credentials (both modules)

Easiest: run the Skill's onboarding wizard — it writes the credential file interactively, checks dependencies, and creates `data/*.json` as needed:

```bash
./skills/njust-campus-automation/scripts/setup.sh
```

Or write it by hand (local only, mode 600):

```bash
mkdir -p ~/.config/njust
cat > ~/.config/njust/credential.json <<'EOF'
{ "studentNo": "your student number", "password": "your SSO password" }
EOF
chmod 600 ~/.config/njust/credential.json
```

### 2. Install the MCP server

Register it in your client (`~/.workbuddy/mcp.json` for WorkBuddy, `claude_desktop_config.json` for Claude Desktop, `~/.gemini/config/mcp_config.json` for Antigravity — same `mcpServers` shape):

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

Codex (`~/.codex/config.toml`):

```toml
[mcp_servers.njust-jw]
command = "node"
args = ["/absolute/path/to/njust-jw-mcp/mcp/index.mjs"]
```

Existing configs pointing at `/absolute/path/to/njust-jw-mcp/index.mjs` keep working (the root file is a compatibility shim). Restart the client and ask "what classes do I have this week", or call `jw_status` to self-check.

**Optional environment variables**: `NJUST_JW_SCRIPTS` (override script directory; auto-detected by default), `NJUST_PYTHON` (choose a Python interpreter). More in [`mcp/README.md`](mcp/README.md).

### 3. Install the Skill

The Skill is a self-contained directory (`SKILL.md` + `scripts/` + `references/` + `data/`). **Symlink** (recommended — `git pull` updates it) or copy `skills/njust-campus-automation` into your AI client's skills directory:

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

> Skills directory locations can change between client versions — check your client's docs. Install into the one(s) you actually use.

Then tell your AI "set up NJUST timetable sync" and it follows `SKILL.md`; or run it yourself:

```bash
./skills/njust-campus-automation/scripts/doctor.sh        # health check: credentials, sessions, network, school-side status
./skills/njust-campus-automation/scripts/install-launchd.sh          # timetable + exams → Calendar, hourly
./skills/njust-campus-automation/scripts/install-grades-launchd.sh   # grade watch → Notes, daily 08:00
```

## MCP tools (16)

| Tool | Purpose |
| --- | --- |
| `jw_schedule` | Current-semester timetable, filter by week, text or JSON |
| `jw_grades` | Course grades, filterable by semester or course name |
| `jw_exams` | Exam schedule: session, time, room, seat |
| `jw_profile` | Student record card (ID, phone etc. masked) |
| `jw_plan` | Degree plan with per-semester courses and credits |
| `jw_classrooms` | Room occupancy, or free rooms for a given day and slot |
| `jw_modules` | Available menu entries, useful before adding a new feature |
| `jw_page` | Generic in-system page fetch (path must start with `/njlgdx/`): title, tables, links, text |
| `jw_refresh_login` | Rebuild the session (falls back to a browser only if needed) |
| `jw_clubs` | Youth League: all student clubs / my clubs, filter by category or keyword |
| `jw_activities` | Youth League: volunteer activities by status (recruiting / ongoing / ended) |
| `jw_volunteer_hours` | Youth League: my volunteer hours, per activity and total |
| `jw_zhtw_capture` | Refresh the Youth League module tokens over plain HTTP (`/zhtw/ctx`, no browser; queries also self-refresh on stale tokens) |
| `jw_open_app` | Open any campus app in ego lite, reusing the logged-in SSO |
| `jw_repair_sso` | Revive student-affairs access over plain HTTP (rebuild CASTGC + re-mint gateway token); browser only as a last resort |
| `jw_status` | **Read-only, zero-network** local self-check: credential/cache file permissions, latest log `RESULT=`, silent browser-fallback detection; with `probe: true` it also runs `doctor.sh --json` |

Every tool carries MCP `annotations`; failures return structured errors (`auth_failed` / `maintenance` / `network_error` …). Parameters and the error format are in [`mcp/README.md`](mcp/README.md).

## Skill: automation & operations

"Timetable + exams → iCloud Calendar", "grades → Notes" and "degree plan → Notes" are **standalone programs**, triggered by launchd and independent of MCP.

| Job | Program | Log |
| --- | --- | --- |
| Timetable + exams → Calendar | `scripts/run-daily.sh` | `~/Library/Logs/njust-schedule-sync/sync-*.log` |
| Grades → Notes | `scripts/run-grades.sh` | `~/Library/Logs/njust-schedule-sync/grades-*.log` |

To run one right now:

```bash
launchctl kickstart -k gui/$(id -u)/com.$(id -un).njust-schedule-sync
launchctl kickstart -k gui/$(id -u)/com.$(id -un).njust-grades-sync
```

Each sync log ends with `RESULT=nochange|updated|need_login|need_repair|maintenance|network|error`. `maintenance` (school-side outage) and `network` (transport-layer failure) are treated as a normal skip and never trigger self-repair.

The two targets have different permission models, which matters when editing the scripts:

| Target | Channel | Writable from a sandboxed process |
| --- | --- | --- |
| iCloud Calendar | `~/Applications/CalendarBridge.app` (authorized EventKit bridge) | ✅ yes |
| Apple Notes | `osascript` | ❌ blocked by TCC (`-10004`) |

Writing Notes needs the AppleEvent permission, which only launchd-spawned processes hold. To write one ad hoc, drop the script into `~/.config/njust/pending-hook.sh` and `kickstart` the grades job — `run-grades.sh` runs it first, then renames it `.done`.

### Local data `data/`

`data/*.json` holds course names, teachers and rooms and is **not committed**; the Skill ships only `*.json.example` templates. `setup.sh` creates them for you, or do it by hand:

| File | Content | How |
| --- | --- | --- |
| `data/extra_courses.json` | Fallback only: supplements academic-system courses missing from the student-affairs API when falling back to `xg`/browser (not loaded on the `bkjw` primary path) | `scripts/refresh-extra-courses.sh` |
| `data/study_hall.json` | Custom slots such as evening study hall, empty by default (always applied) | `scripts/build-study-hall.py` |
| `data/exclusions.json` | Courses to exclude by hand (e.g. cancelled for a given week; always applied) | Hand-written; see `*.json.example` and the [handbook](skills/njust-campus-automation/references/HANDBOOK.md) |

A missing file breaks nothing — `sync-week.sh` guards each one with `[ -f ]`.

### Youth League (clubs / volunteering)

`bkjw` and `zhtw` are two separate backends. On `zhtw.njust.edu.cn`, every feature page carries its own `me` token (a base64 uuid) in the menu, and requests must include `?.me=<that module's me>`. With only the login session you always get `{"code":-99,"msg":"您没有权限操作！"}`.

Those tokens cannot be obtained over plain HTTP, so the first run borrows a browser once and reads them out of the page's Pinia store (`jw_zhtw_capture` in MCP, `scripts/capture-zhtw.sh` on the command line, ~10 s). They are written to `~/.config/njust/zhtw-menu.json` (mode 600). `me` is a long-lived per-user-per-module token that survives new sessions; recapture only after a password or permission change.

The two API families use different pagination parameter names, and passing them in the body is silently ignored — you always get page 1. Clubs use query `pageIndex`/`pageSize`, volunteer activities use `page`/`limit`. The scripts already handle this.

## Boundaries

- **Unofficial.** It uses pages and endpoints the academic system exposes to students. A school-side upgrade may break it; fixes follow whatever changed.
- **School-side outages are not bugs.** Timetable and exam sync prioritize the academic system (`bkjw`) with `xg` as fallback, so an `xg`-only 503/404 does not affect `bkjw` primary sync or grade watch. Tools classify `maintenance` only when both `bkjw` and `xg` are unavailable (or on `xg`-only paths) instead of retrying endlessly; see the troubleshooting tree in the Skill.
- **Runs locally.** No data leaves your machine. The server only fetches and structures it.
- **Credentials are plaintext.** `credential.json` is mode 600 but unencrypted. If that bothers you, put it in the Keychain or an encrypted volume behind a wrapper script.
- **Your account only.** Sessions are per-student; sharing means sharing the same session.
- **Public-repo hygiene.** Never commit credentials, cookies, a real student number or Apple ID; `data/*.json` is gitignored.
- ID numbers and exam numbers are masked in `jw_profile`, which reduces accidental exposure but does not change where the raw data lives.

## Explore further

| Topic | Documentation |
| --- | --- |
| MCP tool parameters, error format, client configs | [`mcp/README.md`](mcp/README.md) |
| Skill entry point: roles, setup, troubleshooting tree | [`SKILL.md`](skills/njust-campus-automation/SKILL.md) |
| Full handbook: scheduled jobs, exit codes, TCC traps, per-script usage (Chinese) | [HANDBOOK](skills/njust-campus-automation/references/HANDBOOK.md) |
| Pitfalls: CAS encryption details, Qiangzhi form quirks, incomplete semester dropdowns (Chinese) | [Technical notes](skills/njust-campus-automation/references/NOTES.md) |
| Calendar field mapping and idempotency (Chinese) | [Calendar sync](skills/njust-campus-automation/references/schedule-and-calendar.md) |
| Feedback | [Issues](https://github.com/DrivingGodJ/njust-jw-mcp/issues) |

MIT License. Endpoint details shift with each school-side release — issues describing your own institution's differences are welcome.
