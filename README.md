**简体中文** | [English](README.en.md)

# 南理工教务 MCP

在 AI 客户端里查南京理工大学的课表、考试、成绩和志愿时长。用 Mac 的同学还可以把课表和考试同步到 iCloud 日历，把成绩写进 Apple 备忘录。

![NJUST MCP 校园暮色插画，纸飞机飞过亮灯的教学楼](docs/assets/campus.svg)

[接入 MCP](docs/GUIDE.zh-CN.md#mcp) · [Mac 同步](docs/GUIDE.zh-CN.md#macos) · [21 个工具](docs/GUIDE.zh-CN.md#tools) · [排障](docs/GUIDE.zh-CN.md#help)

## 下课后，去哪儿自习？

> 帮我看看第 8 周周三有哪些课。要是第 6、7 节没课，就找找江阴校区那时候有哪些空教室。

AI 可以先用 `jw_schedule` 查第 8 周的课表，再用 `jw_classrooms` 查同一时段的教室占用。想少走几步？接着问一句「只看致真楼」就能按楼名筛选。

| 还可以这样问 | 能查到什么 |
| --- | --- |
| 期末考试按时间排好，考场和座位号也列出来。 | 各场考试的时间、地点和座位号 |
| 我高数考了多少分？下学期计划修多少学分？ | 按课程名查成绩，按学期查看培养方案和学分小计 |
| 学校有哪些摄影相关的社团？ | 智慧团委里的社团，也能单独看自己加入的社团 |
| 最近哪些志愿活动还在招人？我已经攒了多少小时？ | 招募中的活动、每次服务的时长和累计时长 |
| 现在开放选课了吗？看看通识选修有哪些有余量、不冲突的课。 | 正选 / 预选轮次（`jw_xk_rounds`）、选课中心可选/余量/已选/冲突（`jw_xk_courses`）、全校课程检索（`jw_course_search`）及两段式强确认选课/退选（`jw_xk_enroll` / `jw_xk_drop`） |

## 把课表和考试放进日历

配套的 [校园自动化 Skill](skills/njust-campus-automation/SKILL.md) 可以独立运行。Mac 上的两项定时任务由 `launchd` 触发，关掉 AI 客户端也能用。

- **iCloud 日历**　默认每小时整点检查课表和考试安排。日历写入需要另行安装并授权 CalendarBridge。
- **Apple 备忘录**　默认每天 08:00 检查成绩。想把培养方案也存一份，可以单独运行导出脚本。

## 开始使用

1. 准备自己的南理工统一身份认证账号。MCP 需要 Node.js 18+、Python 3 和 OpenSSL。
2. 按[使用指南](docs/GUIDE.zh-CN.md)配置本机凭据，选用 MCP 查询、Mac 定时同步，或两者都用。
3. 接入 MCP 后，先让 AI 调用 `jw_status` 做离线自检，再问「第 8 周我有哪些课？」

> **安全边界**　本项目（`2.2.0`，21 个工具）的查询工具严格只读；选课提交（`jw_xk_enroll`）与退选（`jw_xk_drop`）强制采用**两段式确认**——默认 `confirm=false` 仅预览课程、实时余量、冲突与 `canDrop`，必须由用户明确确认具体教学班后才执行单次请求。**不支持**并发抢课、不绕过验证码、不静默选课 / 退课。

> **隐私提醒**　凭据以明文保存在本机。查询结果会交给你选择的 AI 客户端，使用云端模型前请确认数据处理设置。

[操作手册](skills/njust-campus-automation/references/HANDBOOK.md) · [技术笔记](skills/njust-campus-automation/references/NOTES.md) · [日历字段与去重](skills/njust-campus-automation/references/schedule-and-calendar.md) · [反馈问题](https://github.com/DrivingGodJ/njust-jw-mcp/issues)

非官方项目 · [MIT 许可证](LICENSE)
