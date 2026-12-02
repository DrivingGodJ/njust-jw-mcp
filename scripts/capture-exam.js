// 捕获学工「考试信息」接口的认证头并落盘
// 配合 capture-exam.sh 使用：包装脚本会在本文件前面注入 config = { space, out }
// 关键：直接 goto 考试页就会触发接口请求，不需要点按钮；
//       page.events() 可能返回累计事件，取最后一条（最新 token）。

(async () => {
  try {
    const task = await taskSpace(config.space);
    const tabs = await task.tabs();
    if (!tabs.length) {
      cliLog("ERR_NO_TAB 任务空间里没有标签页");
      return;
    }
    const page = await task.page(tabs[0].label);
    await page.cdp("Network.enable", {});

    await page.goto("https://xg.njust.edu.cn/courseSchedule/exam/list");
    await new Promise((r) => setTimeout(r, 5000));

    const pick = (evs) => {
      const hits = [];
      for (const e of evs || []) {
        if (e && e.method === "Network.requestWillBeSent") {
          const r = e.params && e.params.request;
          if (r && r.url && r.url.indexOf("examSchedule/list-by-student") >= 0 && r.postData) {
            hits.push(r);
          }
        }
      }
      return hits;
    };

    let req = null;
    for (let i = 0; i < 16 && !req; i++) {
      const hits = pick(await page.events());
      if (hits.length) req = hits[hits.length - 1];
      if (!req) await new Promise((r) => setTimeout(r, 500));
    }
    if (!req) {
      cliLog("ERR_NO_REQUEST 未捕获到考试接口请求（页面可能未登录）");
      return;
    }

    let cookies = [];
    try {
      const c = await page.cdp("Network.getCookies", { urls: ["https://xg.njust.edu.cn/"] });
      cookies = (c && c.cookies) || [];
    } catch (e) {}

    const out = {
      capturedAt: new Date().toISOString(),
      space: config.space,
      url: req.url,
      headers: req.headers,
      postData: req.postData,
      cookies: cookies.map((c) => ({ name: c.name, value: c.value, domain: c.domain })),
    };
    fs.writeFileSync(config.out, JSON.stringify(out, null, 2), "utf8");
    cliLog("OK headers=" + Object.keys(req.headers || {}).length);
  } catch (e) {
    cliLog("ERR " + (e && e.message ? e.message : String(e)));
  }
})();
