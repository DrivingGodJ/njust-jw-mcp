#!/bin/zsh
set -u

task_space_name="${1:-南理工校园登录}"
campus_app_name="${2:-教务系统（师生端）}"
deep_link="${3:-}"
screenshot_path="${4:-}"
if [ -n "$screenshot_path" ]; then
  case "$screenshot_path" in
    /*) ;;
    *) screenshot_path="$(pwd)/$screenshot_path" ;;
  esac
fi

# ego-browser 不一定在 PATH 里（launchd / 定时任务的环境只有 /usr/bin:/bin:…），
# 依次尝试：显式变量 → PATH → 默认安装位置。
if [ -z "${EGO_BROWSER_BIN:-}" ] || [ ! -x "${EGO_BROWSER_BIN:-}" ]; then
  if command -v ego-browser >/dev/null 2>&1; then
    EGO_BROWSER_BIN="$(command -v ego-browser)"
  elif [ -x "$HOME/.local/bin/ego-browser" ]; then
    EGO_BROWSER_BIN="$HOME/.local/bin/ego-browser"
  else
    printf '%s\n' '{"status":"error","message":"找不到 ego-browser，可设 EGO_BROWSER_BIN 指定路径"}'
    exit 1
  fi
fi

# ego-browser 的子进程不继承父 shell 环境变量，因此参数用临时脚本常量注入。
script_file="$(mktemp /tmp/njust-campus-login.XXXXXX)"
trap 'rm -f "$script_file"' EXIT

python3 - "$task_space_name" "$campus_app_name" "$deep_link" "$screenshot_path" > "$script_file" <<'PYCONFIG'
import json, sys
keys = ['taskSpaceName', 'appName', 'deepLink', 'screenshotPath']
print('const config = ' + json.dumps(dict(zip(keys, sys.argv[1:])), ensure_ascii=False) + ';')
PYCONFIG
if [ "$?" -ne 0 ]; then exit 1; fi

cat >> "$script_file" <<'JSEOF'
const run = async () => {
  const taskName = config.taskSpaceName || '南理工校园登录'
  const appName = config.appName || '教务系统（师生端）'
  const deepLink = config.deepLink || ''
  const shotPath = config.screenshotPath || ''

  const task = await taskSpace(taskName)

  const isPortalUrl = (u) => (u || '').includes('ehall2.njust.edu.cn/default/')
  const isLoginUrl = (u) => /\/login\b|\/login\?|\/cas\b|\/sso\/login|unifiedLogin/i.test(u || '')
  const isAppUrl = (u) => /\/(bkjw|xg)\.njust\.edu\.cn/.test(u || '')
  const alive = (u) => !!u && !String(u).startsWith('chrome://')
  const okLabel = (x) => x && typeof x.label === 'string' && /^[A-Za-z][A-Za-z0-9_-]*$/.test(x.label)

  // 打开深链并等 SSO 交接走完。深链偶尔会先被弹回登录页，SSO 就绪后再试一次。
  const settle = async (pg, link) => {
    if (link) {
      await pg.goto(link, { timeout: 20_000, waitUntil: 'domcontentloaded' }).catch(() => undefined)
      await pg.waitForTimeout(2_000)
    }
    let info = (await pg.info().catch(() => null)) || {}
    if (link && isLoginUrl(info.url)) {
      await pg.waitForTimeout(2_500)
      await pg.goto(link, { timeout: 20_000, waitUntil: 'domcontentloaded' }).catch(() => undefined)
      await pg.waitForTimeout(2_000)
      info = (await pg.info().catch(() => null)) || {}
    }
    return info
  }

  // 判断页面是否其实停在登录页。**只看 URL 会误判**（踩过）：南理工旧版教务 bkjw
  // 的 SSO 过期后，URL 仍是正常的 xskb_list.do，页面内容却换成「登录个人中心 /
  // 用户名 / 密码 / 验证码」。此时路线 A 会以为「复用一个正常页」直接返回 ok，
  // 上层再去抓课表就报 ERR_NO_TABLE。所以必须补一次内容判断。
  const looksLoggedOut = async (pg) => {
    try {
      const probe = await pg.evaluate(() => {
        const t = document.body ? document.body.innerText : ''
        return {
          pw: document.querySelectorAll('input[type=password]').length,
          strong: /请先登录系统|登录个人中心|统一身份认证登录/.test(t),
        }
      })
      return probe.pw > 0 || probe.strong
    } catch {
      return false
    }
  }

  // 收尾：只保留「正在用的页」和「一张门户页」，关掉其余冗余页。
  // 每跑一次门户点卡片就会新开一个标签，不收就会越堆越多（曾经堆到 5 个重复课表页 + 1 个死登录页）。
  // 只清理本流程会产生的页（登录页 / 应用页 / 门户页），用户自己开的其他页不碰。
  const prune = async (keepTargetId) => {
    let closed = 0
    try {
      const tabs = await task.tabs()
      const keep = new Set([keepTargetId])
      const portal = tabs.find((t) => isPortalUrl(t.url) && t.targetId !== keepTargetId)
      if (portal) keep.add(portal.targetId)
      for (const tb of tabs) {
        if (keep.has(tb.targetId)) continue
        if (tb.openedBy !== "agent") continue
        if (!(isLoginUrl(tb.url) || isAppUrl(tb.url) || isPortalUrl(tb.url))) continue
        try {
          const redundant = okLabel(tb) ? task.page(tb.label) : await task.adopt(tb.page)
          await redundant.close()
          closed += 1
        } catch {
          // 关不掉不影响主流程
        }
      }
    } catch {
      // 同上
    }
    return closed
  }

  const shoot = async (pg) => {
    if (!shotPath) return { screenshot: null, screenshotError: null }
    // Ego Lite 窗口不在前台时 Page.captureScreenshot 可能挂起，截图前先激活窗口。
    try {
      const { execSync } = await import('node:child_process')
      execSync('open -a "ego lite"', { stdio: 'ignore' })
    } catch {
      // 激活失败不阻断结果，继续尝试截图并返回独立错误。
    }
    await pg.waitForTimeout(1_500)
    try {
      return { screenshot: await pg.screenshot({ path: shotPath }), screenshotError: null }
    } catch (error) {
      return { screenshot: null, screenshotError: error instanceof Error ? error.message : String(error) }
    }
  }

  const tabPage = async (tb) => {
    try {
      return okLabel(tb) ? task.page(tb.label) : await task.adopt(tb.page)
    } catch {
      try {
        return await task.adopt(tb.page)
      } catch {
        return null
      }
    }
  }

  // ---------- 路线 A：复用已有标签页（不碰门户、不新开页）----------
  {
    const tabs = await task.tabs()
    const onTarget = tabs.find((t) => (t.url || '').includes('/courseSchedule/') && !isLoginUrl(t.url))
    const onApp = tabs.find((t) => isAppUrl(t.url) && !isLoginUrl(t.url))
    const candidate = onTarget || onApp
    if (candidate) {
      const pg = await tabPage(candidate)
      if (pg) {
        const info = await settle(pg, deepLink)
        if (alive(info.url) && !isLoginUrl(info.url) && !(await looksLoggedOut(pg))) {
          const closedTabs = await prune(candidate.targetId)
          const shot = await shoot(pg)
          return {
            status: 'ok',
            route: 'reuse',
            taskSpaceId: task.spaceId,
            appName,
            pageLabel: pg.label,
            title: info.title || null,
            url: info.url,
            closedTabs,
            ...shot,
          }
        }
        // 复用页被弹回登录页 → 说明 SSO 已过期，掉到下面走门户，让门户态来决定要不要交给用户
      }
    }
  }

  // ---------- 路线 B：门户开局（复用已有门户标签，没有再新建）----------
  const portalTab = (await task.tabs()).find((t) => isPortalUrl(t.url))
  let page = portalTab ? await tabPage(portalTab) : null
  if (!page) {
    try {
      page = task.page('p1')
    } catch {
      page = null
    }
  }
  if (!page) {
    try {
      page = await task.newPage()
    } catch {
      return { status: 'error', stage: 'open_portal', taskSpaceId: task.spaceId, message: '无法获得门户标签页' }
    }
  }

  const searchUrl = 'https://ehall2.njust.edu.cn/default/index.html#/search?searchKey=' + encodeURIComponent(appName) + '&placeholder='

  await page.goto(searchUrl, { timeout: 20_000, waitUntil: 'domcontentloaded' }).catch(() => undefined)
  await page.waitForTimeout(3_000)

  // 门户把结果放在 iframe 中，v2 默认只抓视口，需用 full_page 取到 iframe 内容。
  let snapshot = await page.snapshot({ scope: 'full_page' })
  if (!snapshot.includes(`text "${appName}"`)) {
    await page.waitForTimeout(2_000)
    snapshot = await page.snapshot({ scope: 'full_page' })
  }

  const escapedName = appName.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const exactHeading = new RegExp(`heading \\[ref=(\\d+)[^\\n]*\\]\\n\\s+text "${escapedName}"`)
  const match = snapshot.match(exactHeading)

  if (!match) {
    const needsLogin = /(统一身份认证|验证码|扫码登录|用户名|密码)/.test(snapshot)
    if (needsLogin) {
      await task.handOff()
      return { status: 'needs_user_login', taskSpaceId: task.spaceId, appName, route: 'portal' }
    }
    return {
      status: 'error',
      stage: 'find_app',
      taskSpaceId: task.spaceId,
      message: `门户中未找到名称完全匹配的应用: ${appName}`,
      snapshotPreview: snapshot.slice(0, 3000),
    }
  }

  // 记录点击前已存在的标签页 URL：门户新开的那张才是走完 SSO ticket 的正牌页。
  // 任务空间里可能残留停在 /login 的死页，不能按顺序取第一个。
  const urlsBefore = (await task.tabs()).map((t) => t.url)

  await page.click('@' + match[1], { label: '打开校园应用' })

  let targetTab = null
  let lastUrl = ''
  let stableCount = 0
  for (let attempt = 0; attempt < 24; attempt += 1) {
    await page.waitForTimeout(1_000)
    const tabs = await task.tabs()
    const cands = tabs.filter((t) => !isPortalUrl(t.url) && !String(t.url).startsWith('chrome://'))
    const fresh = cands.filter((t) => !urlsBefore.includes(t.url))
    const pick =
      fresh.find((t) => isAppUrl(t.url) && !isLoginUrl(t.url))
      || cands.find((t) => isAppUrl(t.url) && !isLoginUrl(t.url))
      || fresh.find((t) => isAppUrl(t.url))
      || cands.find((t) => isAppUrl(t.url))
      || fresh[0]
      || cands[0]
      || null
    if (!pick) continue
    targetTab = pick
    if (pick.url === lastUrl) stableCount += 1
    else stableCount = 0
    lastUrl = pick.url
    // 等 SSO 交接走完：URL 连续两次不变，且已不在登录页
    if (stableCount >= 2 && !isLoginUrl(pick.url)) break
    if (stableCount >= 4) break
  }
  if (!targetTab) {
    return {
      status: 'error',
      stage: 'open_tab',
      taskSpaceId: task.spaceId,
      message: '校园应用在 24 秒内未打开新标签页',
    }
  }

  if (isLoginUrl(targetTab.url)) {
    await prune(targetTab.targetId)
    await task.handOff()
    return {
      status: 'needs_app_login',
      taskSpaceId: task.spaceId,
      appName,
      url: targetTab.url,
      route: 'portal',
      message: '目标应用停在登录页，SSO 会话未建立，需要用户在该任务空间内登录一次',
    }
  }

  const targetPage = await tabPage(targetTab)
  if (!targetPage) {
    return { status: 'error', stage: 'adopt', taskSpaceId: task.spaceId, message: '无法接管目标标签页' }
  }
  await targetPage.waitForLoadState({ timeout: 20_000 }).catch(() => undefined)

  const info = await settle(targetPage, deepLink)
  if (!alive(info.url)) {
    return { status: 'error', stage: 'verify', taskSpaceId: task.spaceId, message: '目标应用标签页验证失败' }
  }
  if (isLoginUrl(info.url) || (await looksLoggedOut(targetPage))) {
    await prune(targetTab.targetId)
    await task.handOff()
    return {
      status: 'needs_app_login',
      taskSpaceId: task.spaceId,
      appName,
      url: info.url,
      route: 'portal',
      message: '深链跳转后仍停在登录页，需要用户在该任务空间内登录一次',
    }
  }

  const closedTabs = await prune(targetTab.targetId)
  const shot = await shoot(targetPage)
  return {
    status: 'ok',
    route: 'portal',
    taskSpaceId: task.spaceId,
    appName,
    pageLabel: targetPage.label,
    title: info.title || null,
    url: info.url,
    closedTabs,
    ...shot,
  }
}

try {
  cliLog(JSON.stringify(await run()))
} catch (error) {
  cliLog(JSON.stringify({
    status: 'error',
    message: error instanceof Error ? error.message : String(error),
  }))
  process.exitCode = 1
}
JSEOF

"$EGO_BROWSER_BIN" nodejs < "$script_file"
