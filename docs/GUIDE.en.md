[简体中文](GUIDE.zh-CN.md) | **English**

# NJUST Academic MCP setup guide

[Home](../README.en.md) · [First run](#setup) · [Connect MCP](#mcp) · [Mac automation](#macos) · [Troubleshooting](#help)

Use MCP for on-demand queries and the campus automation Skill for sync, setup and diagnostics. They share local credentials and can run independently. **Keep the full checkout** because MCP calls scripts in the Skill directory. For queries alone, you can skip registering the Skill with your client.

<a name="setup"></a>

## First run

Install Python 3 and OpenSSL. The setup wizard and some helper scripts use `/bin/zsh`. MCP also requires Node.js 18+ and a client that can launch a local stdio server. After cloning, run all commands from the repository root.

```bash
git clone https://github.com/DrivingGodJ/njust-jw-mcp.git
cd njust-jw-mcp
./skills/njust-campus-automation/scripts/setup.sh --skip-launchd
```

Enter your own student number and NJUST single sign-on password at the terminal prompts. The wizard keeps existing credentials, creates missing data files, checks for CalendarBridge and prints an MCP configuration snippet. The `--skip-launchd` flag skips scheduled jobs. You can ignore CalendarBridge warnings if you only use MCP.

- **Credentials** are stored in plaintext in `~/.config/njust/credential.json` with mode `0600`. For manual setup, edit that file locally using the structure `{"studentNo":"YOUR_ID","password":"YOUR_PASSWORD"}`. Keep passwords out of chat.
- **Semester dates** determine which dates the calendar receives. Check `termStart` (the Monday of week 1 in `YYYY-MM-DD` format) and `calendar` (the destination calendar) in `~/.config/njust/config.json`. Update the start date each semester.
- **Data flow** starts on your machine. Queries contact university systems and return results to your AI client. Cloud models, iCloud Calendar and Notes may receive data depending on your settings. Even with some fields such as ID and phone numbers masked by `jw_profile`, results may identify you. Keep raw logs, credentials, session caches, student numbers, Apple IDs and local data files private.

## MCP

Complete [first-run setup](#setup). Replace `/absolute/path/to` with the absolute path to the directory containing the checkout. Keep your existing server entries.

**Codex** users can merge this block into `~/.codex/config.toml`.

```toml
[mcp_servers.njust-jw]
command = "node"
args = ["/absolute/path/to/njust-jw-mcp/mcp/index.mjs"]
```

**JSON clients** such as Claude Desktop, WorkBuddy and Antigravity can use the following example if they accept `mcpServers`. Add the `njust-jw` entry to your existing configuration. The wizard prints the inner snippet for `mcpServers`.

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

Restart the client or reconnect the server. Call `jw_status` to check the scripts, interpreter and file permissions. It runs offline by default. Make a real query to verify university sign-in. Existing configurations can still use the root `index.mjs`.

### Find a room between classes

1. Call `jw_schedule` with `{"weeks":[8]}` and check Wednesday periods 6 and 7.
2. If you have a gap, call `jw_classrooms` with `{"week":8,"weekday":3,"slot":"0607","campus":"4y"}`. The `freeRooms` list shows rooms available for that slot.
3. Use `4y` for Jiangyin (default) or `01` for Xiaolingwei. Add `"match":"致真"` to filter by room name. Availability comes from the teaching timetable. This query makes no reservation.

<a name="tools"></a>

### All 16 tools

| Task | Tools and scope |
| --- | --- |
| Classes and exams | `jw_schedule` for classes by week, `jw_classrooms` for occupancy, `jw_exams` for times, rooms and seats |
| Academic records | `jw_grades` for grades by term or course, `jw_plan` for the degree plan, `jw_profile` for enrollment details |
| Campus life | `jw_clubs` for clubs, `jw_activities` for volunteer opportunities, `jw_volunteer_hours` for individual records and totals |
| Campus systems | `jw_modules` lists menus, `jw_page` accesses pages under `/njlgdx/`, `jw_open_app` opens campus apps in EgoLite |
| Access and diagnostics | `jw_status` checks local state, `jw_refresh_login` renews the academic session, `jw_zhtw_capture` refreshes Youth League tokens, `jw_repair_sso` restores student affairs access |

Tools supply MCP `annotations`. Login actions update local caches. Check the scope of requests made with `jw_page`, which supports POST. See [parameters and error formats](../mcp/README.md) (Chinese).

## macOS

Complete [first-run setup](#setup). These scripts work independently of MCP. Skip to the scheduled jobs if you prefer to run them directly.

### Register the Skill with an AI client

Copy or symlink the entire [njust-campus-automation](../skills/njust-campus-automation/) directory into your client’s skills directory. This example uses Codex. Check for an existing installation before linking.

```bash
SRC="$PWD/skills/njust-campus-automation"
mkdir -p ~/.codex/skills
ln -s "$SRC" ~/.codex/skills/njust-campus-automation
```

Adjust the destination to your client settings. Examples include `~/.claude/skills` for Claude Code, `~/.workbuddy/skills` for WorkBuddy and `~/.gemini/antigravity/skills` for Antigravity. After reloading, try “Check my NJUST timetable sync configuration.”

### Choose scheduled jobs

| Job | Default schedule | Write access |
| --- | --- | --- |
| Classes and exams → iCloud Calendar | On the hour | Install `~/Applications/CalendarBridge.app` separately and grant calendar access. This repository includes the calling script only |
| Grades → Apple Notes | Daily at 08:00 | The process running `osascript` needs permission to control Notes |

Preview the job definitions first. Here `--dry-run` previews the installation only. It does not show changes to individual calendar events.

```bash
./scripts/install-launchd.sh --dry-run
./scripts/install-grades-launchd.sh --dry-run
```

Check the destination and permissions, then remove `--dry-run` from the command for each job you want to install. A job may run immediately. Use `--status` instead to inspect it. Preview removal with `./scripts/uninstall-launchd.sh --all --dry-run`. Removing `--dry-run` uninstalls both jobs and leaves existing calendar data in place.

**Calendar changes.** Sync can add, update and delete events it manages. A future class you delete manually may reappear. Keep event mappings and snapshots, and use `exclusions.json` for lasting exceptions. See [Skill operating instructions](../skills/njust-campus-automation/SKILL.md) (Chinese) for scope, previews and protection of past events.

**Notes changes.** Sync can replace an existing note’s body. Keep personal annotations in a separate note. Preview the independent degree plan export with `python3 ./scripts/sync-plan-note.py --dry-run`. Remove `--dry-run` to write the note. The script prefers cached data unless you add `--refresh`. If writing fails, it may save a copy at `~/Documents/南理工培养方案.html`.

### Local course data

[Templates](../skills/njust-campus-automation/data/) end in `.json.example`. Git ignores local `data/*.json` files. Look for `NJUST_DATA_DIR` or the `dataDir` setting first, then the Skill data directory with populated files, the checkout’s `data/` directory and finally `~/.config/njust/data`.

- `exclusions.json` excludes classes by name and optionally by week, weekday or period.
- `study_hall.json` adds custom time slots and defaults to an empty list. You can generate it with `build-study-hall.py`.
- `extra_courses.json` supplies missing courses only when using the student affairs or browser fallback. The primary academic source skips it. The old `refresh-extra-courses.sh` is deprecated.

<a name="help"></a>

## Troubleshooting and maintenance

```bash
./scripts/setup.sh --check
./scripts/doctor.sh --offline
```

For university connectivity checks, run `./scripts/doctor.sh` or pass `{"probe":true}` to `jw_status`. If scripts are missing, set `NJUST_JW_SCRIPTS` to the directory containing `auto-login.py`. Set `NJUST_PYTHON` to choose the interpreter.

| Symptom | Action |
| --- | --- |
| `auth_failed`, `need_login` or `need_repair` | Check credentials and use the login tool for the affected service. Complete any CAPTCHA, QR or SMS verification yourself |
| `maintenance` or gateway outage | Wait for recovery. Class and exam sync tries the academic system first, then student affairs. The former may still work during a student affairs outage. Keep snapshots and avoid repeated logins |
| `network_error` or `network` | Check connectivity, DNS and proxies, then try later |
| Notes error `-10004` | Check automation permissions for the calling process. Terminal and background jobs can have different grants |

Sign-in and session renewal usually work without a browser. The Youth League integration gets per-module `me` tokens from `/zhtw/ctx` and caches them in `~/.config/njust/zhtw-menu.json` (`0600`). The query script attempts one refresh when tokens expire. Pagination uses query parameters `pageIndex` / `pageSize` for clubs and `page` / `limit` for volunteer events. Set `NJUST_NO_BROWSER=1` to disable browser fallback for login tools. Explicitly opening a campus app still requires EgoLite.

Logs live in `~/Library/Logs/njust-schedule-sync/`. For `run-daily.sh`, look for `RESULT=` in `sync-*.log`. Both `updated` and `nochange` indicate success. For `run-grades.sh`, check the final exit code in `grades-*.log`. The grades job also runs `~/.config/njust/pending-hook.sh` if present and renames it to a timestamped `.done` file. Verify its origin first.

To rerun an installed job immediately, choose the relevant line below. These commands assume the default labels. The `-k` flag interrupts any running instance and starts it again. This may write to Calendar or Notes.

```bash
launchctl kickstart -k gui/$(id -u)/com.$(id -un).njust-schedule-sync
launchctl kickstart -k gui/$(id -u)/com.$(id -un).njust-grades-sync
```

University system changes may affect sign-in and queries. Run the local tests with `npm test`. The [handbook](../skills/njust-campus-automation/references/HANDBOOK.md) and [technical notes](../skills/njust-campus-automation/references/NOTES.md) are in Chinese.
