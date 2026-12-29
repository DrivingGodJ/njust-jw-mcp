[简体中文](README.md) | **English**

# NJUST Academic MCP

Ask your AI client about classes, exams, grades and volunteer hours at Nanjing University of Science and Technology. On a Mac, you can also sync classes and exams to iCloud Calendar and save grades in Apple Notes.

![NJUST MCP illustration of a paper plane over a campus at dusk](docs/assets/campus.svg)

[MCP setup](docs/GUIDE.en.md#mcp) · [Mac sync](docs/GUIDE.en.md#macos) · [21 tools](docs/GUIDE.en.md#tools) · [Help](docs/GUIDE.en.md#help)

## Where can I study after class?

> What classes do I have on Wednesday of week 8? If periods 6 and 7 are free, find me an empty classroom on the Jiangyin campus for that slot.

Your assistant can check week 8 with `jw_schedule`, then look up room availability with `jw_classrooms`. Want a shorter walk? Ask it to narrow the results to the Zhizhen building (致真楼).

| Try asking | What you get |
| --- | --- |
| List my finals in date order, including rooms and seat numbers. | The time, location and seat for each exam |
| What did I get in calculus? How many credits are in next semester’s plan? | Grades by course name and planned credits by semester |
| Are there any photography clubs? | Clubs listed on the Youth League platform, with an option to show only your memberships |
| Which volunteer events are recruiting? How many hours have I logged? | Open opportunities, hours per activity and your total |
| Are any course-selection rounds open? Show available, conflict-free electives. | Open rounds (`jw_xk_rounds`), live round seats/selected/conflicts (`jw_xk_courses`), catalog search (`jw_course_search`), and two-step confirmed enroll/drop (`jw_xk_enroll` / `jw_xk_drop`) |

## Put classes and exams on your calendar

The [campus automation Skill](skills/njust-campus-automation/SKILL.md) (Chinese) runs independently. On macOS, `launchd` starts two optional jobs even when your AI client is closed.

- **iCloud Calendar** gets class and exam updates on the hour by default. Writing events requires a separate, authorized installation of CalendarBridge.
- **Apple Notes** receives grade updates after a daily check at 08:00 by default. You can also export your degree plan with a separate script.

## Get started

1. Use your own NJUST single sign-on account. MCP requires Node.js 18+, Python 3 and OpenSSL.
2. Follow the [setup guide](docs/GUIDE.en.md) to store your credentials locally and choose MCP queries, Mac sync or both.
3. Once connected, ask your assistant to run `jw_status` for an offline check. Then ask “What classes do I have in week 8?”

> **Safety boundary**  Query tools in `2.2.0` (21 tools) are strictly read-only. Course enrollment (`jw_xk_enroll`) and drop (`jw_xk_drop`) enforce **two-step confirmation**: `confirm=false` (default) only previews details, live seats, conflicts, and `canDrop`; only an explicit `confirm=true` after user approval submits a single request. **No** concurrent sniping, **no** CAPTCHA bypass, and **no** silent enroll/drop.

> **Privacy**  Credentials are stored in plaintext on your machine. Your AI client receives query results. Check its data settings before using a cloud model.

In Chinese · [Handbook](skills/njust-campus-automation/references/HANDBOOK.md) · [Technical notes](skills/njust-campus-automation/references/NOTES.md) · [Calendar fields and deduplication](skills/njust-campus-automation/references/schedule-and-calendar.md)

[Report an issue](https://github.com/DrivingGodJ/njust-jw-mcp/issues) · Unofficial project · [MIT license](LICENSE)
