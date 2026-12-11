// 用 CASTGC 把学工（xg）会话在 ego lite 里重建
// 配合 repair-sso.sh：包装脚本注入 config = { space, castgcFile }
//
// 原理：学工走 CAS SSO，浏览器只要带上有效 CASTGC 访问 /sso 就会被直接放行。
// 这样即使浏览器里的会话过期，也能用密码链路（auto-login.py）拿到的 CASTGC 静默恢复，
// 不需要人工点登录。

(async () => {
  try {
    const castgc = fs.readFileSync(config.castgcFile, "utf8").trim();
    if (!castgc) {
      cliLog("ERR_NO_CASTGC 凭据文件为空");
      return;
    }
    const task = await taskSpace(config.space);
    let tabs = await task.tabs();
    if (!tabs.length) {
      cliLog("ERR_NO_TAB 任务空间里没有标签页");
      return;
    }
    // 2026-12-11 踩坑：tabs[0] 可能是没有 label 的标签（如门户搜索结果页），
    // task.page(undefined) 会报「page label must start with a letter」。
    // 必须挑一个 label 合法的标签，优先校园站点的页面。
    const okLabel = (x) => x.label && /^[A-Za-z][A-Za-z0-9_-]*$/.test(x.label);
    const pick = tabs.find((x) => okLabel(x) && /njust/i.test(x.title || "")) || tabs.find(okLabel);
    if (!pick) {
      cliLog("ERR_NO_LABELED_TAB 任务空间里没有可寻址（有 label）的标签页");
      return;
    }
    const page = await task.page(pick.label);
    await page.cdp("Network.enable", {});
    const r = await page.cdp(
      "Network.setCookie",
      { name: "CASTGC", value: castgc, domain: ".njust.edu.cn", path: "/", secure: true, httpOnly: true },
      { timeout: 10000 }
    );
    if (!r || r.success !== true) {
      cliLog("ERR_SET_COOKIE " + JSON.stringify(r));
      return;
    }
    await page.goto("https://xg.njust.edu.cn/sso");
    await new Promise((res) => setTimeout(res, 4500));
    const info = await page.evaluate(() => ({
      url: location.href,
      hasPwd: !!document.querySelector("input[type=password]"),
      loggedIn: !/\/login|\/cas/i.test(location.href),
    }));
    cliLog("LANDED " + JSON.stringify(info));
    if (!info.loggedIn || info.hasPwd) cliLog("ERR_STILL_LOGGED_OUT");
  } catch (e) {
    cliLog("ERR " + (e && e.message ? e.message : String(e)));
  }
})();
