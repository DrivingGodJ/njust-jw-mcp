[简体中文](README.md) | **English**

# NJUST JW MCP

An MCP server for the academic system and the Youth League platform at Nanjing University of Science and Technology (NJUST). Timetables, grades, exams, student records, degree plans, free classrooms, clubs and volunteer hours — all reachable with one sentence from any MCP-capable AI client, with no browser and no repeated logins.

The repo also ships two launchd jobs: timetable and exams into iCloud Calendar, grades and degree plan into Notes. They run on their own and do not go through MCP.

## What you can ask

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

A degree-plan result:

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

## No browser, no password prompts

The university's single sign-on hands out a fresh salt on every login and expects the password to be encrypted client-side. This project does the same thing on the command line:

1. Read `pwdEncryptSalt` from the login page and encrypt `64 random characters + password` locally with `AES-128-CBC`;
2. Trade it for a CAS `CASTGC` ticket (30-day remember-me);
3. Exchange that for an academic-system session through `indexsso.jsp`.

All plain HTTP, roughly 3–4 seconds, no CAPTCHA. When the session expires the tools rebuild it automatically — the only symptom is one slower call.

## Install

**Requirements**: Node.js 18+, `python3` (bundled with macOS), `openssl` (system).

```bash
git clone https://github.com/DrivingGodJ/njust-jw-mcp.git
cd njust-jw-mcp
```

Create a credential file (local only, mode 600):

```bash
mkdir -p ~/.config/njust
cat > ~/.config/njust/credential.json <<'EOF'
{ "studentNo": "your student number", "password": "your SSO password" }
EOF
chmod 600 ~/.config/njust/credential.json
```

Register the server in your client (`claude_desktop_config.json` for Claude Desktop, `~/.workbuddy/mcp.json` for WorkBuddy — same `mcpServers` shape):

```json
{
  "mcpServers": {
    "njust-jw": {
      "command": "node",
      "args": ["/absolute/path/to/njust-jw-mcp/index.mjs"]
    }
  }
}
```

Restart the client and ask "what classes do I have this week" to verify.

**Optional environment variables**: `NJUST_JW_SCRIPTS` (override script directory), `NJUST_PYTHON` (choose a Python interpreter).

## Tools

| Tool | Purpose |
| --- | --- |
| `jw_schedule` | Current-semester timetable, filter by week, text or JSON |
| `jw_grades` | Course grades, filterable by semester or course name |
| `jw_exams` | Exam schedule: session, time, room, seat |
| `jw_profile` | Student record card (ID and exam numbers masked) |
| `jw_plan` | Degree plan with per-semester courses and credits |
| `jw_classrooms` | Room occupancy, or free rooms for a given day and slot |
| `jw_modules` | Available menu entries, useful before adding a new feature |
| `jw_page` | Generic in-system page fetch: title, tables, links, text |
| `jw_refresh_login` | Rebuild the session (falls back to a browser only if needed) |
| `jw_clubs` | Youth League: all student clubs / my clubs, filter by category or keyword |
| `jw_activities` | Youth League: volunteer activities by status (recruiting / ongoing / ended) |
| `jw_volunteer_hours` | Youth League: my volunteer hours, per activity and total |
| `jw_zhtw_capture` | Capture the Youth League module tokens — run once on a new machine |
| `jw_open_app` | Open any campus app in ego lite, reusing the logged-in SSO |
| `jw_repair_sso` | Revive the student-affairs SSO: rebuild CASTGC from password, inject into browser |

### Scheduled jobs are not among these 15 tools

"Timetable + exams → iCloud Calendar", "grades → Notes" and "degree plan → Notes" are **standalone programs in this repo**, triggered by launchd and entirely independent of MCP. They should run unattended; wrapping them as tools would block the session on every call and force log polling.

```bash
./scripts/install-launchd.sh          # timetable + exams, hourly (skips if this hour already succeeded)
./scripts/install-grades-launchd.sh   # grade watch, daily 08:00
```

| Job | Program | Log |
|---|---|---|
| Timetable + exams → Calendar | `scripts/run-daily.sh` | `~/Library/Logs/njust-schedule-sync/sync-*.log` |
| Grades → Notes | `scripts/run-grades.sh` | `~/Library/Logs/njust-schedule-sync/grades-*.log` |

To run one right now:

```bash
launchctl kickstart -k gui/$(id -u)/com.drivinggodj.njust-schedule-sync
launchctl kickstart -k gui/$(id -u)/com.drivinggodj.njust-grades-sync
```

The two targets have different permission models, which matters when editing the scripts:

| Target | Channel | Writable from a sandboxed process |
|---|---|---|
| iCloud Calendar | `~/Applications/CalendarBridge.app` (authorized EventKit bridge) | ✅ yes |
| Apple Notes | `osascript` | ❌ blocked by TCC (`-10004`) |

Writing Notes needs the AppleEvent permission, which only launchd-spawned processes hold. To write one ad hoc, drop the script into `~/.config/njust/pending-hook.sh` and `kickstart` the grades job above — `run-grades.sh` runs it first, then renames it `.done`.

### Youth League (clubs / volunteering)

`bkjw` and `zhtw` are two separate backends. On `zhtw.njust.edu.cn`, every feature page carries its own `me` token (a base64 uuid) in the menu, and requests must include `?.me=<that module's me>`. With only the login session you always get `{"code":-99,"msg":"您没有权限操作！"}`.

Those tokens cannot be obtained over plain HTTP — the menu endpoint is guarded by the same check. So the first run borrows a browser once and reads them out of the page's Pinia store:

```bash
./scripts/capture-zhtw.sh          # task space "南理工课表同步" by default, ~10s
```

They are written to `~/.config/njust/zhtw-menu.json` (mode 600). `me` is a long-lived per-user-per-module token: it survives new sessions and re-issued CAS tickets, and only needs recapturing after a password change or permission change.

One more trap: the two API families use different pagination parameter names, and passing them in the body is silently ignored — you always get page 1. Clubs use query `pageIndex`/`pageSize`, volunteer activities use `page`/`limit`. The scripts already handle this.

## Boundaries

- **Unofficial.** It uses pages and endpoints the academic system exposes to students. A school-side upgrade may break it; fixes follow whatever changed.
- **Runs locally.** No data leaves your machine. The server only fetches and structures it.
- **Credentials are plaintext.** `credential.json` is mode 600 but unencrypted. If that bothers you, put it in the Keychain or an encrypted volume behind a wrapper script.
- **Your account only.** Sessions are per-student; sharing means sharing the same session.
- ID numbers and exam numbers are masked in `jw_profile`, which reduces accidental exposure but does not change where the raw data lives.

## Explore further

| Topic | Documentation |
| --- | --- |
| Pitfalls: CAS encryption details, Qiangzhi form quirks, incomplete semester dropdowns | [Technical notes](docs/NOTES.md) |
| Feedback | [Issues](https://github.com/DrivingGodJ/njust-jw-mcp/issues) |

MIT License. Endpoint details shift with each school-side release — issues describing your own institution's differences are welcome.
